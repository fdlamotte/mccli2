# commands available in interactive
from ..commands.base import command
from . import navigation
from .formatter import add_formatter, remove_formatter
from ..helpers.errors import CmdError

@command(session=True, everywhere=True,
         complete={"name": lambda ctx: navigation.destinations(navigation.here, ctx.text)})
async def to(sess, name):
    """Go to a connection, or talk to a contact or a channel of a companion.

    name: contact or channel of the current companion; /connection, /connection/contact, .. to go back one level, ../name for a neighbour, / for the root (at the root, the / of a connection is not needed)

    Note: to is always available, even in a chat
    """
    return await navigation.go(navigation.here, name)

to.interactive = True

@command(session=True, shorts={"d": "delete", "e": "empty"})
async def formatter (sess, key, command=None, delete=False, empty=False):
    """ Manage formatters

    key: a command or an event
    command: jq string
    delete: delete entry from the dict
    empty: make an empty formatter 
    """
    if delete:
        remove_formatter(key)
    elif empty:
        add_formatter(key, "empty")
    elif command == None:
        raise CmdError("You need to specify a command")
    else:
        add_formatter(key, command)
    return {"status": "ok"}