"""Commands of a companion (MeshCore)."""
import asyncio
import math
import random
import secrets

from meshcore.events import EventType
from meshcore import MeshCore
from meshcore.events import Event
from meshcore.packets import AdvType

from ..helpers.errors import CmdError, ERR_USAGE, ERR_NO_REPLY, ERR_DEVICE, cli_reply
from ..backend_mesh import MeshLink
from ..helpers.json_tools import event_to_dict
from ..backend_companion import connectables_of, load_contacts, resolve_contact
from ..backend_companion import is_auto_fetching, set_auto_fetch, sync
from ..backend_companion import set_flood_scope, scope_of, contacts_of, contact_scope_of, is_muted, set_muted, MIN_PREFIX, get_channels, get_channel_by_name, channels_of, set_channel as write_channel
from .base import command
from .contact import _parse_path, login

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
        "public_key": key.lower(),
        "type": node_type,
        "flags": 0,
        "out_path_len": -1,
        "out_path": "",
        "out_path_hash_mode": 0,
        "adv_name": str(name),
        "adv_lat": 0,
        "adv_lon": 0,
        "last_advert": 0,
    }
    result = await mc.commands.add_contact(contact)
    if isinstance(result, Event) and result.is_error():
        return result
    if mc.contacts or not mc.contacts_dirty:
        mc.contacts[contact["public_key"]] = contact
    return result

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

@command(on=MeshCore, complete={"state": lambda ctx: ["on", "off"]})
async def auto_fetch(mc, state=None):
    """Fetch messages as they arrive, or leave them in the companion.

    state: on (those already waiting are fetched first) or off; nothing to show the current one
    """
    if state not in (None, "on", "off"):
        raise CmdError("state is on or off", ERR_USAGE)
    if state == "on" and not is_auto_fetching(mc):
        await sync(mc)
    if state is not None:
        await set_auto_fetch(mc, state == "on")
    return {"auto_fetch": "on" if is_auto_fetching(mc) else "off"}

@command(on=MeshCore)
async def recv(mc):
    """Fetch and return the next pending message."""
    return await mc.commands.get_msg()

@command(on=MeshCore)
async def sync_msgs(mc):
    """Fetch all pending messages."""
    was_fetching = await set_auto_fetch(mc, False) if is_auto_fetching(mc) else False
    try:
        return {"synced": await sync(mc)}
    finally:
        if was_fetching:
            await set_auto_fetch(mc, True)

async def _wait_for_message(mc, timeout):
    tasks = [asyncio.create_task(mc.wait_for_event(event_type, timeout=timeout or None))
             for event_type in (EventType.CONTACT_MSG_RECV, EventType.CHANNEL_MSG_RECV)]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        return next((task.result() for task in done if task.result() is not None), None)
    finally:
        await asyncio.gather(*tasks, return_exceptions=True)

@command(on=MeshCore)
async def wait_msg(mc, timeout=0.0):
    """Wait for and return the next received message.

    timeout: seconds to wait; 0 uses the meshcore default
    """
    if not isinstance(timeout, (int, float)) or timeout < 0:
        raise CmdError("timeout must be a non-negative number", ERR_USAGE)
    was_fetching = await set_auto_fetch(mc, True)
    try:
        result = await _wait_for_message(mc, timeout)
    finally:
        if not was_fetching:
            await set_auto_fetch(mc, False)
    if result is None:
        raise CmdError("no message received", ERR_NO_REPLY)
    return result

@command(on=MeshCore)
async def wait_ack(mc, timeout=0.0):
    """Wait for the next message acknowledgement.

    timeout: seconds to wait; 0 uses the meshcore default
    """
    if not isinstance(timeout, (int, float)) or timeout < 0:
        raise CmdError("timeout must be a non-negative number", ERR_USAGE)
    result = await mc.wait_for_event(EventType.ACK, timeout=timeout or None)
    if result is None:
        raise CmdError("no acknowledgement received", ERR_NO_REPLY)
    return result

