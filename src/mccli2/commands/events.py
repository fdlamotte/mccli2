from meshcore.events import EventType
from meshcore import MeshCore

from .base import command
from ..helpers.errors import CmdError
from ..helpers.json_tools import event_to_dict

EVENTS = {
    "advert": EventType.ADVERTISEMENT,
    "path": EventType.PATH_UPDATE,
    "contact": EventType.NEW_CONTACT,
    "rxlog": EventType.RX_LOG_DATA,
    "telemetry": EventType.PUSHED_TELEMETRY,
}

@command(on=MeshCore, session=True)
async def attach_event(mc, sess, type):
    if type not in EVENTS:
        raise CmdError(f"Unknown event {type}")
    mc.subscribe(EVENTS[type], lambda ev: sess.emit(event_to_dict(ev)))
    if type == "rxlog":
        mc.set_decrypt_channel_logs(True)
    return {"status": "ok"}