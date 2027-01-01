# commands available in interactive
from meshcore import MeshCore

from ..backend_companion import MIN_PREFIX, get_channels
from ..commands.base import command
from ..commands.channels import muted_channels
from ..commands.contacts import muted_contacts
from . import navigation, prompt
from .formatter import add_formatter, remove_formatter
from ..helpers.errors import CmdError

@command(session=True, everywhere=True, interactive=True,
         complete={"name": lambda ctx: navigation.destinations(navigation.here, ctx.text)})
async def to(sess, name):
    """Go to a connection, or talk to a contact or a channel of a companion.

    name: contact or channel of the current companion; /connection, /connection/contact, .. to go back one level, ../name for a neighbour, / for the root (at the root, the / of a connection is not needed)

    Note: to is always available, even in a chat
    """
    return await navigation.go(navigation.here, name)

@command(session=True, interactive=True)
async def preset_scope(sess, name=None, scope=None):
    """
    Scope of a channel or contact for the companions connected from now on

    name: channel or contact name; nothing lists the presets
    scope: scope name, * for unscoped, 0 removes the preset; nothing shows it
    """
    presets = sess.preset_scopes
    if name is None:
        return {"preset_scopes": dict(presets)}
    if scope in ("0", ""):
        presets.pop(name.lower(), None)
    elif scope is not None:
        presets[name.lower()] = scope
    return {"name": name, "scope": presets.get(name.lower())}

@command(session=True, interactive=True)
async def preset_mute(sess, name=None):
    """
    Mute a channel or contact on the companions connected from now on

    name: channel or contact name; nothing lists the presets
    """
    if name is None:
        return {"preset_mutes": sorted(sess.preset_mutes)}
    sess.preset_mutes.add(name.lower())
    return {"name": name, "mute": "on"}

@command(session=True, interactive=True)
async def preset_unmute(sess, name=None):
    """
    Remove a mute preset

    name: channel or contact name; nothing removes all the presets
    """
    if name is None:
        sess.preset_mutes.clear()
        return {"preset_mutes": []}
    sess.preset_mutes.discard(name.lower())
    return {"name": name, "mute": "off"}

@command(session=True, shorts={"d": "delete", "e": "empty"}, interactive=True)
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

@command(session=True, name="unread", interactive=True)
async def session_unread(sess):
    """The unread messages of all the companions."""
    res = []
    for name, (mc, lock) in list(sess.connections.items()):
        if isinstance(mc, MeshCore):
            async with lock:
                res.append({"source": name, **await unread_of(mc, sess)})
    return {"companions": res}

@command(session=True, shorts={"d": "delete"}, interactive=True)
async def set_prompt(sess, script=None, delete=False):
    """Set the prompt, as a jq script.

    script: gives the text from: conn, type (companion, link or serial), device, gateway, peer, chat (contact or channel), companion (the connection gone through), target (who is talked to: the peer, or the node of a link), kind (client, repeater, room, sensor or channel), contact, channel, path, scope, unread, total_unread; colors as for formatter; helpers: route, scoped, waiting (|path, |scope, (unread), empty if none), tint(kind), colored(text) by the kind of the target; nothing shows the current one
    delete: -d; go back to the default prompt
    """
    if delete:
        sess.prompt = None
    elif script is None:
        return {"prompt": sess.prompt[0] if sess.prompt else prompt.DEFAULT}
    else:
        try:
            fn = prompt.compiled(script)
            fn(prompt.data(navigation.here))   # an error of the script is better told now
        except Exception as e:
            raise CmdError(f"bad prompt: {e}")
        sess.prompt = (script, fn)
    return {"status": "ok"}