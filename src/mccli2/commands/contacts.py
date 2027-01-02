"""Local contact management commands."""
from meshcore import MeshCore
from meshcore.events import Event

from ..backend_companion import contacts_of, contact_scope_of, is_muted, load_contacts, MIN_PREFIX, resolve_contact, set_muted
from ..helpers.errors import CmdError, ERR_USAGE
from ..helpers.jobs import locked
from .base import command

def _manual_add_enabled(mc):
    return bool((getattr(mc, "self_info", None) or {}).get("manual_add_contacts"))

def _pending_contacts(ctx):
    pending = getattr(ctx.target, "pending_contacts", {})
    return [(contact.get("adv_name") or key, "pending contact",
             ((key, "pending contact"),))
            for key, contact in pending.items()]

def _pending_contact(mc, value):
    pending = getattr(mc, "pending_contacts", {})
    matches = [(key, contact) for key, contact in pending.items()
               if str(value) and key.lower().startswith(str(value).lower())
               or contact.get("adv_name", "").lower() == str(value).lower()]
    if len(matches) > 1:
        raise CmdError(f"ambiguous pending contact: {value}", ERR_USAGE)
    return matches[0] if matches else (None, None)

async def _write_contact(mc, key, node_type, name):
    if not isinstance(key, str) or len(key) != 64:
        raise CmdError("key must be a 64-character hexadecimal public key", ERR_USAGE)
    if len(str(name).encode()) > 31:
        raise CmdError("name must be at most 31 bytes", ERR_USAGE)
    try:
        bytes.fromhex(key)
        node_type = int(node_type, 0) if isinstance(node_type, str) else int(node_type)
    except (TypeError, ValueError):
        raise CmdError("type must be a number from 0 to 255", ERR_USAGE) from None
    if not 0 <= node_type <= 0xff:
        raise CmdError("type must be a number from 0 to 255", ERR_USAGE)
    await load_contacts(mc)
    if key.lower() in mc.contacts:
        raise CmdError("contact already exists; use the contact management command to update it", ERR_USAGE)
    contact = {
        "public_key": key.lower(), "type": node_type, "flags": 0,
        "out_path_len": -1, "out_path": "", "out_path_hash_mode": 0,
        "adv_name": str(name), "adv_lat": 0, "adv_lon": 0, "last_advert": 0,
    }
    result = await mc.commands.add_contact(contact)
    if isinstance(result, Event) and result.is_error():
        return result
    if mc.contacts or not mc.contacts_dirty:
        mc.contacts[contact["public_key"]] = contact
    return result

@command(on=MeshCore)
async def contacts(mc):
    """List contacts."""
    return {"contacts": await load_contacts(mc)}

@command(on=MeshCore)
async def reload_contacts(mc):
    """Reload all contacts from the companion."""
    old_contacts = getattr(mc, "contacts", None)
    mc.contacts = {}
    result = await mc.commands.get_contacts(lastmod=0)
    if isinstance(result, Event) and result.is_error() and old_contacts is not None:
        mc.contacts = old_contacts
    return result

@command(on=MeshCore)
async def card(mc):
    """Export this companion's own card."""
    return await mc.commands.export_contact()

@command(on=MeshCore)
async def import_contact(mc, uri):
    """Import a contact card."""
    if not isinstance(uri, str) or not uri.startswith("meshcore://"):
        raise CmdError("contact card must start with meshcore://", ERR_USAGE)
    try:
        card_data = bytes.fromhex(uri.removeprefix("meshcore://"))
    except ValueError:
        raise CmdError("contact card must contain hexadecimal data", ERR_USAGE) from None
    result = await mc.commands.import_contact(card_data)
    if not (isinstance(result, Event) and result.is_error()):
        await mc.commands.get_contacts()
    return result

