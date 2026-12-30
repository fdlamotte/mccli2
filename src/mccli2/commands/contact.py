"""Commands on a contact: on a companion (given the contact's name) or on a node connection (the node itself)."""
import re

from meshcore.events import Event

from ..backend_companion import send_cmd, send_msg_acked
from ..backend_mesh import MeshLink
from ..helpers.errors import CmdError, ERR_USAGE, cli_reply
from ..helpers.json_tools import event_to_dict
from .base import command

CONTACT_ALIASES = {}
CONTACT_FLAG_BITS = {
    "starred": 0x01,
    "favorite": 0x01,
    "favourite": 0x01,
    "telem_base": 0x02,
    "telem_loc": 0x04,
    "telem_env": 0x08,
    "remote_cli": 0x10,
}
CONTACT_FLAG_CANONICAL = ("starred", "telem_base", "telem_loc", "telem_env", "remote_cli")
CONTACT_WRITABLE = {   # the limits are those of the fields of the frame
    "adv_name": lambda value: _name_value(value),
    "adv_lat": lambda value: _in_range(float(value), -90, 90),
    "adv_lon": lambda value: _in_range(float(value), -180, 180),
    "flags": lambda value: _in_range(_int_value(value), 0, 0xff),
    "last_advert": lambda value: _in_range(_int_value(value), 0, 0xffffffff),
}
CONTACT_READ_ONLY = {
    "public_key", "type", "out_path", "out_path_len", "out_path_hash_mode", "lastmod",
}

def _int_value(value):
    if not isinstance(value, str):
        return int(value)
    return int(value, 16 if value.lower().startswith("0x") else 10)

def _in_range(value, low, high):
    if not low <= value <= high:   # false for nan too
        raise ValueError
    return value

def _name_value(value):
    value = str(value)
    if len(value.encode()) > 31:
        raise ValueError
    return value

def _coords_value(value):
    if isinstance(value, dict):
        lat, lon = value["lat"], value["lon"]
    else:
        lat, sep, lon = str(value).partition(",")
        if not sep or not lon:
            raise ValueError
    return (_in_range(float(lat), -90, 90), _in_range(float(lon), -180, 180))

def _flag_bits(flags):
    return {name: bool(flags & CONTACT_FLAG_BITS[name]) for name in CONTACT_FLAG_CANONICAL}

def _flag_mask(name):
    return CONTACT_FLAG_BITS.get(name)

def _flag_text(flags):
    names = [name for name in CONTACT_FLAG_CANONICAL if flags & CONTACT_FLAG_BITS[name]]
    unknown = flags & ~sum(CONTACT_FLAG_BITS[name] for name in CONTACT_FLAG_CANONICAL)
    if unknown:
        names.append(f"unknown=0x{unknown:x}")
    return f"0x{flags:02x} ({', '.join(names) if names else 'none'})"

@command(applyToContacts=True, key_size=6,
         shorts={"r": "retries", "a": "floodAfter", "f": "maxFlood", "t": "timeout", "n": "noack"})
async def msg(mc, contact, text, *, retries=0, floodAfter=2, maxFlood=1, timeout=0.0, noack=False):
    """Send a message, and wait for its ack.

    node: contact name (companion only)
    text: message
    retries: -r; how many times to send again if no ack comes back (interactive: 3 by default)
    floodAfter: -a; attempts made on the known path before it is reset, to flood
    maxFlood: -f; maximum attempts made while flooding
    timeout: -t; seconds to wait for the ack of each attempt (0: what the companion suggests)
    noack: -n; send once and do not wait for the ack
    """
    if not 0 <= retries <= 255 or floodAfter < 0 or not 0 <= maxFlood <= 255 or timeout < 0:   # attempt is a byte
        raise CmdError("retries is 0 to 255, floodAfter and maxFlood are 0 to 255, timeout is not negative", ERR_USAGE)
    if noack:
        return await mc.commands.send_msg(contact, text)
    return await send_msg_acked(mc, contact, text, retries, floodAfter, maxFlood, timeout)

@command(applyToContacts=True, key_size=32)
async def reset_path(mc, contact):
    """Reset the path to a contact."""
    return await mc.commands.reset_path(contact)

@command(applyToContacts=True)
async def path(mc, contact):
    """Show the path to a contact."""
    path = contact["out_path"]
    path_len = contact["out_path_len"]
    return {"adv_name" : contact["adv_name"],
            "out_path_hash_mode" : contact["out_path_hash_mode"],
            "out_path_len" : path_len,
            "out_path" : path}

@command(applyToContacts=True)
async def contact_change_path(mc, contact, path):
    """Set the path to a contact.

    node: contact name (companion only)
    path: hops in hex, like aabb,ccdd, with an optional :mode (bytes per hop, minus 1); 0 for direct
    """
    hops, mode = await _parse_path(mc, path)
    updated = dict(contact)   # meshcore writes the new path in it, even if the device then refuses it
    res = await mc.commands.change_contact_path(updated, "".join(hops) + (f":{mode}" if hops else ""))
    if not (isinstance(res, Event) and res.is_error()):
        contact.update(updated)
    return res

