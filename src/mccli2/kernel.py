import asyncio
import contextlib
import functools
import inspect

from meshcore import MeshCore

COMMANDS = {}
CONTEXTS = []
FALLBACKS = {}

def add_context(c):
    CONTEXTS.append(c)

class CmdError(Exception):
    """A command failed; frontends decide how to report it."""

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
        self.display = lambda event: print(event)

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

    def fallback_cmd(self):
        con = self.connections.get(self.current)
        return FALLBACKS.get(type(con[0])) if con else None

    def emit(self, event):
        self.display(event)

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
        else:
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