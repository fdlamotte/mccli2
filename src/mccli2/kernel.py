import asyncio
import contextlib
import contextvars
import json
import inspect

from .helpers.errors import *
from .helpers.jobs import locked
from .helpers.json_tools import to_dict

sink = contextvars.ContextVar("sink", default=None)   # where the results of the current task go, if not displayed

COMMANDS = {}
CONTEXTS = {}   # type of connection -> title in the documentation
FALLBACKS = {}

def contact_allowed(command, contact):
    """Whether a contact-scoped command applies to this contact."""
    types = getattr(command, "contact_types", None)
    return types is None or contact.get("type") in types

# what a result echoes of its request: never the parameters, which may hold a password. `tag`: the caller's, to know which request
ECHOED = ("cmd", "conn", "tag")

def add_context(c, title=None):
    CONTEXTS[c] = title or c.__name__

def register(fn, *, name=None, on=None, everywhere=False, session=False, shorts=None, fallback=False, complete=None, conn_param=None, available=None, interactive=False, locked=True, job=True, shown=(), ends_with_conn=False):
    """Register `fn` as a command (see commands.command, the decorator)."""
    fn.name = name or fn.__name__
    fn.on = on
    fn.session = session
    fn.everywhere = everywhere   # a session command that frontends also accept, as is, on a connection
    fn.shorts = shorts or {}
    fn.complete = complete or {}   # parameter name -> provider of values
    fn.conn_param = conn_param   # parameter a frontend fills with the connection the command is typed on, if not given
    fn.available = available
    fn.interactive = interactive
    fn.locked = locked   # whether it holds the connection's lock while it runs
    fn.job = job   # whether it is listed by jobs and can be killed
    fn.shown = shown   # parameters jobs shows with the name: never a secret
    fn.ends_with_conn = ends_with_conn
    COMMANDS[(on, fn.name)] = fn
    if fallback:
        FALLBACKS[on] = fn
    return fn

@contextlib.asynccontextmanager
async def open_sink(out):
    """Yields write(result) for out = {\"file\": path, \"append\": bool} or {\"pipe\": shell command}, as json."""
    if "file" in out:
        with open(out["file"], "a" if out.get("append") else "w") as f:
            yield lambda res: print(json.dumps(res), file=f, flush=True)
        return
    p = await asyncio.create_subprocess_shell(out["pipe"], stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    async def relay():   # printed here, not left to the terminal, which the prompt owns
        async for line in p.stdout:
            print(line.decode(errors="replace"), end="", flush=True)
    show = asyncio.create_task(relay())
    def write(res):
        if p.returncode is not None or p.stdin.is_closing():
            return False
        p.stdin.write(json.dumps(res).encode() + b"\n")
    try:
        yield write
    finally:
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            p.stdin.close()
        await asyncio.gather(p.wait(), show)
    if p.returncode in (126, 127):   # the shell's own: not executable, not found (the results are lost)
        raise CmdError(f"cannot run {out['pipe']!r}")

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

async def run_group(sess, kind, steps):
    """The results of a seq or a par: a job of its own (so all of it can be killed) if it has several steps."""
    missing = object()
    results = [missing] * len(steps)

    async def step(i):
        results[i] = await run(sess, steps[i])

    async def body():
        if kind == "par":   # at once; run gives errors as results, so one failing does not cancel the others
            await asyncio.gather(*(step(i) for i in range(len(steps))))
        else:               # one after the other, up to the first error
            for i in range(len(steps)):
                await step(i)
                if error_code(results[i]):
                    break

    def done():
        return [r for r in results if r is not missing]

    if len(steps) < 2:
        await body()
        return done()
    try:
        await sess.run_job(body, kind)
    except CmdError as e:   # killed: what was finished is kept
        return done() + [error_dict(e)]
    return done()

async def run(sess, cmds):
    if isinstance(cmds, dict) and "out" in cmds:
        return await run_out(sess, cmds)
    if isinstance(cmds, list):
        return await run_group(sess, "seq", cmds)
    if isinstance(cmds, dict) and ("seq" in cmds or "par" in cmds):
        kind = "seq" if "seq" in cmds else "par"
        if not isinstance(cmds[kind], list):
            return error_dict(CmdError(f"{kind} is a list of commands", ERR_USAGE))
        return await run_group(sess, kind, cmds[kind])

    async def _run_one(sess, cmds):
        if not isinstance(cmds, dict):
            raise CmdError("Kernel only processes dicts or lists", ERR_USAGE)

        params = dict(cmds)
        name = params.pop("cmd", None)
        conn = params.pop("conn", None)
        args = params.pop("args", [])
        for label in ("source", "tag"):   # not parameters: they label the result, see run
            params.pop(label, None)
        on = sess.context(conn)
        key = (on, name)
        if key not in COMMANDS:
            if conn is None and any(n == name for _, n in COMMANDS):
                raise CmdError(f"{name} needs a conn", ERR_NO_CONNECTION)
            raise CmdError(f"Unknown command {name}", ERR_USAGE)
        cmd = COMMANDS[key]
        if cmd.session: # session is added at runtime
            args = [sess] + args
        if cmd.on:
            target, lock = sess.get(conn)
            if cmd.available is not None and not cmd.available(target):
                raise CmdError(f"{name} is not available in this context", ERR_USAGE)
            args = [target] + args
        else:
            lock = contextlib.nullcontext()
        signature = inspect.signature(cmd)
        try:
            bound = signature.bind(*args, **params)  # wrapped commands only fail once awaited
        except TypeError as e:
            raise CmdError(f"Bad parameters for {name}: {e}", ERR_USAGE) from e
        for key, value in bound.arguments.items():   # a json "false" must not count as true
            if isinstance(signature.parameters[key].default, bool) and value not in (None, True, False):
                raise CmdError(f"Bad parameters for {name}: {key} is true or false", ERR_USAGE)
        async def call():
            async with locked(lock) if cmd.on and cmd.locked else contextlib.nullcontext():
                return await cmd(*args, **params)
        if not cmd.job:
            return await call()
        label = " ".join([name] + [str(bound.arguments[p]) for p in cmd.shown if p in bound.arguments])
        return await sess.run_job(call, label, conn, cmd.ends_with_conn)

    try:
        res = to_dict(await _run_one(sess, cmds))
    except Exception as e:
        res = error_dict(e)
    if isinstance(cmds, dict):
        res["req"] = {k: cmds[k] for k in ECHOED if k in cmds}
        head, sep, new = str(res.get("text", "")).partition("password now: ")   # the firmware repeats the new password
        if sep and not head:   # its length is kept: the node cuts a long password
            res["text"] = f"{sep}*** ({len(new)} characters)"
    if isinstance(cmds, dict) and cmds.get("source") is not None:   # where the caller says the result comes from, unless it says so itself
        res = {**res, "source": res.get("source", cmds["source"])}
    return res