@command(on=MeshCore)
async def contacts(mc):
    """List contacts."""
    return {"contacts": await load_contacts(mc)}

@command(on=MeshCore)
async def reload_contacts(mc):
    """Reload all contacts from the companion."""
    previous = dict(mc.contacts)
    mc.contacts.clear()
    result = await mc.commands.get_contacts(lastmod=0)
    if isinstance(result, Event) and result.is_error():
        mc.contacts.update(previous)
    return result

@command(applyToContacts=True, name="contact_export", key_size=32)
async def contact_export(mc, contact):
    """Export a contact as a MeshCore URI."""
    return await mc.commands.export_contact(contact)

@command(applyToContacts=True, name="contact_share", key_size=32)
async def contact_share(mc, contact):
    """Share a contact over the mesh."""
    return await mc.commands.share_contact(contact)

@command(on=MeshCore)
async def card(mc):
    """Export this companion as a MeshCore URI."""
    return await mc.commands.export_contact()

@command(on=MeshCore)
async def import_contact(mc, uri):
    """Import a MeshCore contact or companion URI."""
    prefix = "meshcore://"
    if not isinstance(uri, str) or not uri.lower().startswith(prefix):
        raise CmdError("URI must start with meshcore://", ERR_USAGE)
    try:
        data = bytes.fromhex(uri[len(prefix):])
    except ValueError:
        raise CmdError("URI payload must be hexadecimal", ERR_USAGE) from None
    if not data:
        raise CmdError("URI payload must not be empty", ERR_USAGE)
    return await mc.commands.import_contact(data)

@command(on=MeshCore,
         complete={"node": lambda ctx: contacts_of(ctx.target, text=ctx.text)})
async def remove_contact(mc, node):
    """Remove a contact from the companion."""
    contact = await resolve_contact(mc, node, key_size=32)
    result = await mc.commands.remove_contact(contact)
    if isinstance(result, Event) and result.is_error():
        return result
    key = contact if isinstance(contact, str) else contact["public_key"]
    mc.contacts.pop(key, None)
    return result

@command(on=MeshCore)
async def add_contact(mc, key, type, name):
    """Add a contact manually."""
    if not _manual_add_enabled(mc):
        raise CmdError("add_contact requires manual_add_contacts to be enabled", ERR_USAGE)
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
    async with lock:
        return await _write_contact(target, contact["public_key"],
                                     contact.get("type", 0), contact.get("adv_name", ""))

@command(on=MeshCore, available=_manual_add_enabled,
         complete={"contact": _pending_contacts})
async def add_pending(mc, contact):
    """Add a pending contact."""
    key, pending = _pending_contact(mc, contact)
    if pending is None:
        raise CmdError(f"pending contact not found: {contact}", ERR_USAGE)
    result = await mc.commands.add_contact(dict(pending))
    if isinstance(result, Event) and result.is_error():
        return result
    mc.pop_pending_contact(key)
    if mc.contacts or not mc.contacts_dirty:
        mc.contacts[pending["public_key"]] = pending
    return result

@command(on=MeshCore, available=_manual_add_enabled)
async def flush_pending(mc):
    """Discard all pending contacts."""
    count = len(mc.pending_contacts)
    mc.flush_pending_contacts()
    return {"flushed": count}

@command(on=MeshCore, available=_manual_add_enabled)
async def pending_contacts(mc):
    """List pending contacts."""
    return {"pending_contacts": mc.pending_contacts}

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

@command(on=MeshCore)
async def channels(mc):
    """ Get channels from companion """
    return await get_channels(mc)