@command(on=MeshCore, complete={"node": lambda ctx: contacts_of(ctx.target, text=ctx.text)})
async def remove_contact(mc, node):
    """Remove a contact."""
    contact = await resolve_contact(mc, node)
    result = await mc.commands.remove_contact(contact["public_key"])
    if not (isinstance(result, Event) and result.is_error()):
        mc.contacts.pop(contact["public_key"], None)
    return result

@command(on=MeshCore)
async def add_contact(mc, key, type, name):
    """Add a contact manually."""
    return await _write_contact(mc, key, type, name)

def _other_companions(ctx):
    source = getattr(ctx.target, "mc", ctx.target)
    return [(name, "companion") for name in ctx.sess.connections
            if name != ctx.sess.name_of(source)]

@command(applyToContacts=True, session=True, complete={"destination": _other_companions})
async def contact_copy(mc, contact, session, destination):
    """Copy a contact to another connected companion."""
    if destination == session.name_of(mc):
        raise CmdError("destination must be another companion", ERR_USAGE)
    target, lock = session.get(destination)
    async with locked(lock):
        return await _write_contact(target, contact["public_key"], contact["type"], contact["adv_name"])

@command(on=MeshCore, available=_manual_add_enabled,
         complete={"contact": _pending_contacts})
async def add_pending(mc, contact):
    """Add a pending contact."""
    key, pending = _pending_contact(mc, contact)
    if pending is None:
        raise CmdError(f"pending contact not found: {contact}", ERR_USAGE)
    return await _write_contact(mc, key, pending["type"], pending["adv_name"])

@command(on=MeshCore, available=_manual_add_enabled)
async def flush_pending(mc):
    """Remove all pending contacts."""
    mc.pending_contacts.clear()
    return {"pending_contacts": []}

@command(on=MeshCore, available=_manual_add_enabled)
async def pending_contacts(mc):
    """List pending contacts."""
    return {"pending_contacts": getattr(mc, "pending_contacts", {})}

@command(on=MeshCore, complete={"node": lambda ctx: contacts_of(ctx.target, text=ctx.text)})
async def contact_scope(mc, node=None, scope=None):
    """Show or set a contact's flood scope."""
    if node is None:
        await mc.ensure_contacts()
        return {"contact_scopes": {c["adv_name"]: s for c in mc.contacts.values()
                                   if (s := contact_scope_of(mc, c))}}
    contact = await resolve_contact(mc, node)
    if scope is not None:
        if not isinstance(getattr(mc, "contact_scopes", None), dict):
            mc.contact_scopes = {}
        mc.contact_scopes[contact["public_key"]] = "" if scope == "0" else scope
    return {"contact": contact["adv_name"], "scope": contact_scope_of(mc, contact)}

async def muted_contacts(mc):
    await mc.ensure_contacts()
    return [c for c in mc.contacts.values() if is_muted(mc, c["public_key"][:MIN_PREFIX])]

@command(on=MeshCore, complete={"node": lambda ctx: contacts_of(ctx.target, text=ctx.text)})
async def contact_mute(mc, node=None):
    """Mute a contact on this companion."""
    if node is None:
        return {"contact_mutes": [c["adv_name"] for c in await muted_contacts(mc)]}
    contact = await resolve_contact(mc, node)
    set_muted(mc, contact["public_key"][:MIN_PREFIX], True)
    return {"contact": contact["adv_name"], "mute": "on"}

@command(on=MeshCore, session=True, complete={"node": lambda ctx: contacts_of(ctx.target, text=ctx.text)})
async def contact_unmute(mc, sess, node=None):
    """Unmute a contact on this companion."""
    found = await muted_contacts(mc) if node is None else [await resolve_contact(mc, node)]
    for contact in found:
        set_muted(mc, contact["public_key"][:MIN_PREFIX], False)
    sess.show_kept()
    if node is None:
        return {"contact_unmuted": [c["adv_name"] for c in found]}
    return {"contact": found[0]["adv_name"], "mute": "off"}