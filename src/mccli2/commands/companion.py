"""Commands of a companion (MeshCore)."""
import asyncio
import math
import random

from meshcore.events import EventType
from meshcore import MeshCore
from meshcore.events import Event
from meshcore.packets import AdvType

from ..helpers.errors import CmdError, ERR_USAGE, ERR_NO_REPLY, ERR_DEVICE, cli_reply
from ..backend_mesh import MeshLink
from ..helpers.json_tools import event_to_dict
from ..backend_companion import connectables_of, load_contacts, resolve_contact
from ..backend_companion import set_flood_scope, scope_of, contacts_of
from .base import command
from .contact import login
from .contacts import _manual_add_enabled
from .channels import add_channel, chan, chan_data, channel_copy, channel_mute, channel_scope, channel_unmute, channels, remove_channel, set_channel_command
from .contacts import add_contact, add_pending, card, contact_copy, contact_mute, contact_scope, contact_unmute, contacts, flush_pending, import_contact, pending_contacts, reload_contacts, remove_contact
from .messages import auto_fetch, recv, sync_msgs, wait_ack, wait_msg

def _discover_types(value):
    try:
        types = int(value)
    except (TypeError, ValueError):
        value = str(value).lower()
        if value == "all":
            return 0xFF
        types = 0
        for name, mask in (("rep", 4), ("rpt", 4), ("cli", 2), ("comp", 2), ("room", 8), ("sens", 16)):
            if name in value:
                types |= mask
        if not types:
            raise CmdError("type is a number, all, rep, cli, room or sens", ERR_USAGE)
    if not 0 <= types <= 0xFF:
        raise CmdError("type is from 0 to 255", ERR_USAGE)
    return types

@command(on=MeshCore)
async def infos(mc):
    """Show companion infos."""
    res = await mc.commands.send_appstart()
    if res.is_error():
        return res
    return mc.self_info

@command(on=MeshCore)
async def reboot(mc):
    """Reboot the companion."""
    return await mc.commands.reboot()

@command(on=MeshCore, session=True, shorts={"a": "add", "f": "full", "t": "type", "j": "json"})
async def node_discover(mc, session, timeout=5.0, add=False, full=False, type="all", json=False):
    """Discover nodes in range.

    timeout: seconds to wait for answers
    add: -a; add unknown discovered nodes as contacts
    full: -f; show full public keys instead of prefixes
    type: -t; node types to discover: all, rep, cli, room, sens, or a numeric bitmask
    json: -j; show the discovered nodes as JSON
    """
    if not (isinstance(timeout, (int, float)) and 0 <= timeout < math.inf):   # before anything is sent
        raise CmdError("timeout is a number of seconds, 0 or more", ERR_USAGE)
    if add and not _manual_add_enabled(mc):
        raise CmdError("node_discover -a requires manual_add_contacts to be enabled", ERR_USAGE)
    types = _discover_types(type)
    full = full or add
    tag = random.randint(1, 0xFFFFFFFF)
    source = session.name_of(mc)
    nodes = []

    def on_response(ev):
        node = event_to_dict(ev)
        if contact := mc.get_contact_by_key_prefix(node.get("pubkey", "")):
            node["name"] = contact["adv_name"]
        nodes.append(node)
        session.emit({**node, "_full": full}, source)

    # subscribe BEFORE sending; responses carry the tag as hex of its 4 LE bytes
    sub = mc.subscribe(EventType.DISCOVER_RESPONSE,            # results, emitted as they arrive
                       on_response,
                       {"tag": tag.to_bytes(4, "little").hex()})
    try:
        res = await mc.commands.send_node_discover_req(types, tag=tag, prefix_only=not full)
        if not res.is_error():
            await asyncio.sleep(timeout)
        if res.is_error() or not add:
            return {"nodes": nodes, "_json": json} if not res.is_error() else res

        await load_contacts(mc)
        known = {key.lower() for key in mc.contacts}
        added = []
        seen = set()
        for node in nodes:
            key = node.get("pubkey", "").lower()
            if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
                raise CmdError(f"cannot add discovered node with invalid public key {key!r}" + (f"; warning: {len(added)} node(s) were already added" if added else ""))
            if key in seen or key in known:
                continue
            seen.add(key)
            contact = {
                "public_key": key,
                "type": node.get("node_type", 0),
                "flags": 0,
                "out_path_len": -1,
                "out_path": "",
                "out_path_hash_mode": 0,
                "adv_name": key[:8],
                "adv_lat": 0,
                "adv_lon": 0,
                "last_advert": 0,
            }
            add_result = await mc.commands.add_contact(contact)
            if isinstance(add_result, Event) and add_result.is_error():
                warning = f"; warning: {len(added)} node(s) were already added" if added else ""
                raise CmdError(f"could not add discovered node {key[:12]}: {add_result}{warning}", ERR_DEVICE)
            mc.contacts[key] = contact
            known.add(key)
            added.append({"pubkey": key, "name": contact["adv_name"], "type": contact["type"]})
        return {"nodes": nodes, "added": added, "_json": json}
    finally:
        sub.unsubscribe()

