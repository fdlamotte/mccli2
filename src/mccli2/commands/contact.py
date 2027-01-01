"""Commands on a contact: on a companion (given the contact's name) or on a node connection (the node itself)."""
import json
import re

from meshcore.events import Event
from meshcore.packets import AdvType

from ..backend_companion import send_cmd, send_msg_acked
from ..backend_mesh import MeshLink
from ..helpers.duration import parse_duration
from ..helpers.errors import CmdError, ERR_NO_REPLY, ERR_USAGE, cli_reply
from ..helpers.json_tools import event_to_dict
from .base import command

CONTACT_FLAG_BITS = {
    "starred": 0x01,
    "telem_base": 0x02,
    "telem_loc": 0x04,
    "telem_env": 0x08,
    "remote_cli": 0x10,
}

def _flag_text(flags):
    names = [name for name, mask in CONTACT_FLAG_BITS.items() if flags & mask]
    unknown = flags & ~sum(CONTACT_FLAG_BITS.values())
    if unknown:
        names.append(f"unknown=0x{unknown:x}")
    return f"0x{flags:02x} ({', '.join(names) if names else 'none'})"

def _complete_flag(ctx):
    return CONTACT_FLAG_BITS

def _complete_bool(ctx):
    return ("true", "false")

def _flag_value(value):
    if isinstance(value, bool):
        return value
    if not isinstance(value, str) or value.lower() not in ("0", "1", "true", "false", "yes", "no", "on", "off"):
        raise ValueError
    return value.lower() in ("1", "true", "yes", "on")

def _flag_result(flags, json):
    return {"value": flags, "bits": {name: bool(flags & mask) for name, mask in CONTACT_FLAG_BITS.items()},
            "text": _flag_text(flags), "_json": json}

def _min_deltas(value):
    if isinstance(value, (dict, list)):
        return value
    text = str(value).strip()
    if text.startswith(("[", "{")):
        try:
            return json.loads(text)
        except (TypeError, ValueError):
            raise CmdError("min_deltas must be valid JSON or channel:type:value entries", ERR_USAGE) from None
    result = []
    try:
        for item in text.split(","):
            channel, datatype, amount = item.split(":", 2)
            try:
                datatype = int(datatype)
            except ValueError:
                pass
            result.append({"channel": int(channel), "type": datatype, "value": float(amount)})
    except (TypeError, ValueError):
        raise CmdError("min_deltas must use channel:type:value entries", ERR_USAGE) from None
    return result

def _require_reply(contact, result):
    if result is None:
        name = contact.get("adv_name") if isinstance(contact, dict) else str(contact)[:12]
        raise CmdError(f"no answer from {name} (is the companion in its ACL? try login)", ERR_NO_REPLY)
    return result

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

@command(applyToContacts=True, name="req_mma", key_size=32, contact_types=AdvType.SENSOR)
async def req_mma(mc, contact, begin, end):
    """Request min/max/average telemetry from a sensor.

    begin: how long ago the period starts (s, m, h or d; minutes if no suffix)
    end: how long ago it ends (0: now)
    """
    start, finish = parse_duration(begin), parse_duration(end)
    if start <= finish:
        raise CmdError("begin must be greater than end", ERR_USAGE)
    if isinstance(contact, dict):
        return await MeshLink(mc, contact, None).mma(start, finish)
    return _require_reply(contact, await mc.commands.req_mma_sync(contact, start, finish))

@command(applyToContacts=True, name="contact_sub_telemetry", key_size=32,
         contact_types=(AdvType.REPEATER, AdvType.SENSOR))
async def contact_sub_telemetry(mc, contact, duration, min_deltas):
    """Subscribe to telemetry pushes from a repeater or sensor.

    duration: subscription duration (s, m, h or d; seconds if no suffix)
    min_deltas: JSON LPP readings or channel:type:value entries
    after subscribing, use `attach_event telemetry` to show pushed readings
    """
    return _require_reply(contact, await mc.commands.telemetry_subscribe(
        contact, parse_duration(duration, default_unit="s", max_seconds=0xffff), _min_deltas(min_deltas)
    ))

@command(applyToContacts=True, name="contact_unsub_telemetry", key_size=32,
         contact_types=(AdvType.REPEATER, AdvType.SENSOR))
