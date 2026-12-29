"""Help and documentation of the commands. Returns data: how to present it is up to the frontends."""
import inspect
import re

from .. import kernel
from .errors import CmdError, ERR_USAGE
from .introspect import usage, summary, short_options

def list_commands(sess, conn=None):
    """The commands usable on `conn`, as [{name, usage, summary, root}].
    `root` marks those that are not the current connection's own: the interactive frontend needs a leading "/" for them."""
    on = sess.context(conn)
    here = {n: c for (o, n), c in kernel.COMMANDS.items() if o == on}
    found = [(False, n, c) for n, c in here.items()]
    if on is not None:   # the root commands too, those available everywhere not being marked
        found += [(not c.everywhere, n, c) for (o, n), c in kernel.COMMANDS.items() if o is None]
    return [{"name": n, "usage": usage(c), "summary": summary(c), "root": root} for root, n, c in sorted(found, key=lambda f: f[:2])]

def describe_command(sess, name, conn=None):
    """Usage and documentation of one command, looked up like the interactive frontend does:
    among the current connection's commands, then the root ones; "/name" forces a root command."""
    forced = name.startswith("/")
    bare = name[1:] if forced else name
    key = (None if forced else sess.context(conn), bare)
    if key not in kernel.COMMANDS and not forced:
        key = (None, bare)
    if key not in kernel.COMMANDS:
        raise CmdError(f"Unknown command {name}", ERR_USAGE)
    cmd = kernel.COMMANDS[key]
    return {"help": bare, "usage": usage(cmd), "doc": inspect.getdoc(cmd) or "", "shorts": short_options(cmd),
            "root": key[0] is None and conn is not None and not cmd.everywhere}

def run(sess, name=None, conn=None):
    """Result of the help command: the documentation of command `name`, or the list of the commands."""
    return describe_command(sess, name, conn) if name else {"help": None, "commands": list_commands(sess, conn)}

def makedoc():
    """Markdown documentation of all the commands, from their docstrings."""
    def interactive(cmd):
        return getattr(cmd, "interactive", False)
    root = {n: c for (o, n), c in kernel.COMMANDS.items() if o is None}
    sections = [("Root commands", "Usable at any time (typed with a leading `/` in the interactive frontend when a connection is current).",
                 {n: c for n, c in root.items() if not interactive(c)})]
    sections += [(f"{t} commands", f"Usable when the current connection is a {on.__name__}.",
                  {n: c for (o, n), c in kernel.COMMANDS.items() if o == on and root.get(n) is not c and c.name == n})   # short names are not listed twice
                 for on, t in kernel.CONTEXTS.items()]
    sections.append(("Interactive mode commands",
                     "Only in the interactive frontend, usable at any time. In a chat, a line is a message unless it starts with "
                     "`./` (command on the contact), `../` (command of the companion) or `/` (root command). Out of a chat, "
                     "`./` is the current connection and `../` the root.",
                     {n: c for n, c in root.items() if interactive(c)}))
    out = ["# mccli2 commands"]
    for title, when, cmds in sections:
        out += ["", f"## {title}", "", when]
        for _, cmd in sorted(cmds.items()):
            out += ["", f"### `{usage(cmd)}`"]
            doc = re.sub(r"^(\w+): ", r"- `\1`: ", inspect.getdoc(cmd) or "", flags=re.M)
            doc = re.sub(r"[ \t]+$", "", doc, flags=re.M)   # docstrings may have trailing spaces
            if doc:
                out += ["", doc]
            if shorts := short_options(cmd):
                out += ["", "Short options: " + ", ".join(f"`-{s}` = `--{n}`" for s, n in shorts.items())]
    return "\n".join(out) + "\n"

def command_names(ctx):
    """Completion provider for the name parameter of the help command."""
    return [(("/" if c["root"] else "") + c["name"], c["summary"]) for c in list_commands(ctx.sess, ctx.conn)]