@command(on=MeshCore)
async def trace(mc, path):
    """Trace a path, to get the SNR at each hop.

    path: hashes of the repeaters, as 6a,61 or 6a61; append :1 (2 bytes) or :2 (4 bytes) to a path without commas
    """
    hashes, flags = path, None   # None: meshcore tells the hash size from the first of comma separated hashes
    if "," not in path:
        hashes, sep, size = path.partition(":")
        try:
            hashes = bytes.fromhex(hashes)
            flags = int(size) if sep else None
        except ValueError:
            raise CmdError(f"bad path: {path}", ERR_USAGE) from None
        if flags not in (None, 0, 1, 2, 3):
            raise CmdError(f"bad hash size in path: {path}", ERR_USAGE)

    tag = random.randint(1, 0xFFFFFFFF)
    answer = asyncio.create_task(   # listening before sending, so a fast answer is not missed
        mc.wait_for_event(EventType.TRACE_DATA, attribute_filters={"tag": tag}, timeout=600))   # the wait is bounded below, at most by these 10 minutes
    try:
        res = await mc.commands.send_trace(tag=tag, flags=flags, path=hashes)
        if res.is_error():
            return res
        wait = res.payload["suggested_timeout"] / 1000 * 1.2
        try:
            trace = await asyncio.wait_for(answer, wait)
        except asyncio.TimeoutError:
            trace = None
        if trace is None:   # no answer in the suggested time, or in the 10 minutes listened
            raise CmdError(f"timeout waiting trace for path {path}", ERR_NO_REPLY)
        return trace
    finally:
        answer.cancel()

# the nodes that answer a trace: a client (or a sensor) does not
TRACE_ENDS = (AdvType.REPEATER.value, AdvType.ROOM.value)

@command(applyToContacts=True, shorts={"d": "toDest"})
async def contact_trace(mc, contact, toDest=False):
    """Trace the path to a contact and back, to get the SNR at each hop.

    The trace goes to a repeater or a room; for other contacts, it stops at the last repeater on the path.

    toDest: -d; go to the contact whatever its type (a sensor that repeats, for instance)
    """
    contact = mc.get_contact_by_key_prefix(contact["public_key"]) or contact   # its path may have changed
    name, length = contact["adv_name"], contact["out_path_len"]
    if length < 0:
        raise CmdError(f"no path to {name}")
    size = contact["out_path_hash_mode"] + 1   # bytes of a hash in out_path
    used = 2 if size == 3 else size            # a trace has no 3 byte hashes: 2 are used
    hops = [contact["out_path"][2 * size * i:2 * (size * i + used)] for i in range(length)]
    if toDest or contact["type"] in TRACE_ENDS:
        route = hops + [contact["public_key"][:2 * used]] + hops[::-1]
    elif hops:
        route = hops + hops[-2::-1]   # the last repeater once
    else:
        raise CmdError(f"nothing to trace: {name} is direct and does not answer traces")
    return await trace(mc, f"{''.join(route)}:{0 if used == 1 else 1}")

