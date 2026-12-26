import asyncio
import contextlib
import copy
import contextvars
import json
import sys
import inspect

from .helpers.errors import *
from .helpers.json_tools import to_dict

sink = contextvars.ContextVar("sink", default=None)   # where the results of the current task go, if not displayed

COMMANDS = {}
CONTEXTS = {}   # type of connection -> title in the documentation
FALLBACKS = {}

def add_context(c, title=None):
    CONTEXTS[c] = title or c.__name__

def register(fn, *, name=None, on=None, everywhere=False, session=False, shorts=None, fallback=False, complete=None):
    """Register `fn` as a command (see commands.command, the decorator)."""
    fn.name = name or fn.__name__
    fn.on = on
    fn.session = session
    fn.shorts = shorts or {}
    fn.complete = complete or {}   # parameter name -> provider of values
    COMMANDS[(on, fn.name)] = fn
    if everywhere:
        for c in CONTEXTS:
            COMMANDS[(c, fn.name)] = fn
    if fallback:
        FALLBACKS[on] = fn
    return fn

class MeshSession:
    def __init__(self):
        self.connections = {}
        self.current = None
        self.tasks = set()
        self.sync_on_connect = False
        self.scanned = []               # last scan: the Targets it found
        self.scanned_kinds = set()      # the kinds of target a scan has been made of
        self.auto_update_contacts = False   # let meshcore refresh the contacts when nodes advertise or their path changes
        self.select = None              # async (title, text, [(value, label)]) -> the value chosen, None if none: how a frontend that can asks the person to choose
        self.default_out = None         # sink (see run_out) of the results of the lines typed in the interactive frontend, if they have none
        self.startup_scan = False       # let the frontend scan before it connects the devices asked for at startup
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

    def at(self, conn):
        """The session as seen when connection `conn` is the current one: a view, it shares everything else."""
        self.get(conn)   # no such connection: CmdError
        view = copy.copy(self)
        view.current = conn
        return view

    def find_command(self, name, root=False):
        """The command called `name` that the current connection offers, or the root one if `root`; None if there is none."""
        return COMMANDS.get((self.context(root), name))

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

    def context(self, root=False):
        """Key under which the commands usable now are registered: the type of the current connection, None for the root ones."""
        return None if root or self.current is None else type(self.get()[0])

    def fallback_cmd(self):
        con = self.connections.get(self.current)
        return FALLBACKS.get(type(con[0])) if con else None

    def emit(self, event):
        self.display(event)

    def emitter(self):
        """emit_result bound to the sink of the calling task: for callbacks, which run in other tasks."""
        return sink.get() or self.display_result

    def emit_result(self, res):
        if res is not None:   # None: already sent to a sink
            self.emitter()(res)

    async def shutdown(self):
        for t in self.tasks:
            t.cancel()
        for mc, _ in self.connections.values():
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
        for r in res:
            yield from flat(r)
    elif res is not None:
        yield res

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

    async def _run_one(sess, cmds):
        if not isinstance(cmds, dict):
            raise CmdError("Kernel only processes dicts or lists", ERR_USAGE)

        params = dict(cmds)
        name = params.pop("cmd", None)
        conn = params.pop("conn", None)
        args = params.pop("args", [])
        params.pop("source", None)   # not a parameter: the label of the result, see run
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
    if isinstance(cmds, dict):
        res["req"] = {k: "***" if k in ("password", "pin") and v else v for k, v in cmds.items()}
    if isinstance(cmds, dict) and cmds.get("source") is not None:   # where the caller says the result comes from, unless it says so itself
        res = {**res, "source": res.get("source", cmds["source"])}
    return res