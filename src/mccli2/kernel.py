import asyncio
import contextlib
import functools
import inspect
import re
import sys
from dataclasses import dataclass, field

from meshcore import MeshCore
from meshcore.events import Event, EventType
from meshcore.packets import AdvType

COMMANDS = {}
CONTEXTS = {}   # type of connection -> title in the documentation
FALLBACKS = {}

def add_context(c, title=None):
    CONTEXTS[c] = title or c.__name__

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

@dataclass
class Candidate:
    text: str
    meta: str = ""          # short hint for the user (usage, kind of node...)

@dataclass
class CompletionContext:
    sess: object
    conn: str = None        # name of the connection the command would run on (None if it has no target)
    target: object = None   # that connection's object (MeshCore, MeshLink)
    args: list = field(default_factory=list)   # positional arguments already typed

def user_params(cmd):
    return list(inspect.signature(cmd).parameters.values())[bool(cmd.on) + bool(cmd.session):]

def usage(cmd):
    parts = [cmd.name]
    for p in user_params(cmd):
        parts.append(f"<{p.name}>" if p.default is inspect.Parameter.empty else f"[{p.name}={p.default}]")
    return " ".join(parts)

def summary(cmd):
    """First line of a command's docstring ("" if it has none)."""
    doc = inspect.getdoc(cmd)
    return doc.splitlines()[0] if doc else ""

def help_commands(sess):
    """The commands usable now, as [{name, usage, summary, root}].
    `root` marks those that are not the current connection's own: the interactive frontend needs a leading "/" for them."""
    on = sess.context()
    here = {n: c for (o, n), c in COMMANDS.items() if o == on}
    found = [(False, n, c) for n, c in here.items()]
    if on is not None:   # the root commands too, except those that are also registered for this connection (everywhere=True)
        found += [(True, n, c) for (o, n), c in COMMANDS.items() if o is None and here.get(n) is not c]
    return [{"name": n, "usage": usage(c), "summary": summary(c), "root": root} for root, n, c in sorted(found, key=lambda f: f[:2])]

def help_command(sess, name):
    """Usage and documentation of one command, looked up like the interactive frontend does:
    among the current connection's commands, then the root ones; "/name" forces a root command."""
    forced = name.startswith("/")
    bare = name[1:] if forced else name
    key = (sess.context(forced), bare)
    if key not in COMMANDS and not forced:
        key = (None, bare)
    if key not in COMMANDS:
        raise CmdError(f"Unknown command {name}", ERR_USAGE)
    cmd = COMMANDS[key]
    return {"help": bare, "usage": usage(cmd), "doc": inspect.getdoc(cmd) or "", "shorts": short_options(cmd),
            "root": key[0] is None and sess.context() is not None}

def makedoc():
    """Markdown documentation of all the commands, from their docstrings."""
    root = {n: c for (o, n), c in COMMANDS.items() if o is None}
    out = ["# mccli2 commands"]
    for on, title, when in [(None, "Root commands", "Usable at any time (typed with a leading `/` in the interactive frontend when a connection is current).")] + \
                           [(c, f"{t} commands", f"Usable when the current connection is a {c.__name__}.") for c, t in CONTEXTS.items()]:
        cmds = sorted(((n, c) for (o, n), c in COMMANDS.items() if o == on and (on is None or root.get(n) is not c)), key=lambda nc: nc[0])
        out += ["", f"## {title}", "", when]
        for _, cmd in cmds:
            out += ["", f"### `{usage(cmd)}`"]
            doc = re.sub(r"^(\w+): ", r"- `\1`: ", inspect.getdoc(cmd) or "", flags=re.M)
            if doc:
                out += ["", doc]
            if shorts := short_options(cmd):
                out += ["", "Short options: " + ", ".join(f"`-{s}` = `--{n}`" for s, n in shorts.items())]
    return "\n".join(out) + "\n"

def _candidates(items, text):
    res, seen = [], set()
    for it in items:
        c = it if isinstance(it, Candidate) else Candidate(it) if isinstance(it, str) else Candidate(*it)
        if c.text not in seen and c.text.lower().startswith(text.lower()):
            seen.add(c.text)
            res.append(c)
    return res

def complete_command(sess, text="", root=False):
    on = sess.context(root)
    return _candidates(((n, usage(c)) for (o, n), c in sorted(COMMANDS.items(), key=lambda kv: kv[0][1]) if o == on), text)

