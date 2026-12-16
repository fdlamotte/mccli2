import inspect
import asyncio
import contextlib

COMMANDS = {}

class CmdError(Exception):
    """A command failed; frontends decide how to report it."""

def command(fn = None, *, name = None, session=False):
    """ Decorator to register a comand """
    def register(fn):
        COMMANDS [name or fn.__name__] = fn
        fn.session = session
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

    def add_connection(self, con, name=None):
        if name is None:
            name = con.name
        self.connections[name] = (con, asyncio.Lock())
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
        for c in cmds:
            async for r in run(sess, c):
                yield r

    elif isinstance(cmds, dict):
        params = dict(cmds)
        name = params.pop("cmd", None)
        conn = params.pop("conn", None)
        args = params.pop("args", [])
        if name not in COMMANDS:
            raise CmdError(f"Unknown command {name}")
        cmd = COMMANDS[name]
        if cmd.session:
            target, lock = sess, contextlib.nullcontext()   # no radio, no lock
        else:
            target, lock = sess.get(conn)                   # CmdError if none
        try:
            res = cmd(target, *args, **params)              # runs nothing yet
        except TypeError as e:
            raise CmdError(f"Bad parameters for {name}: {e}") from e
        async with lock:                                    # one command at a time per radio
            if inspect.isasyncgen(res):
                async for r in res:
                    yield r
            else:
                yield await res
    else:
        raise CmdError("Kernel only processes dicts or lists")