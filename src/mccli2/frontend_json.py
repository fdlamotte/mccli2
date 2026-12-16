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
            "ev_type": data.type.value,
            "payload" : data.payload,
            "attributes" : data.attributes
        }

async def start(sess, json_string):
    try:
        commands = json.loads(json_string)
    except json.JSONDecodeError as e:
        raise CmdError(f"Invalid JSON: {e}") from e
    res = [e async for e in kernel.run(sess, commands)]
    return dumps ([event2dict(e) for e in res])
