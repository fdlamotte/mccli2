"""What a registered command tells about itself: parameters, usage, summary, short options; lookup by name."""
import inspect

from .. import kernel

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

def short_options(cmd):
    return {**{p.name: p.name for p in user_params(cmd) if len(p.name) == 1}, **cmd.shorts}

def lookup(sess, word):
    """(name, command) of a word typed by the user: "/name" is a root command, else one of the current connection's."""
    root = word.startswith("/")
    name = word[1:] if root else word
    return name, kernel.COMMANDS.get((sess.context(root), name))