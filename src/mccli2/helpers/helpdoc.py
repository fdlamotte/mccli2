"""Help and documentation of the commands. Returns data: how to present it is up to the frontends."""
import inspect
import re

from .. import kernel
from .errors import CmdError, ERR_USAGE
from .introspect import usage, summary, short_options

def list_commands(sess):
    """The commands usable now, as [{name, usage, summary, root}].
    `root` marks those that are not the current connection's own: the interactive frontend needs a leading "/" for them."""
    on = sess.context()
    here = {n: c for (o, n), c in kernel.COMMANDS.items() if o == on}
    found = [(False, n, c) for n, c in here.items()]
    if on is not None:   # the root commands too, except those that are also registered for this connection (everywhere=True)
        found += [(True, n, c) for (o, n), c in kernel.COMMANDS.items() if o is None and here.get(n) is not c]
    return [{"name": n, "usage": usage(c), "summary": summary(c), "root": root} for root, n, c in sorted(found, key=lambda f: f[:2])]

def describe_command(sess, name):
    """Usage and documentation of one command, looked up like the interactive frontend does:
    among the current connection's commands, then the root ones; "/name" forces a root command."""
    forced = name.startswith("/")
    bare = name[1:] if forced else name
    key = (sess.context(forced), bare)
    if key not in kernel.COMMANDS and not forced:
        key = (None, bare)
    if key not in kernel.COMMANDS:
        raise CmdError(f"Unknown command {name}", ERR_USAGE)
    cmd = kernel.COMMANDS[key]
    return {"help": bare, "usage": usage(cmd), "doc": inspect.getdoc(cmd) or "", "shorts": short_options(cmd),
            "root": key[0] is None and sess.context() is not None}

def run(sess, name=None):
    """Result of the help command: the documentation of command `name`, or the list of the commands."""
    return describe_command(sess, name) if name else {"help": None, "commands": list_commands(sess)}

def makedoc():
    """Markdown documentation of all the commands, from their docstrings."""
    root = {n: c for (o, n), c in kernel.COMMANDS.items() if o is None}
    out = ["# mccli2 commands"]
    for on, title, when in [(None, "Root commands", "Usable at any time (typed with a leading `/` in the interactive frontend when a connection is current).")] + \
                           [(c, f"{t} commands", f"Usable when the current connection is a {c.__name__}.") for c, t in kernel.CONTEXTS.items()]:
        cmds = sorted(((n, c) for (o, n), c in kernel.COMMANDS.items() if o == on and (on is None or root.get(n) is not c)), key=lambda nc: nc[0])
        out += ["", f"## {title}", "", when]
        for _, cmd in cmds:
            out += ["", f"### `{usage(cmd)}`"]
            doc = re.sub(r"^(\w+): ", r"- `\1`: ", inspect.getdoc(cmd) or "", flags=re.M)
            if doc:
                out += ["", doc]
            if shorts := short_options(cmd):
                out += ["", "Short options: " + ", ".join(f"`-{s}` = `--{n}`" for s, n in shorts.items())]
    return "\n".join(out) + "\n"

def command_names(ctx):
    """Completion provider for the name parameter of the help command."""
    return [(("/" if c["root"] else "") + c["name"], c["summary"]) for c in list_commands(ctx.sess)]