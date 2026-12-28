"""Help command"""
from ..helpers import helpdoc
from .base import command

@command(session=True, everywhere=True, name="help", conn_param="of",
         complete={"name": helpdoc.command_names, "of": lambda ctx: list(ctx.sess.connections)})
async def help_command(session, name=None, of=None):
    """List commands, or document one.

    name: command ("/name" for root)
    of: connection whose commands are meant (default: the root ones)
    """
    return helpdoc.run(session, name, of)