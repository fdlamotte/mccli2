import asyncio

from meshcore.events import EventType
from meshcore import MeshCore

from .base import command
from ..helpers.jobs import locked, waiting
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

@command(on=MeshCore, session=True, locked=False, complete={"type": complete_type},
         shown=("type",), ends_with_conn=True)
async def watch(mc, sess, type):
    """Output the events of a type as they arrive, until killed.

    type: advert, path, contact, rxlog, telemetry, msg, chan or chan_data
    """
    if type not in EVENTS:
        raise CmdError(f"Unknown event {type}", ERR_USAGE)
    source = sess.name_of(mc)
    _, lock = sess.get(source)
    queue = asyncio.Queue(100)
    claim = object()

    def offer(ev):
        if not queue.full():   # drop rather than grow forever
            queue.put_nowait(ev)

    sub = mc.subscribe(EVENTS[type], receiver(mc, offer))   # keeps the name lookups
    try:
        async with locked(lock):   # only around what talks to the radio
            if type == "rxlog":
                await mc.ensure_contacts()   # to name who adverts
            if type in ("rxlog", "chan", "chan_data"):
                await get_channels(mc)       # to name (and decrypt) channels
            if type == "rxlog":
                mc.set_decrypt_channel_logs(True)   # left on: it costs little
        if type in MESSAGE_TYPES:
            await hold_fetch(mc, claim, drain=True)
        while True:
            with waiting("event"):
                ev = await queue.get()
            if sess.emit_result({**to_dict(ev), "source": source}) is False:
                break   # the process reading us is gone
    finally:
        sub.unsubscribe()
        if type in MESSAGE_TYPES:
            await release_fetch(mc, claim)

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
    return {"status": "ok"}