@command(on=MeshCore)
async def add_channel(mc, name, channel_key=None):
    """
    Add a channel, in the first free slot

    name: channel name
    channel_key: 32 hex digits, random if not given (see the result); none for a # name, whose key comes from the name
    """
    if not isinstance(name, str) or not name:
        raise CmdError("add_channel needs a name", ERR_USAGE)

    secret = None   # meshcore makes it from the name
    if channel_key is not None:
        if name.startswith("#"):
            raise CmdError("the key of a # channel is made from its name", ERR_USAGE)
        try:
            secret = bytes.fromhex(channel_key)
        except (TypeError, ValueError):
            secret = b""
        if len(secret) != 16:
            raise CmdError("a channel key is 32 hex digits", ERR_USAGE)
    elif not name.startswith("#"):   # a key made from a plain name could be guessed
        secret = secrets.token_bytes(16)

    nb = next((c["channel_idx"] for c in await get_channels(mc) if not c["channel_name"]), None)
    if nb is None:
        raise CmdError("no free channel slot")
    return await write_channel(mc, nb, name, secret)

@command(on=MeshCore, name="set_channel",
         complete={"chan": lambda ctx: channels_of(ctx.target)})
async def set_channel_command(mc, chan, name, channel_key=None):
    """Set an existing channel's name and key.

    chan: channel number or name
    name: new name
    channel_key: 32 hex digits, kept as it is if not given; none for a # name, whose key comes from the name
    """
    if not isinstance(name, str) or not name:
        raise CmdError("set_channel needs a name (remove_channel frees a slot)", ERR_USAGE)
    if channel_key is not None and name.startswith("#"):
        raise CmdError("the key of a # channel is made from its name", ERR_USAGE)
    chan = str(chan)
    if chan.isdecimal():
        nb = int(chan)
        if nb >= len(await get_channels(mc)):
            raise CmdError(f"no channel {nb}", ERR_USAGE)
    else:
        nb = (await get_channel_by_name(mc, chan))["channel_idx"]
    secret = None
    if channel_key is not None:
        try:
            secret = bytes.fromhex(channel_key)
        except (TypeError, ValueError):
            secret = b""
        if len(secret) != 16:
            raise CmdError("a channel key is 32 hex digits", ERR_USAGE)
    elif not name.startswith("#"):   # a rename: a key made from the name could be guessed
        current = (await get_channels(mc))[nb]
        if not current["channel_name"]:
            raise CmdError(f"channel {nb} is empty: give a key, or use add_channel", ERR_USAGE)
        secret = bytes.fromhex(current["channel_secret"])
    return await write_channel(mc, nb, name, secret)

@command(on=MeshCore, complete={"chan": lambda ctx: channels_of(ctx.target)})
async def remove_channel(mc, chan):
    """
    Remove a channel

    chan: channel number or name
    """
    chan = str(chan)
    if not chan:
        raise CmdError("remove_channel needs a channel number or name", ERR_USAGE)
    if chan.isdecimal():
        nb = int(chan)
        if nb >= len(await get_channels(mc)):
            raise CmdError(f"no channel {nb}", ERR_USAGE)
    else:
        nb = (await get_channel_by_name(mc, chan))["channel_idx"]
    return await write_channel(mc, nb, "", bytes(16))

@command(on=MeshCore, complete={"chan": lambda ctx: channels_of(ctx.target)})
async def chan(mc, chan="0", text="", *, channel_key=None):
    """ 
    Send a message through a channel

    chan: channel number or name
    text: text to send
    """
    if not text:   # the firmware would transmit an empty one
        raise CmdError("chan needs a text to send", ERR_USAGE)

    chan = str(chan)   # a json caller may give the number as such
    if chan.isdecimal():
        nb = int(chan)
        if nb > 255:   # one byte in the frame
            raise CmdError("a channel number is 0 to 255", ERR_USAGE)
    else:
        c = await get_channel_by_name(mc, chan)
        nb = c['channel_idx']

    # a plain send goes by what is already listed: it does not read the channels, nor mind a list cut short
    channels = await get_channels(mc) if channel_key else getattr(mc, "channels", [])
    slot = next((c for c in channels if c["channel_idx"] == nb), None)
    if channel_key and (slot is None or slot.get("channel_secret") != channel_key):   # a chat keeps the key of its channel
        raise CmdError(f"channel {nb} is not the one of this chat any more: choose it again with to")
    if slot and not slot["channel_name"]:
        raise CmdError(f"channel {nb} is empty")

    # the firmware sends "name: text", cuts it at MAX_TEXT_LEN bytes and still answers OK
    room = 160 - len(((getattr(mc, "self_info", None) or {}).get("name") or "").encode()) - 2
    if len(text.encode()) > room:
        raise CmdError(f"message too long: {len(text.encode())} bytes, {room} fit on a channel", ERR_USAGE)

    return await mc.commands.send_chan_msg(nb, text)

