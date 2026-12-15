import json

from meshcore.events import Event, EventType

from . import kernel
from .kernel import CmdError

def dumps(data):
    return json.dumps(
        data,
        default=lambda o: o.hex() if isinstance(o, (bytes, bytearray)) else str(o),
    )

def event2dict(data):
    return {
            "ev_type": data.type,
            "payload" : data.payload,
            "attributes" : data.attributes
        }

async def run(mc, json_string):
    commands = json.loads(json_string)
    res = await kernel.run(mc, commands)
    return dumps ([event2dict(e) for e in res])
