import asyncio
import contextlib

COMMANDS = {}
CONTEXTS = []

def add_context(c):
    CONTEXTS.append(c)

class CmdError(Exception):
    """A command failed; frontends decide how to report it."""

def command(fn = None, *, name=None, on=None, everywhere=False, session=False, shorts={}):
    """ Decorator to register a comand """
    def register(fn):
        COMMANDS [(on, name or fn.__name__)] = fn
        if everywhere:
            for c in CONTEXTS:
                COMMANDS[(c, name or fn.__name__)] = fn
        fn.on = on
        fn.session = session
        fn.shorts = shorts
        return fn
    return register(fn) if fn else register

class MeshSession:
    def __init__(self):
        self.connections = {}
        self.current = None
        self.tasks = set()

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
            raise CmdError(f"No connection {name!r}" if name else "No connection")
        return self.connections[name]

    async def shutdown(self):
        for t in self.tasks:
            t.cancel()
        for mc, _ in self.connections.values():
            await mc.disconnect()

async def run(sess, cmds):
    if isinstance(cmds, list):
        results = []
        for c in cmds:
            results.append(await run(sess, c))
        return results

    elif isinstance(cmds, dict):
        params = dict(cmds)
        name = params.pop("cmd", None)
        conn = params.pop("conn", None)
        args = params.pop("args", [])
        if conn == "." or conn is None and not (None, name) in COMMANDS:
        # if no conn is specified, priority to session else current connection
            conn = sess.current
        on = type(sess.get(conn)[0]) if conn else None 
        key = (on, name)
        if (on, name) not in COMMANDS:
            raise CmdError(f"Unknown command {name}")
        cmd = COMMANDS[key]
        if cmd.session: # session is added at runtime
            args = [sess] + args
        if cmd.on:
            target, lock = sess.get(conn)
            args = [target] + args 
        else:
            lock = contextlib.nullcontext()
        try:
            res = cmd(*args, **params)
        except TypeError as e:
            raise CmdError(f"Bad parameters for {name}: {e}") from e
        async with lock:
            return await res
    else:
        raise CmdError("Kernel only processes dicts or lists")