@command(on=MeshCore, shorts={"p": "path"},
         complete={"chan": lambda ctx: channels_of(ctx.target)})
async def chan_data(mc, chan, datatype, payload, *, path=None):
    """Send binary data through a channel.

    chan: channel number or name
    datatype: application data type, from 1 to 65535
    payload: hexadecimal payload, at most 163 bytes
    path: -p; path hops with an optional hash mode, or 0 for direct
    """
    chan = str(chan)
    if chan.isdecimal():
        nb = int(chan)
        if nb > 255:
            raise CmdError("a channel number is 0 to 255", ERR_USAGE)
    else:
        nb = (await get_channel_by_name(mc, chan))["channel_idx"]
    try:
        data_type = int(datatype, 0) if isinstance(datatype, str) else int(datatype)
    except (TypeError, ValueError):
        raise CmdError("datatype must be an integer from 1 to 65535", ERR_USAGE) from None
    if not 1 <= data_type <= 0xffff:
        raise CmdError("datatype must be an integer from 1 to 65535", ERR_USAGE)
    try:
        data = bytes.fromhex(payload)
    except (TypeError, ValueError):
        raise CmdError("payload must be hexadecimal", ERR_USAGE) from None
    if len(data) > 163:
        raise CmdError("payload must be at most 163 bytes", ERR_USAGE)
    path_bytes, path_hash_mode = None, 0
    if path is not None:
        hops, path_hash_mode = await _parse_path(mc, path)
        path_bytes = bytes.fromhex("".join(hops))
        path_hash_mode = path_hash_mode or 0
    return await mc.commands.send_channel_data(
        nb, data_type, data, path=path_bytes, path_hash_mode=path_hash_mode
    )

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

@command(applyToChannels=True, session=True,
         complete={"destination": _other_companions})
async def channel_copy(mc, channel, session, destination):
    """Copy a channel to another connected companion."""
    if destination == session.name_of(mc):
        raise CmdError("destination must be another companion", ERR_USAGE)
    target, lock = session.get(destination)
    key = None if channel["channel_name"].startswith("#") else channel["channel_secret"]
    async with lock:
        return await add_channel(target, channel["channel_name"], key)

async def find_channel(mc, channel):
    """The named channel of number or name."""
    found = next((c for c in await get_channels(mc) if c["channel_name"] and
                  (str(c["channel_idx"]) == str(channel) or c["channel_name"].lower() == str(channel).lower())), None)
    if found is None:
        raise CmdError(f"Channel {channel} not found")
    return found

@command(applyToChannels=True)
async def channel_scope(mc, channel=None, scope=None):
    """
    Scope of a channel on this companion, applied when entering it with `to`

    channel: channel number or name; nothing lists the scopes
    scope: scope name, * for unscoped, 0 removes it; nothing shows it
    """
    channels = await get_channels(mc)
    if channel is None:
        return {"channel_scopes": {c["channel_name"]: c["scope"] for c in channels if "scope" in c}}
    if not isinstance(channel, dict):
        channel = await find_channel(mc, channel)
    if scope in ("0", ""):
        channel.pop("scope", None)
    elif scope is not None:
        channel["scope"] = scope
    return {"channel": channel["channel_name"], "scope": channel.get("scope")}

