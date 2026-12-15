
COMMANDS = {}

class CmdError(Exception):
    """A command failed; frontends decide how to report it."""

def command(fn = None, name = None):
    """ Decorator to register a comand """
    def register(fn):
        COMMANDS [name or fn.__name__] = fn
        return fn
    return register(fn) if fn else register


async def run(mc, cmds):
    """ cmds can either be a dict: one command or an array"""
    if isinstance(cmds, list):
        results = []
        for c in cmds:
            results.append(await run (mc, c))
        return results
    
    elif isinstance(cmds, dict):
        name = cmds["cmd"]
        params = dict(cmds)
        del params["cmd"]
        if name in COMMANDS:
            fn = COMMANDS[name]
            return await fn(mc, **params)
        else:
            raise CmdError(f"Unknown command {name}")

    else:
        raise CmdError(f"Kernel only processes dicts or lists")