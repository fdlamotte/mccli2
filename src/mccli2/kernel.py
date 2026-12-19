import asyncio
import contextlib
import functools
import inspect
import sys

from meshcore import MeshCore
from meshcore.events import Event, EventType

COMMANDS = {}
CONTEXTS = []
FALLBACKS = {}

def add_context(c):
    CONTEXTS.append(c)

# Error codes: reported as "error_code" in results, and used as process exit code by the json frontend
ERR_GENERIC = 1        # the command failed
ERR_USAGE = 2          # malformed request: invalid json, unknown command, bad parameters
ERR_NO_CONNECTION = 3  # no (such) connection
ERR_CONNECT = 4        # could not connect
ERR_NO_REPLY = 5       # the node did not answer (timeout, refused, not in ACL...)
ERR_DEVICE = 6         # the companion answered with an error

class CmdError(Exception):
    """A command failed; the kernel turns it into an error result."""
    def __init__(self, message="", code=ERR_GENERIC):
        super().__init__(message)
        self.code = code

def jsonable(o):
    if isinstance(o, dict):
        return {(k.hex() if isinstance(k, (bytes, bytearray)) else k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [jsonable(v) for v in o]
    if isinstance(o, (bytes, bytearray)):
        return o.hex()
    if isinstance(o, Event):
        return event_to_dict(o)
    return o if o is None or isinstance(o, (str, int, float, bool)) else str(o)

def event_to_dict(ev):
    res = {"mc_event_name": ev.type.name, "mc_event_id": ev.type.value}
    payload = ev.payload
    if isinstance(payload, dict):
        payload = dict(payload)
        if ev.is_error() and "error_code" in payload:
            payload["device_error_code"] = payload.pop("error_code")
        res.update(payload)
    elif payload is not None:                       # can't be flattened
        res["payload"] = payload
    if ev.attributes:
        in_payload = ev.payload if isinstance(ev.payload, dict) else {}
        attrs = {k: v for k, v in ev.attributes.items() if k not in in_payload}
        if attrs:
            res["mc_event_attributes"] = attrs
    if ev.is_error():
        reason = res.get("reason") or res.get("error") or res.get("code_string")
        res["error"] = str(reason) if reason else "device error"
        res["error_code"] = ERR_DEVICE
    return jsonable(res)

def to_dict(res):
    if isinstance(res, Event):
        return event_to_dict(res)
    if isinstance(res, dict):
        return jsonable(res)
    return {} if res is None else {"result": jsonable(res)}

def error_dict(e):
    return {"error": str(e) or type(e).__name__, "error_code": getattr(e, "code", ERR_GENERIC)}

def error_code(res):
    if isinstance(res, list):
        return next((c for c in map(error_code, res) if c), 0)
    return res.get("error_code", 0) if isinstance(res, dict) and "error" in res else 0

def command(fn = None, *, name=None, on=None, everywhere=False, session=False, shorts={}, fallback=False, applyToContacts=False):
    """ Decorator to register a comand """
    def register(fn):
        fn.name = name or fn.__name__
        fn.on = on
        fn.session = session
        fn.shorts = shorts
        fn.applyToContacts = applyToContacts

        if applyToContacts:
            from .backend_mesh import MeshLink
            sig = inspect.signature(fn)
            extra = list(sig.parameters.values())[2:]

            @functools.wraps(fn)
            async def on_link(link, *args, **kwargs):
                return await fn(link.mc, link.contact, *args, **kwargs)
            on_link.__signature__ = sig.replace(parameters=[inspect.Parameter("link", inspect.Parameter.POSITIONAL_OR_KEYWORD)] + extra)
            command(on_link, name=fn.name, on=MeshLink, session=session, shorts=shorts, fallback=fallback)

            @functools.wraps(fn)
            async def on_mc(mc, node, *args, **kwargs):
                await mc.ensure_contacts()
                contact = mc.get_contact_by_name(node)
                if contact is None:
                    raise CmdError(f"Unknown contact {node}")
                return await fn(mc, contact, *args, **kwargs)
            on_mc.__signature__ = sig.replace(parameters=[inspect.Parameter("mc", inspect.Parameter.POSITIONAL_OR_KEYWORD), inspect.Parameter("node", inspect.Parameter.POSITIONAL_OR_KEYWORD)] + extra)
            command(on_mc, name=fn.name, on=MeshCore, session=session, shorts=shorts, fallback=fallback)
            return fn

        COMMANDS [(on, fn.name)] = fn
        if everywhere:
            for c in CONTEXTS:
                COMMANDS[(c, fn.name)] = fn
        if fallback:
            FALLBACKS[on] = fn
        return fn
    return register(fn) if fn else register

class MeshSession:
    def __init__(self):
        self.connections = {}
        self.current = None
        self.tasks = set()
        self.sync_on_connect = False
        self.display = lambda event: print(event)               # events coming from the nodes
        self.display_result = lambda res: self.display(res)     # results of commands

    def spawn(self, coro):
        t = asyncio.create_task(coro)
        self.tasks.add(t)                            # keep a reference
        t.add_done_callback(self.tasks.discard)

    def add_connection(self, con, name, lock=None):
        self.connections[name] = (con, lock or asyncio.Lock())
        self.current = self.current or name

    def get(self, name=None):
        """(mc, lock) of connection `name`, default the current one."""
        name = name or self.current
        if name not in self.connections:
            raise CmdError(f"No connection {name!r}" if name else "No connection", ERR_NO_CONNECTION)
        return self.connections[name]

    def fallback_cmd(self):
        con = self.connections.get(self.current)
        return FALLBACKS.get(type(con[0])) if con else None

    def emit(self, event):
        self.display(event)

    def emit_result(self, res):
        self.display_result(res)

    async def shutdown(self):
        for t in self.tasks:
            t.cancel()
        for mc, _ in self.connections.values():
            try:
                await mc.disconnect()
            except Exception as e:  # the others must still be disconnected
                print(f"disconnect failed: {e}", file=sys.stderr)

async def run(sess, cmds):
    if isinstance(cmds, list):
        results = []
        for c in cmds:
            results.append(await run(sess, c))
            if error_code(results[-1]):
                break
        return results

    try:
        res = to_dict(await _run_one(sess, cmds))
    except Exception as e:
        return error_dict(e)
    return res

async def _run_one(sess, cmds):
    if not isinstance(cmds, dict):
        raise CmdError("Kernel only processes dicts or lists", ERR_USAGE)

    params = dict(cmds)
    name = params.pop("cmd", None)
    conn = params.pop("conn", None)
    args = params.pop("args", [])
    if conn == "." or conn is None and not (None, name) in COMMANDS:
    # if no conn is specified, priority to session else current connection
        conn = sess.current
    on = type(sess.get(conn)[0]) if conn else None
    key = (on, name)
    if key not in COMMANDS:
        raise CmdError(f"Unknown command {name}", ERR_USAGE)
    cmd = COMMANDS[key]
    if cmd.session: # session is added at runtime
        args = [sess] + args
    if cmd.on:
        target, lock = sess.get(conn)
        args = [target] + args
    else:
        lock = contextlib.nullcontext()
    try:
        inspect.signature(cmd).bind(*args, **params)  # wrapped commands only fail once awaited
    except TypeError as e:
        raise CmdError(f"Bad parameters for {name}: {e}", ERR_USAGE) from e
    async with lock:
        return await cmd(*args, **params)
