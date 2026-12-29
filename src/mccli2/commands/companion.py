"""Commands of a companion (MeshCore)."""
import asyncio
import random
import time, datetime

from meshcore.events import EventType
from meshcore import MeshCore
from meshcore.packets import AdvType

from ..helpers.errors import CmdError, ERR_USAGE, ERR_NO_REPLY
from ..backend_mesh import MeshLink
from ..helpers.json_tools import event_to_dict
from ..backend_companion import connectables_of, resolve_contact
from ..backend_companion import is_auto_fetching, set_auto_fetch, sync
from ..backend_companion import set_flood_scope, contacts_of, contact_scope_of, get_channels, get_channel_by_name, channels_of
from .base import command
from .contact import login

@command(on=MeshCore)
async def infos(mc):
    """Show companion infos."""
    res = await mc.commands.send_device_query()
    if not res.is_error():
        res.payload = res.payload | mc.self_info
    return res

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
async def contacts(mc):
    """List contacts."""
    await mc.ensure_contacts()
    return {"contacts": mc.contacts}

@command(on=MeshCore, session=True)
async def node_discover(mc, session, timeout=5.0):
    """Discover nodes in range.

    timeout: seconds to wait for answers
    """
    tag = random.randint(1, 0xFFFFFFFF)
    source = session.name_of(mc)
    emit = session.emitter()   # the callback runs in another task: it must not look for the sink there
    # subscribe BEFORE sending; responses carry the tag as hex of its 4 LE bytes
    sub = mc.subscribe(EventType.DISCOVER_RESPONSE,            # results, emitted as they arrive
                       lambda ev: emit({**event_to_dict(ev), "source": source}),
                       {"tag": tag.to_bytes(4, "little").hex()})
    try:
        res = await mc.commands.send_node_discover_req(0xFF, tag=tag)
        if not res.is_error():
            await asyncio.sleep(timeout)
        return res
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
        mc.wait_for_event(EventType.TRACE_DATA, attribute_filters={"tag": tag}))
    try:
        res = await mc.commands.send_trace(tag=tag, flags=flags, path=hashes)
        if res.is_error():
            return res
        wait = res.payload["suggested_timeout"] / 1000 * 1.2
        try:
            return await asyncio.wait_for(answer, wait)
        except asyncio.TimeoutError:
            raise CmdError(f"timeout waiting trace for path {path}", ERR_NO_REPLY) from None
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
    login_res = {"no_login": "already has path"}
    if not link.has_path() or not password is None:
        if password is None:
            password = ""
        try:
            login_res = await login(mc, contact, password, timeout, nowait)
        except CmdError as e:
            login_res = {"no_login": f"error: {e}"}
    return {"connected": name, "gateway": link.gateway, "login": login_res}

@command(on=MeshCore, shorts={'s': 'sync'})
async def clock(mc, param=None, sync=False):
    """ gets time of the node or sync

    param(optional): time value or sync
    sync: same as passing sync
    """
    cur_time = 0

    if sync or param == "sync":
        cur_time = int(time.time())
    elif param:
        cur_time = int(param)

    if cur_time > 0:
        res = await mc.commands.set_time(cur_time)
    else:
        res = await mc.commands.get_time()
        if res and res.type != EventType.ERROR:
            res.payload["text"] = f'{datetime.datetime.fromtimestamp(res.payload["time"]).strftime("%Y-%m-%d %H:%M:%S")}'

    return res

@command(on=MeshCore)
async def channels(mc):
    """ Get channels from companion """
    return await get_channels(mc)

@command(on=MeshCore, complete={"chan": lambda ctx: channels_of(ctx.target)})
async def chan(mc, chan="0", text=""):
    """ 
    Send a message through a channel

    chan: channel number or name
    text: text to send
    """
    if chan.isnumeric():
        nb = int(chan)
    else:
        c = await get_channel_by_name(mc, chan)
        nb = c['channel_idx']

    return await mc.commands.send_chan_msg(nb, text)

@command(on=MeshCore, shorts={"f":"flood"})
async def advert(mc, flood=False):
    """
    Send an advert
    
    flood: flood advert
    """
    return await mc.commands.send_advert(flood)

@command(on=MeshCore, shorts={"u":"force_unscoped"})
async def scope(mc, scope=None, force_unscoped=False):
    """
    Sets scope
    
    scope: scope name, 0 or nothing resets and * forces unscope msgs
    force_unscoped: same as *
    """
    res = await set_flood_scope(mc, scope, force_unscoped)
    if res is not None and res.type != EventType.ERROR:
        mc.base_scope = mc.current_scope
    return res

@command(session=True, everywhere=True)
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

@command(on=MeshCore, complete={"channel": lambda ctx: channels_of(ctx.target)})
async def channel_scope(mc, channel=None, scope=None):
    """
    Scope of a channel on this companion, applied when entering it with `to`

    channel: channel number or name; nothing lists the scopes
    scope: scope name, * for unscoped, 0 removes it; nothing shows it
    """
    channels = await get_channels(mc)
    if channel is None:
        return {"channel_scopes": {c["channel_name"]: c["scope"] for c in channels if "scope" in c}}
    found = next((c for c in channels if c["channel_name"] and
                  (str(c["channel_idx"]) == channel or c["channel_name"].lower() == channel.lower())), None)
    if found is None:
        raise CmdError(f"Channel {channel} not found")
    if scope in ("0", ""):
        found.pop("scope", None)
    elif scope is not None:
        found["scope"] = scope
    return {"channel": found["channel_name"], "scope": found.get("scope")}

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