@command(on=MeshCore, fallback=True)
async def cli(mc, text):
    """Run a line in the companion's CLI (used for unknown commands)."""
    res = await mc.commands.run_cli_command(text)
    if res.type == EventType.CLI_REPLY:
        cli_reply(res.payload["text"])
    elif res.type == EventType.ERROR and res.payload.get("error_code") == 1:   # ERR_CODE_UNSUPPORTED_CMD
        raise CmdError("the companion firmware does not take CLI commands: it may be too old", ERR_DEVICE)
    return res

@command(on=MeshCore, session=True, name="connect", shorts={"p":"password", "t":"timeout", "a":"nowait"},
         complete={"node": lambda ctx: connectables_of(ctx.target, ctx.text)})
async def mesh_connect(mc, session, node, name=None, password=None, timeout=0.0, nowait=False):
    """Connect to a repeater, room or sensor via the companion.

    node: contact name
    name: connection name (default: node)
    password: -p; a login is made if there is no path or a password
    timeout: -t; seconds to wait for the answer to the login (0: what the companion suggests)
    nowait: -a; do not wait for the answer to the login, it is shown when it comes
    """
    gateway = session.name_of(mc)
    contact = await resolve_contact(mc, node)
    name = name or contact["adv_name"]
    if name in session.connections:
        raise CmdError(f"{name} is already connected")
    link = MeshLink(mc, contact, gateway)
    session.add_connection(link, name, lock=session.connections[gateway][1])
    session.on_connected(name)
    login_res, failed = {"no_login": "already has path"}, {}
    if not link.has_path() or not password is None:
        asked = password is not None
        if password is None:
            password = ""
        try:
            login_res = await login(mc, contact, password, timeout, nowait)
        except CmdError as e:
            login_res = {"no_login": f"error: {e}"}
            if asked:   # what was asked for did not happen
                failed = {"error": str(e), "error_code": e.code}
    return {"connected": name, "gateway": link.gateway, "login": login_res} | failed

@command(on=MeshCore, shorts={"f":"flood"})
async def advert(mc, flood=False):
    """
    Send an advert
    
    flood: flood advert
    """
    return await mc.commands.send_advert(flood)

@command(on=MeshCore)
async def send_raw(mc, packet):
    """Send a raw packet.

    packet: hexadecimal packet bytes
    """
    try:
        data = bytes.fromhex(packet)
    except (TypeError, ValueError):
        raise CmdError("packet must be hexadecimal", ERR_USAGE) from None
    if not data:
        raise CmdError("packet must not be empty", ERR_USAGE)
    return await mc.commands.send_raw_packet(data)

async def scope_report(mc):
    """The scope set from here (None: none, the device default applies) and the default of the device."""
    res = await mc.commands.get_default_flood_scope()
    default = res.payload.get("scope_name") if isinstance(res, Event) and res.type != EventType.ERROR else None
    return {"scope": scope_of(mc, "current_scope") or None, "default": default or None}

@command(on=MeshCore, shorts={"u":"force_unscoped"})
async def scope(mc, scope=None, force_unscoped=False):
    """
    Show or set the scope

    scope: nothing shows it; a scope name sets it, 0 goes back to the device default, * sends unscoped
    force_unscoped: same as *
    """
    if scope is not None or force_unscoped:
        res = await set_flood_scope(mc, scope, force_unscoped)
        if res is None or res.type == EventType.ERROR:
            return res
        mc.base_scope = mc.current_scope
    return await scope_report(mc)

@command(session=True)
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

@command(session=True)
async def preset_mute(sess, name=None):
    """
    Mute a channel or contact on the companions connected from now on

    name: channel or contact name; nothing lists the presets
    """
    if name is None:
        return {"preset_mutes": sorted(sess.preset_mutes)}
    sess.preset_mutes.add(name.lower())
    return {"name": name, "mute": "on"}

@command(session=True)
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