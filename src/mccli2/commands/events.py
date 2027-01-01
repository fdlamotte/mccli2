import asyncio

from meshcore.events import EventType
from meshcore import MeshCore

from .base import command
from ..backend_companion import get_channels, receiver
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

def complete_type(ctx):
    return list(EVENTS)

@command(on=MeshCore, session=True, locked=False)   # locked=False is new
async def watch(mc, sess, type):
    """Output events of a type until stopped."""
    if type not in EVENTS:
        raise CmdError(f"Unknown event {type}", ERR_USAGE)
    source = sess.name_of(mc)
    queue = asyncio.Queue(100)   # same bound as v1

    def offer(ev):
        if not queue.full():     # drop rather than grow forever
            queue.put_nowait(ev)

    sub = mc.subscribe(EVENTS[type], receiver(mc, offer))   # keeps the name lookups
    try:
        while True:
            ev = await queue.get()
            sess.emit_result({**to_dict(ev), "source": source})   # goes to the sink if any
    finally:
        sub.unsubscribe()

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
    if type == "rxlog":
        mc.set_decrypt_channel_logs(False)
    return {"status": "ok"}