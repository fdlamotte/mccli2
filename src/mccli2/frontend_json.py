import json
import re
import sys

from . import kernel
from .helpers.errors import ERR_USAGE, error_code

def display_event(event):  # stderr, so that stdout is only the results
    print(json.dumps(event), file=sys.stderr, flush=True)

def display_result(res):
    print(json.dumps(res), flush=True)

async def process(sess, json_string):
    """Runs the json documents of json_string one after the other, emitting each result as soon as
    it is there (a list of commands gives its list of results at once). Stops after an error and
    returns its error code (0 if none)."""
    decoder, blanks, pos, first = json.JSONDecoder(), re.compile(r"\s*"), 0, True
    while True:
        pos = blanks.match(json_string, pos).end()
        if pos >= len(json_string) and not first:  # nothing at all is an error, nothing more is the end
            return 0
        first = False
        try:
            commands, pos = decoder.raw_decode(json_string, pos)
        except json.JSONDecodeError as e:
            res = {"error": f"Invalid JSON: {e}", "error_code": ERR_USAGE}
        else:
            res = await kernel.run(sess, commands)
        sess.emit_result(res)
        if code := error_code(res):
            return code

async def begin(sess, devices=[]):
    sess.display, sess.display_result = display_event, display_result
    res = await kernel.run(sess, ([{'cmd': 'scan'}] if sess.startup_scan else []) + [{'cmd': 'connect', 'addr': d} for d in devices])
    sess.emit_result(res)
    return error_code(res)