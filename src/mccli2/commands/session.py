"""Commands of the session itself: current connection, help, output. Available whatever the current connection."""
from ..helpers.errors import CmdError, ERR_NO_CONNECTION
from ..helpers import helpdoc
from .base import command

def complete_connection(ctx):
    return [(n, type(c).__name__) for n, (c, _) in ctx.sess.connections.items()] + [("/", "no connection")]

@command(session=True, everywhere=True, complete={"name": complete_connection})
async def to(session, name):
    """Switch connection ("/" for none)."""
    if name == "/":
        session.current = None
    elif name not in session.connections:
        raise CmdError(f"No connection {name!r}", ERR_NO_CONNECTION)
    else:
        session.current = name
    return {"current": name}

@command(session=True)
async def connections(session):
    """List connections."""
    return {"connections": list(session.connections), "current": session.current}

@command(session=True, everywhere=True, name="help", complete={"name": helpdoc.command_names})
async def help_command(session, name=None):
    """List commands, or document one.

    name: command ("/name" for root)
    """
    return helpdoc.run(session, name)

@command(session=True)
async def output(session, shell=None):
    """Show, set or clear the default output of the interactive frontend.

    The results of a line without | > or >> are piped to this shell command, as json, one document per line.

    shell: shell command, quoted (`output "jq -Cc ."`); off to clear; nothing to show the current one
    """
    if shell is not None:
        session.default_out = None if shell == "off" else {"pipe": shell}
    return {"output": session.default_out["pipe"] if session.default_out else None}
