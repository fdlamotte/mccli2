# commands available in interactive
from meshcore import MeshCore

from ..backend_companion import MIN_PREFIX, get_channels
from ..commands.base import command
from ..commands.companion import muted_channels, muted_contacts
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

async def unread_of(mc, sess):
    """The muted channels and contacts of a companion, with the number of messages kept of each."""
    counts = sess.kept_counts(mc)
    names = {f"ch{c['channel_idx']}": c["channel_name"] for c in await muted_channels(mc)}
    names |= {c["public_key"][:MIN_PREFIX]: c["adv_name"] for c in await muted_contacts(mc)}
    for key in counts.keys() - names.keys():   # kept, but no longer in the channels or contacts
        if key.startswith("ch"):
            name = next((c["channel_name"] for c in await get_channels(mc) if f"ch{c['channel_idx']}" == key), "")
        else:
            name = (mc.get_contact_by_key_prefix(key) or {}).get("adv_name", "")
        names[key] = name or key
    found = [{"key": k, "name": n, "unread": counts.get(k, 0)} for k, n in names.items()]
    return {"device": (mc.self_info or {}).get("name", ""),
            "unread": sorted(found, key=lambda e: (-e["unread"], e["name"].lower()))}

@command(on=MeshCore, session=True, name="unread")
async def companion_unread(mc, sess):
    """List the muted channels and contacts, with the number of messages not shown yet."""
    return await unread_of(mc, sess)

@command(session=True, everywhere=True, name="unread")
async def session_unread(sess):
    """The unread messages of all the companions."""
    res = []
    for name, (mc, lock) in list(sess.connections.items()):
        if isinstance(mc, MeshCore):
            async with lock:
                res.append({"source": name, **await unread_of(mc, sess)})
    return {"companions": res}
