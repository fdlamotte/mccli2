import asyncio
import contextlib
import contextvars
import json
import re
import sys
import inspect

from .helpers.errors import *
from .helpers.json_tools import to_dict

sink = contextvars.ContextVar("sink", default=None)   # where the results of the current task go, if not displayed

COMMANDS = {}
CONTEXTS = {}   # type of connection -> title in the documentation
FALLBACKS = {}

SECRET_PARAMS = ("password", "pin")
# a line of a node's CLI that carries a secret
SECRET_LINE = re.compile(r"\s*(password|login|set\s+\S*(password|secret|prv\.key|pwd|pin)\S*)\s", re.I)

def redacted(request, params=()):
    """`request` as echoed in its result, without its secrets. `params`: the names its positional args go to."""
    name = request.get("cmd")
    def secret(value):   # only of a CLI line: a message may well start with "login "
        return name in ("cmd", "cli") and isinstance(value, str) and SECRET_LINE.match(value)
    res = {k: "***" if k in SECRET_PARAMS and v or k == "text" and secret(v) else v for k, v in request.items()}
    args = res.get("args")
    if isinstance(args, list) and not params and name in ("login", "connect"):   # refused before it was looked up
        res["args"] = ["***"] * len(args)
    elif isinstance(args, list):
        res["args"] = ["***" if a and name in SECRET_PARAMS or name == "text" and secret(a) else a
                       for a, name in zip(args, [*params, *[None] * len(args)])]
    return res

def add_context(c, title=None):
    CONTEXTS[c] = title or c.__name__

def register(fn, *, name=None, on=None, everywhere=False, session=False, shorts=None, fallback=False, complete=None, conn_param=None):
    """Register `fn` as a command (see commands.command, the decorator)."""
    fn.name = name or fn.__name__
    fn.on = on
    fn.session = session
    fn.everywhere = everywhere   # a session command that frontends also accept, as is, on a connection
    fn.shorts = shorts or {}
    fn.complete = complete or {}   # parameter name -> provider of values
    fn.conn_param = conn_param   # parameter a frontend fills with the connection the command is typed on, if not given
    COMMANDS[(on, fn.name)] = fn
    if fallback:
        FALLBACKS[on] = fn
    return fn

class MeshSession:
    def __init__(self):
        self.connections = {}
        self.tasks = set()
        self.preset_scopes = {}   # name (lower case) -> scope, of channels and contacts of the next companions
        self.preset_mutes = set()   # names (lower case) of the channels and contacts muted on the next companions
        self.hide = lambda mc, event: False   # whether a frontend keeps this event of `mc` for later rather than show it
        self.show_kept = lambda mc=None, source=None: None   # show what was kept and is not to be hidden any more
        self.kept_counts = lambda mc: {}   # {chat key: number of messages kept} of `mc`
        self.prompt = None   # (script, function) of the prompt chosen with set_prompt, None for the default one
        self.reset_scope_on_connect = False   # drop the scope left on a companion by whoever used it before
        self.sync_on_connect = False
        self.auto_message_fetching = False   # fetch messages as soon as a companion has some: for a frontend someone is reading
        self.attached = {}                  # (connection, type of event) -> subscription made by attach_event
        self.scanned = []               # last scan: the Targets it found
        self.scanned_kinds = set()      # the kinds of target a scan has been made of
        self.auto_update_contacts = False   # let meshcore refresh the contacts when nodes advertise or their path changes
        self.select = None              # async (title, text, [(value, label)]) -> the value chosen, None if none: how a frontend that can asks the person to choose
        self.startup_scan = False       # let the frontend scan before it connects the devices asked for at startup
        self.on_connected = lambda name: None   # a connect command made this connection: a frontend may want to go there
        self.on_disconnected = lambda names: None   # these connections are gone: a frontend may have to leave them
        self.preload_contacts = False   # load the contacts right after connecting (completion lists them without any I/O)
        self.display = lambda event: print(event)               # events coming from the nodes
        self.display_result = lambda res: self.display(res)     # results of commands

    def spawn(self, coro):
        t = asyncio.create_task(coro)
        self.tasks.add(t)                            # keep a reference
        t.add_done_callback(self.tasks.discard)
        return t

    def add_connection(self, con, name, lock=None):
        self.connections[name] = (con, lock or asyncio.Lock())

    def get(self, name):
        """(mc, lock) of connection `name`."""
        if name not in self.connections:
            raise CmdError(f"No connection {name!r}" if name else "No connection", ERR_NO_CONNECTION)
        return self.connections[name]

    def find_command(self, conn, name):
        """For frontends: the command `name` stands for on connection `conn` (None: root), else None.
        On a connection that is one of its own, or a session command available everywhere."""
        command = COMMANDS.get((self.context(conn), name))
        if command is None and conn is not None:
            root = COMMANDS.get((None, name))
            command = root if root and root.everywhere else None
        return command

    def scanned_devices(self, kind=None):
        """What the last scan found (of that kind, if given), as (text, hint, aliases) for connect."""
        found = [t for t in self.scanned if kind in (None, t.kind)]
        names = [t.name for t in found if t.name]
        res = []
        for t in found:
            if t.name and names.count(t.name) == 1:
                res.append((t.name, f"{t.kind} {t.address}", ((t.address, f"{t.kind} {t.name}"),)))
            else:
                res.append((t.address, f"{t.kind} {t.name or ''}".strip()))
        return res

    def context(self, conn=None):
        """Key under which the commands of connection `conn` are registered: its type, None for the root ones."""
        return None if conn is None else type(self.get(conn)[0])

    def fallback_cmd(self, conn):
        return FALLBACKS.get(self.context(conn)) if conn else None

    async def disconnect(self, name):
        """Removes connection `name`, and the nodes reached through it; returns their names."""
        self.get(name)
        names = [name] + [n for n, (c, _) in self.connections.items() if getattr(c, "gateway", None) == name]
        removed = [self.connections.pop(n)[0] for n in names]   # first: no new command is to use them
        self.attached = {key: sub for key, sub in self.attached.items() if key[0] not in names}
        self.on_disconnected(names)
        for con in removed:
            try:
                await con.disconnect()
            except Exception as e:   # the others must still be disconnected
                print(f"disconnect failed: {e}", file=sys.stderr)
        return names

    async def lost(self, name, con, reason):
        """Connection `name`, whose object is `con`, dropped by itself."""
        if self.connections.get(name, (None,))[0] is not con:   # already removed
            return
        names = await self.disconnect(name)
        self.emit({"event": "disconnected", "reason": reason, "closed": names}, name)

    def name_of(self, con):
        """The name of the connection whose object is `con`."""
        return next(n for n, (c, _) in self.connections.items() if c is con)

    def emit(self, event, source="-"):
        """Passes what comes by itself to the frontend. `event`: a dict or a meshcore Event;
        `source`: the connection it comes from, "-" for the session."""
        self.display({**to_dict(event), "source": source})

    def emitter(self):
        """emit_result bound to the sink of the calling task: for callbacks, which run in other tasks."""
        return sink.get() or self.display_result

    def emit_result(self, res):
        if res is not None:   # None: already sent to a sink
            self.emitter()(res)

    async def shutdown(self):
        for t in self.tasks:
            t.cancel()
        for mc, _ in list(self.connections.values()):
            try:
                await mc.disconnect()
            except Exception as e:  # the others must still be disconnected
                print(f"disconnect failed: {e}", file=sys.stderr)