async def contact_unsub_telemetry(mc, contact):
    """Unsubscribe from telemetry pushes."""
    return _require_reply(contact, await mc.commands.req_unsubscribe_sync(contact))

@command(applyToContacts=True, key_size=32)
async def reset_path(mc, contact):
    """Reset the path to a contact."""
    return await mc.commands.reset_path(contact)

@command(applyToContacts=True, name="contact_disc_path", key_size=32)
async def contact_disc_path(mc, contact):
    """Discover and return the current path to a contact."""
    return _require_reply(contact, await mc.commands.send_path_discovery_sync(contact))

@command(applyToContacts=True, name="contact_advert_path")
async def contact_advert_path(mc, contact):
    """Request the path stored in a contact's last advert."""
    return await mc.commands.get_advert_path(contact)

@command(applyToContacts=True, name="contact_reset_advert")
async def contact_reset_advert(mc, contact):
    """Reset a contact's last advert time."""
    updated = dict(contact)
    updated["last_advert"] = 0
    result = await mc.commands.update_contact(updated)
    if not (isinstance(result, Event) and result.is_error()):
        contact.update(updated)
    return result

@command(applyToContacts=True)
async def path(mc, contact, path=None):
    """Show or set the path to a contact.

    node: contact name (companion only)
    path: nothing shows the current path; hops in hex, like aabb,ccdd, with an optional :mode (bytes per hop, minus 1), or 0 for direct
    """
    if path is not None:
        hops, mode = await _parse_path(mc, path)
        updated = dict(contact)   # meshcore writes the new path in it, even if the device then refuses it
        res = await mc.commands.change_contact_path(updated, "".join(hops) + (f":{mode}" if hops else ""))
        if not (isinstance(res, Event) and res.is_error()):
            contact.update(updated)
        return res
    out_path = contact["out_path"]
    path_len = contact["out_path_len"]
    return {"adv_name" : contact["adv_name"],
            "out_path_hash_mode" : contact["out_path_hash_mode"],
            "out_path_len" : path_len,
            "out_path" : out_path}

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

@command(applyToContacts=True, name="contact_export", key_size=32)
async def contact_export(mc, contact):
    """Export a contact as a MeshCore URI."""
    return await mc.commands.export_contact(contact)

@command(applyToContacts=True, name="contact_share", key_size=32)
async def contact_share(mc, contact):
    """Share a contact over the mesh."""
    return await mc.commands.share_contact(contact)

@command(applyToContacts=True, shorts={"j": "json"},
         complete={"field": _complete_flag, "value": _complete_bool})
async def contact_flags(mc, contact, field=None, value=None, json=False):
    """Show or set the flags of a contact.

    field: nothing shows all flags; a decimal or 0x-prefixed hexadecimal value sets all flags, or a flag name selects one field
    value: for a named field, its new boolean value
    json: -j; show flags and their bit decomposition as JSON
    """
    if field is None:
        return _flag_result(contact["flags"], json)
    if field in CONTACT_FLAG_BITS:
        if value is None:
            return _flag_result(contact["flags"], json)
        try:
            enabled = _flag_value(value)
        except ValueError:
            raise CmdError(f"invalid value for flag {field}: {value}", ERR_USAGE) from None
        flags = contact["flags"] | CONTACT_FLAG_BITS[field] if enabled else contact["flags"] & ~CONTACT_FLAG_BITS[field]
    else:
        if value is not None:
            raise CmdError(f"unknown contact flag: {field}", ERR_USAGE)
        try:
            raw = str(field)
            flags = int(raw, 16 if raw.lower().startswith("0x") else 10)
            if not 0 <= flags <= 0xff:
                raise ValueError
        except (TypeError, ValueError):
            raise CmdError(f"invalid flags value: {field}", ERR_USAGE) from None
    updated = dict(contact)
    updated["flags"] = flags
    res = await mc.commands.change_contact_flags(updated, flags)
    if isinstance(res, Event) and res.is_error():
        return res
    contact.update(updated)
    return _flag_result(flags, json)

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

@command(applyToContacts=True)
async def logout(mc, contact):
    """Log out from a repeater, room or sensor."""
    return await mc.commands.send_logout(contact)