def complete_option(cmd, text="", exclude=()):
    return _candidates(((p.name, "required" if p.default is inspect.Parameter.empty else f"default {p.default!r}")
                        for p in user_params(cmd) if p.name not in exclude), text)

def short_options(cmd):
    return {**{p.name: p.name for p in user_params(cmd) if len(p.name) == 1}, **cmd.shorts}

def complete_short_option(cmd, text="", exclude=()):
    return _candidates(((letter, name) for letter, name in short_options(cmd).items() if name not in exclude), text)

def complete_param(sess, cmd, name, text="", args=()):
    param = next((p for p in user_params(cmd) if p.name == name), None)
    if param is None:
        return []
    provider = cmd.complete.get(name)
    if provider is None:
        return _candidates(["true", "false"], text) if isinstance(param.default, bool) else []
    ctx = CompletionContext(sess, args=list(args))
    if cmd.on:
        ctx.conn = sess.current
        try:
            ctx.target = sess.get(ctx.conn)[0]
        except CmdError:
            return []
    return _candidates(provider(ctx), text)

CONTACT_TYPES = {1: "client", 2: "repeater", 3: "room", 4: "sensor"}

CONNECTABLE = (AdvType.REPEATER.value, AdvType.ROOM.value, AdvType.SENSOR.value)

def contact_names(ctx, types=None):
    return [(c["adv_name"], CONTACT_TYPES.get(c.get("type"), "")) for c in ctx.target.contacts.values()
            if c.get("adv_name") and (types is None or c.get("type") in types)]

def connectable_names(ctx):
    return contact_names(ctx, CONNECTABLE)

def command_names(ctx):
    return [(("/" if c["root"] else "") + c["name"], c["summary"]) for c in help_commands(ctx.sess)]

def connection_names(ctx):
    return [(n, type(c).__name__) for n, (c, _) in ctx.sess.connections.items()] + [("/", "no connection")]

def command(fn = None, *, name=None, on=None, everywhere=False, session=False, shorts={}, fallback=False, applyToContacts=False, complete=None):
    """ Decorator to register a comand """
    def register(fn):
        fn.name = name or fn.__name__
        fn.on = on
        fn.session = session
        fn.shorts = shorts
        fn.applyToContacts = applyToContacts
        fn.complete = complete or {}   # parameter name -> provider of values

        if applyToContacts:
            from .backend_mesh import MeshLink
            sig = inspect.signature(fn)
            extra = list(sig.parameters.values())[2:]

            @functools.wraps(fn)
            async def on_link(link, *args, **kwargs):
                return await fn(link.mc, link.contact, *args, **kwargs)
            on_link.__signature__ = sig.replace(parameters=[inspect.Parameter("link", inspect.Parameter.POSITIONAL_OR_KEYWORD)] + extra)
            command(on_link, name=fn.name, on=MeshLink, session=session, shorts=shorts, fallback=fallback, complete=complete)

            @functools.wraps(fn)
            async def on_mc(mc, node, *args, **kwargs):
                await mc.ensure_contacts()
                contact = mc.get_contact_by_name(node)
                if contact is None:
                    raise CmdError(f"Unknown contact {node}")
                return await fn(mc, contact, *args, **kwargs)
            on_mc.__signature__ = sig.replace(parameters=[inspect.Parameter("mc", inspect.Parameter.POSITIONAL_OR_KEYWORD), inspect.Parameter("node", inspect.Parameter.POSITIONAL_OR_KEYWORD)] + extra)
            command(on_mc, name=fn.name, on=MeshCore, session=session, shorts=shorts, fallback=fallback,
                    complete={"node": contact_names, **(complete or {})})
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
        self.scanned = {}               # last scan: advertised name -> address
        self.auto_update_contacts = False   # let meshcore refresh the contacts when nodes advertise or their path changes
        self.preload_contacts = False   # load the contacts right after connecting (completion lists them without any I/O)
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

    def scanned_devices(self):
        """Devices of the last scan, by advertised name or by address (connect takes both), as (text, hint)."""
        return [(n, a) for n, a in self.scanned.items()] + [(a, n) for n, a in self.scanned.items()]

    def context(self, root=False):
        """Key under which the commands usable now are registered: the type of the current connection, None for the root ones."""
        return None if root or self.current is None else type(self.get()[0])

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