async def _parse_path(mc, path):
    """(hops, path hash mode) of a typed path; ([], None) for a direct one."""
    if path == "0":
        return [], None
    bad = CmdError(f"Bad path format {path}", ERR_USAGE)
    spec, colon, mode = path.partition(":")
    hops = spec.split(",")
    if not all(re.fullmatch("(?:[0-9a-fA-F]{2})+", hop) for hop in hops):
        raise bad
    if colon:
        if mode not in ("0", "1", "2", "3"):
            raise bad
        mode = int(mode)
    elif len(hops) > 1:
        mode = len(hops[0]) // 2 - 1
    else:   # one block of hex: cut as the device does
        res = await mc.commands.send_device_query()
        if res.is_error():
            error = event_to_dict(res)   # no answer and refused have their own codes
            raise CmdError(f"could not read the path hash mode: {error['error']}", error["error_code"])
        mode = res.payload.get("path_hash_mode", 0)
    width = 2 * (mode + 1)
    if len(hops) == 1:
        hops = [spec[i:i + width] for i in range(0, len(spec), width)]
    # a path is at most 64 bytes and 63 hops
    if mode > 3 or any(len(hop) != width for hop in hops) or len(hops) > 63 or len(hops) * width > 128:
        raise bad
    return hops, mode

@command(applyToContacts=True)
async def contact_info(mc, contact):
    """Show a contact."""
    return contact

@command(applyToContacts=True, shorts={"j": "json"})
async def contact_get(mc, contact, name=None, json=False):
    """Get a contact field, or the complete contact."""
    if name is None:
        return contact
    name = CONTACT_ALIASES.get(name, name)
    if name == "adv_coords":
        return {"lat": contact["adv_lat"], "lon": contact["adv_lon"]}
    if name == "flags":
        flags = contact["flags"]
        result = {"value": flags, "bits": _flag_bits(flags)} if json else _flag_text(flags)
        return {"setting": name, "value": result, **({"_json": True} if json else {})}
    if name == "flags.bits":
        return _flag_bits(contact["flags"])
    if name.startswith("flags."):
        flag = name.removeprefix("flags.")
        mask = _flag_mask(flag)
        if mask is None:
            raise CmdError(f"unknown contact flag: {flag}", ERR_USAGE)
        return bool(contact["flags"] & mask)
    if name in contact:
        return contact[name]
    return cli_reply(await send_cmd(mc, contact, f"get {name}"))

@command(applyToContacts=True)
async def contact_set(mc, contact, name, value):
    """Set a contact field, or fall back to the contact's CLI."""
    name = CONTACT_ALIASES.get(name, name)
    if name == "adv_coords":
        try:
            lat, lon = _coords_value(value)
        except (KeyError, TypeError, ValueError):
            raise CmdError(f"invalid value for {name}: {value}", ERR_USAGE) from None
        updated = dict(contact)
        updated.update(adv_lat=lat, adv_lon=lon)
        res = await mc.commands.update_contact(updated)
        if not (isinstance(res, Event) and res.is_error()):
            contact.update(updated)
        return res
    if name.startswith("flags."):
        flag = name.removeprefix("flags.")
        mask = _flag_mask(flag)
        if mask is None:
            raise CmdError(f"unknown contact flag: {flag}", ERR_USAGE)
        try:
            enabled = value if isinstance(value, bool) else value.lower() in ("1", "true", "yes", "on")
            if not isinstance(value, bool) and value.lower() not in ("0", "1", "true", "false", "yes", "no", "on", "off"):
                raise ValueError
        except (AttributeError, ValueError):
            raise CmdError(f"invalid value for {name}: {value}", ERR_USAGE) from None
        flags = contact["flags"] | mask if enabled else contact["flags"] & ~mask
        return await contact_set(mc, contact, "flags", str(flags))
    if name in CONTACT_READ_ONLY:
        raise CmdError(f"{name} is read-only", ERR_USAGE)
    parser = CONTACT_WRITABLE.get(name)
    if parser is None:
        return {"text": cli_reply(await send_cmd(mc, contact, f"set {name} {value}"))}
    try:
        value = parser(value)
    except (TypeError, ValueError):
        raise CmdError(f"invalid value for {name}: {value}", ERR_USAGE) from None
    updated = dict(contact)
    updated[name] = value
    res = await mc.commands.update_contact(updated)
    if not (isinstance(res, Event) and res.is_error()):
        contact.update(updated)
    return res

@command(applyToContacts=True)
async def contact_cli(mc, contact, text):
    """Run a line in a contact's CLI."""
    return {"text": cli_reply(await send_cmd(mc, contact, text))}

@command(applyToContacts=True, shorts={"p":"password", "t":"timeout", "a":"nowait"})
async def login(mc, contact, password="", timeout=0.0, nowait=False):
    """Log into a repeater, room or sensor.

    node: contact name (companion only)
    password: -p
    timeout: -t; seconds to wait for the answer (0: what the companion suggests)
    nowait: -a; only send the login: the answer is shown when it comes, until another login or request replaces it
    """
    link = MeshLink(mc, contact, None)   # no connection is made
    password = "" if password is None else str(password)   # a json caller may give digits as a number
    if nowait:
        dropped = await link.send_login(password)
        return {"login": "sent", "node": link.contact["adv_name"], **({"dropped": dropped} if dropped else {})}
    await link.login(password, timeout)
    return {"logged_in": link.contact["adv_name"]}