@command(on=MeshCore, complete={"node": lambda ctx: contacts_of(ctx.target, text=ctx.text)})
async def contact_scope(mc, node=None, scope=None):
    """
    Scope of a contact on this companion, applied when entering its chat with `to`

    node: contact name; nothing lists the scopes
    scope: scope name, * for unscoped, 0 removes it; nothing shows it
    """
    if node is None:
        await mc.ensure_contacts()
        return {"contact_scopes": {c["adv_name"]: s for c in mc.contacts.values() if (s := contact_scope_of(mc, c))}}
    contact = await resolve_contact(mc, node)
    if scope is not None:   # "" records that there is none, whatever the preset says
        if not isinstance(getattr(mc, "contact_scopes", None), dict):
            mc.contact_scopes = {}
        mc.contact_scopes[contact["public_key"]] = "" if scope == "0" else scope
    return {"contact": contact["adv_name"], "scope": contact_scope_of(mc, contact)}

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

async def muted_channels(mc):
    return [c for c in await get_channels(mc) if c["channel_name"] and is_muted(mc, f"ch{c['channel_idx']}")]

async def muted_contacts(mc):
    await mc.ensure_contacts()
    return [c for c in mc.contacts.values() if is_muted(mc, c["public_key"][:MIN_PREFIX])]

@command(applyToChannels=True)
async def channel_mute(mc, channel=None):
    """
    Mute a channel on this companion: its messages are kept, and shown when unmuted or entered with `to`

    channel: channel number or name; nothing lists the muted ones
    """
    if channel is None:
        return {"channel_mutes": [c["channel_name"] for c in await muted_channels(mc)]}
    if not isinstance(channel, dict):
        channel = await find_channel(mc, channel)
    set_muted(mc, f"ch{channel['channel_idx']}", True)
    return {"channel": channel["channel_name"], "mute": "on"}

@command(applyToChannels=True, session=True)
async def channel_unmute(mc, channel=None, sess=None):
    """
    Unmute a channel on this companion, and show the messages kept

    channel: channel number or name; nothing unmutes all the channels
    """
    if channel is not None and not isinstance(channel, dict):
        if hasattr(channel, "show_kept") and isinstance(sess, str):
            channel, sess = sess, channel
        channel = await find_channel(mc, channel)
    found = await muted_channels(mc) if channel is None else [channel]
    for c in found:
        set_muted(mc, f"ch{c['channel_idx']}", False)
    sess.show_kept()
    if channel is None:
        return {"channel_unmuted": [c["channel_name"] for c in found]}
    return {"channel": found[0]["channel_name"], "mute": "off"}

@command(on=MeshCore, complete={"node": lambda ctx: contacts_of(ctx.target, text=ctx.text)})
async def contact_mute(mc, node=None):
    """
    Mute a contact on this companion: its messages are kept, and shown when unmuted or on entering its chat with `to`

    node: contact name; nothing lists the muted ones
    """
    if node is None:
        return {"contact_mutes": [c["adv_name"] for c in await muted_contacts(mc)]}
    contact = await resolve_contact(mc, node)
    set_muted(mc, contact["public_key"][:MIN_PREFIX], True)
    return {"contact": contact["adv_name"], "mute": "on"}

@command(on=MeshCore, session=True, complete={"node": lambda ctx: contacts_of(ctx.target, text=ctx.text)})
async def contact_unmute(mc, sess, node=None):
    """
    Unmute a contact on this companion, and show the messages kept

    node: contact name; nothing unmutes all the contacts
    """
    found = await muted_contacts(mc) if node is None else [await resolve_contact(mc, node)]
    for c in found:
        set_muted(mc, c["public_key"][:MIN_PREFIX], False)
    sess.show_kept()
    if node is None:
        return {"contact_unmuted": [c["adv_name"] for c in found]}
    return {"contact": found[0]["adv_name"], "mute": "off"}