@contextlib.asynccontextmanager
async def open_sink(out):
    """Yields write(result) for out = {\"file\": path, \"append\": bool} or {\"pipe\": shell command}, as json."""
    if "file" in out:
        with open(out["file"], "a" if out.get("append") else "w") as f:
            yield lambda res: print(json.dumps(res), file=f)
        return
    p = await asyncio.create_subprocess_shell(out["pipe"], stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    async def relay():   # printed here, not left to the terminal, which the prompt owns
        async for line in p.stdout:
            print(line.decode(errors="replace"), end="", flush=True)
    show = asyncio.create_task(relay())
    try:
        yield lambda res: p.stdin.write(json.dumps(res).encode() + b"\n")
    finally:
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            p.stdin.close()
        await asyncio.gather(p.wait(), show)

def flat(res):
    """The result dicts of a result, in order: a list (of a seq or a par, nested or not) is flattened, None is dropped."""
    if isinstance(res, list):
        return [x for r in res for x in flat(r)]
    return [] if res is None else [res]

async def run_out(sess, cmds):
    """A command with "out": its results go to the sink; None is returned, but for an error."""
    cmds = dict(cmds)
    out = cmds.pop("out")
    try:
        if not isinstance(out, dict) or not ("file" in out or "pipe" in out):
            raise CmdError('out is {"file": path} or {"pipe": command}', ERR_USAGE)
        async with open_sink(out) as write:
            token = sink.set(write)
            try:
                res = await run(sess, cmds)
            finally:
                sink.reset(token)
            if error_code(res):
                return res
            tag = out.get("source")   # what the frontend would have added to a result it displayed itself, for those that do not say where they come from (see run)
            for r in flat(res):
                write({**r, "source": r.get("source", tag)} if tag else r)
    except Exception as e:
        return error_dict(e)

async def run(sess, cmds):
    if isinstance(cmds, dict) and "out" in cmds:
        return await run_out(sess, cmds)
    if isinstance(cmds, dict) and ("seq" in cmds or "par" in cmds):
        kind = "seq" if "seq" in cmds else "par"
        if not isinstance(cmds[kind], list):
            return error_dict(CmdError(f"{kind} is a list of commands", ERR_USAGE))
        if kind == "par":   # at once; run gives errors as results, so one failing does not cancel the others
            return list(await asyncio.gather(*(run(sess, c) for c in cmds["par"])))
        cmds = cmds["seq"]   # one after the other, up to the first error: that is what a list does

    used = {}   # the connection the command ran on, told in its result
    names = []   # the parameters its positional args fill

    async def _run_one(sess, cmds):
        if not isinstance(cmds, dict):
            raise CmdError("Kernel only processes dicts or lists", ERR_USAGE)

        params = dict(cmds)
        name = params.pop("cmd", None)
        conn = params.pop("conn", None)
        args = params.pop("args", [])
        params.pop("source", None)   # not a parameter: the label of the result, see run
        on = sess.context(conn)
        key = (on, name)
        if key not in COMMANDS:
            if conn is None and any(n == name for _, n in COMMANDS):
                raise CmdError(f"{name} needs a conn", ERR_NO_CONNECTION)
            raise CmdError(f"Unknown command {name}", ERR_USAGE)
        cmd = COMMANDS[key]
        names.extend(list(inspect.signature(cmd).parameters)[bool(cmd.on) + bool(cmd.session):])
        if cmd.session: # session is added at runtime
            args = [sess] + args
        if cmd.on:
            used["conn"] = conn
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
        res = error_dict(e)
    res = {**res, **used}
    if isinstance(cmds, dict):
        res["req"] = redacted(cmds, names)
        head, sep, new = str(res.get("text", "")).partition("password now: ")   # the firmware repeats the new password
        if sep and not head:   # its length is kept: the node cuts a long password
            res["text"] = f"{sep}*** ({len(new)} characters)"
    if isinstance(cmds, dict) and cmds.get("source") is not None:   # where the caller says the result comes from, unless it says so itself
        res = {**res, "source": res.get("source", cmds["source"])}
    return res