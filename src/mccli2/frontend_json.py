import json
import sys

from meshcore.events import Event, EventType

from . import kernel
from .kernel import CmdError

def dumps(data):
    def _default(o):
        def event2dict(data):
            return {"ev_type": data.type.value, "payload" : data.payload, "attributes" : data.attributes}

        if isinstance(o, Event):
            return event2dict(o)
        return o.hex() if isinstance(o, (bytes, bytearray)) else str(o)

    return json.dumps(data, default=_default)

async def process(sess, json_string):
    try:
        commands = json.loads(json_string)
    except json.JSONDecodeError as e:
        raise CmdError(f"Invalid JSON: {e}") from e
    return dumps(await kernel.run(sess, commands))

async def begin(sess, devices=[]):
    sess.display = lambda event: print(dumps(event), file=sys.stderr)
    return dumps(await kernel.run(sess, [{'cmd': 'connect', 'addr': d} for d in devices]))