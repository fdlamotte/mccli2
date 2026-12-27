# commands available in interactive
from ..commands.base import command
from . import navigation

@command(session=True, everywhere=True,
         complete={"name": lambda ctx: navigation.destinations(navigation.here, ctx.text)})
async def to(sess, name):
    """Go to a connection, or talk to a contact or a channel of a companion.

    name: contact or channel of the current companion; /connection, /connection/contact, .. to go back one level, ../name for a neighbour, / for the root (at the root, the / of a connection is not needed)

    Note: to is always available, even in a chat
    """
    return await navigation.go(navigation.here, name)

to.interactive = True