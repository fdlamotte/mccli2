import asyncio

from meshcore.events import EventType
from meshcore import MeshCore

from .base import command
from ..backend_companion import get_channels, hold_fetch, receiver, release_fetch
from ..helpers.errors import CmdError, ERR_USAGE
from ..helpers.json_tools import to_dict

EVENTS = {
    "advert": EventType.ADVERTISEMENT,
    "path": EventType.PATH_UPDATE,
    "contact": EventType.NEW_CONTACT,
    "rxlog": EventType.RX_LOG_DATA,
    "telemetry": EventType.PUSHED_TELEMETRY,
    "msg": EventType.CONTACT_MSG_RECV,
    "chan": EventType.CHANNEL_MSG_RECV,
    "chan_data": EventType.CHANNEL_DATA_RECV,
}

MESSAGE_TYPES = ("msg", "chan", "chan_data")   # they need the messages to be fetched

def complete_type(ctx):
    return list(EVENTS)

@command(on=MeshCore, session=True, locked=False, complete={"type": complete_type})
async def watch(mc, sess, type):
    """Output the events of a type as they arrive, until killed.

    type: advert, path, contact, rxlog, telemetry, msg, chan or chan_data
    """
    if type not in EVENTS:
        raise CmdError(f"Unknown event {type}", ERR_USAGE)
    source = sess.name_of(mc)
    _, lock = sess.get(source)
    queue = asyncio.Queue(100)

    def offer(ev):
        if not queue.full():   # drop rather than grow forever
            queue.put_nowait(ev)

    def stop():
        if queue.full():
            queue.get_nowait()
        queue.put_nowait(None)

    def watched(*types):
        """Whether another job of this connection watches one of these types."""
        return any(j["conn"] == source and j["type"] in types for j in sess.jobs.values())

    sub = mc.subscribe(EVENTS[type], receiver(mc, offer))   # keeps the name lookups
    job = sess.add_job(source, type, stop)
    try:
        async with lock:   # only around what talks to the radio
            if type == "rxlog":
                await mc.ensure_contacts()   # to name who adverts
            if type in ("rxlog", "chan", "chan_data"):
                await get_channels(mc)       # to name (and decrypt) channels
            if type == "rxlog":
                mc.set_decrypt_channel_logs(True)
        if type in MESSAGE_TYPES:
            await hold_fetch(mc, stop, drain=True)   # `stop` is this watch's own claim
        while (ev := await queue.get()) is not None:
            if sess.emit_result({**to_dict(ev), "source": source}) is False:
                break   # the process reading us is gone
    finally:
        sub.unsubscribe()
        del sess.jobs[job]
        if type in MESSAGE_TYPES:
            await release_fetch(mc, stop)   # even when disconnected: the claim is ours
        if sess.connections.get(source, (None,))[0] is mc:   # still connected
            if type == "rxlog" and not watched("rxlog") and (source, "rxlog") not in sess.attached:
                mc.set_decrypt_channel_logs(False)

@command(on=MeshCore, session=True, complete={"type": complete_type})
async def attach_event(mc, sess, type=None):
    """Show the events of a type as they arrive.

    type: advert, path, contact, rxlog or telemetry; nothing to list the attached ones
    """
    source = sess.name_of(mc)
    if type is None:
        return {"attached": [t for t in EVENTS if (source, t) in sess.attached]}
    if type not in EVENTS:
        raise CmdError(f"Unknown event {type}")
    if (source, type) not in sess.attached:   # once is enough
        sess.attached[source, type] = mc.subscribe(EVENTS[type], mc.receive)
    if type == "rxlog":
        await mc.ensure_contacts()   # to name who adverts
        await get_channels(mc)       # to name and decrypt channel messages
        mc.set_decrypt_channel_logs(True)
    return {"status": "ok"}

@command(on=MeshCore, session=True, complete={"type": complete_type})
async def detach_event(mc, sess, type):
    """Stop showing the events of a type.

    type: one given to attach_event
    """
    subscription = sess.attached.pop((sess.name_of(mc), type), None)
    if subscription is None:
        raise CmdError(f"{type} is not attached")
    subscription.unsubscribe()
    if type == "rxlog" and not any(j["conn"] == sess.name_of(mc) and j["type"] == "rxlog" for j in sess.jobs.values()):
        mc.set_decrypt_channel_logs(False)
    return {"status": "ok"}

@command(session=True, everywhere=True)
async def jobs(sess):
    """List the running watches."""
    return {"jobs": [{"id": i, "conn": j["conn"], "type": j["type"]} for i, j in sess.jobs.items()]}

@command(session=True, everywhere=True, complete={"job": lambda ctx: [str(i) for i in ctx.sess.jobs]})
async def kill(sess, job):
    """Stop a watch.

    job: its id, as listed by jobs
    """
    found = next((j for i, j in sess.jobs.items() if str(i) == str(job)), None)
    if found is None:
        raise CmdError(f"No job {job}", ERR_USAGE)
    found["stop"]()
    return {"status": "ok"}
