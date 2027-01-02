import asyncio
import contextlib
import re
import string
import time

from bleak import BleakScanner
from bleak.exc import BleakError
from meshcore.packets import AdvType
from meshcore import MeshCore
from zeroconf import ServiceStateChange
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf
from meshcore.events import Event, EventType

import serial

from .backend_serial import open_error
from .helpers.jobs import waiting
from .helpers.errors import CmdError
from .helpers.errors import *
from .helpers.json_tools import event_to_dict

DEFAULT_TCP_PORT = 5000   # the port of a companion's TCP interface
DEFAULT_BAUD = 115200

_ble_lock = asyncio.Lock()
_BLE_ADDRESS = re.compile(r"[0-9a-f]{2}([:-][0-9a-f]{2}){5}|[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)

MDNS_SERVICE = "_meshcore._tcp.local."   # what a companion with a TCP interface advertises
MDNS_TIMEOUT = 2.0                       # seconds spent listening for the answers

async def connect_ble(device=None, pin=None):
    """A companion over BLE; `pin` pairs with it (through the OS) if given."""
    if device is not None and not _BLE_ADDRESS.fullmatch(device):
        device = await ble_address(device)   # meshcore would take the first device whose name contains it
    try:
        async with _ble_lock:
            mc = await MeshCore.create_ble(device, pin=pin)  # scans if address is None
        if mc is None:
            raise CmdError("BLE connection failed", ERR_CONNECT)
    except Exception as e:
        raise CmdError(f"Error occured why trying to connect to {device}: {e}", ERR_CONNECT) from e
    return mc

async def connect_tcp(host, port=DEFAULT_TCP_PORT, timeout=10.0):
    """A companion on its TCP interface."""
    try:
        mc = await asyncio.wait_for(MeshCore.create_tcp(host, port), timeout)
    except asyncio.TimeoutError:   # first: it is an OSError too
        raise CmdError(f"connection to {host}:{port} timed out", ERR_CONNECT) from None
    except OSError as e:
        raise CmdError(f"cannot connect to {host}:{port}: {e}", ERR_CONNECT) from e
    if mc is None:
        raise CmdError(f"{host}:{port} does not answer as a companion", ERR_CONNECT)
    return mc

async def connect_serial(port, baud=DEFAULT_BAUD):
    """A companion on a serial line. None if the port opens but nothing answers the companion protocol:
    that is what a repeater, a room or a sensor does (the DTR variants are tried first, so it takes a few seconds)."""
    try:
        return await MeshCore.create_serial(port, baud)
    except (OSError, asyncio.TimeoutError, serial.SerialException) as e:   # the port itself is the problem
        raise open_error(port, e) from e

async def ble_address(name):
    """The address of the only device called `name`, else of the only one whose name contains it."""
    found = [(n, a) for n, a in await scan() if name in n]
    found = [(n, a) for n, a in found if n == name] or found
    if not found:
        raise CmdError(f"no BLE companion called {name!r} found", ERR_CONNECT)
    if len(found) > 1:
        which = ", ".join(f"{n!r} at {a}" for n, a in found)
        raise CmdError(f"several devices match {name!r}: {which}; connect to an address", ERR_CONNECT)
    return found[0][1]

async def scan(timeout=5.0):
    """MeshCore devices in range, as [(advertised name, address)]."""
    try:
        async with _ble_lock:
            found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    except (BleakError, OSError) as e:   # OSError: no bluetooth stack on the machine
        raise CmdError(f"BLE scan failed: {e}") from e
    return [(adv.local_name, d.address) for d, adv in found.values()
            if adv.local_name and adv.local_name.startswith("MeshCore")]

async def mdns_discover(timeout=MDNS_TIMEOUT):
    """The companions advertised over mDNS, as [{name, host, port, addresses, firmware}] sorted by name.
    `name` is the node's own name (its txt record: the instance name is a sanitized one), `host` the mDNS
    host name or None, `firmware` the version or None."""
    found, pending = {}, set()

    async def resolve(zc, service_type, instance):
        info = AsyncServiceInfo(service_type, instance)
        if not await info.async_request(zc, 2000) or not info.port or not (addresses := info.parsed_addresses()):
            return
        props = {k.decode(errors="replace"): v.decode(errors="replace") for k, v in (info.properties or {}).items() if v is not None}
        found[instance] = {"name": props.get("node-name") or instance.removesuffix("." + service_type),
                           "host": info.server, "port": info.port, "addresses": addresses,
                           "firmware": props.get("firmware-version")}

    def on_change(zeroconf, service_type, name, state_change):   # called by zeroconf, not as a coroutine
        if state_change is ServiceStateChange.Added:
            task = asyncio.ensure_future(resolve(zeroconf, service_type, name))
            pending.add(task)
            task.add_done_callback(pending.discard)

    zc = browser = None
    try:
        zc = AsyncZeroconf()
        browser = AsyncServiceBrowser(zc.zeroconf, MDNS_SERVICE, handlers=[on_change])
        await asyncio.sleep(timeout)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    except OSError as e:   # no network interface to browse
        raise CmdError(f"mDNS scan failed: {e}") from e
    finally:
        if browser is not None:
            await browser.async_cancel()
        if zc is not None:
            await zc.async_close()
    return sorted(found.values(), key=lambda s: s["name"].lower())

async def sync(mc):
    count = 0
    for _ in range(10000):  # a node that never says "no more" must not keep us here
        res = await mc.commands.get_msg()
        if res is None or res.type in (EventType.NO_MORE_MSGS, EventType.ERROR):
            break
        count += 1
    return count

MESSAGES = (EventType.CONTACT_MSG_RECV, EventType.CHANNEL_MSG_RECV)

async def name_message(mc, ev):
    """A received message with the names of its sender and channel; None for the reply to a CLI
    command, which the MeshLink waiting for it takes."""
    if ev.payload.get("txt_type") == 1:
        return None
    payload = dict(ev.payload)
    contact = mc.get_contact_by_key_prefix(payload.get("pubkey_prefix"))
    if contact:
        payload["name"] = contact["adv_name"]
    if ev.type in (EventType.CHANNEL_MSG_RECV, EventType.CHANNEL_DATA_RECV):
        try:
            for c in await get_channels(mc):   # read from the radio the first time only
                if c["channel_idx"] == payload.get("channel_idx") and c["channel_name"]:
                    payload["channel_name"] = c["channel_name"]
        except Exception:
            pass   # show the message with its number rather than lose it
    return Event(ev.type, payload, ev.attributes)

def name_advert(mc, ev):
    """An advert heard on the air may carry no name: that of the contact, if it is one."""
    key = ev.payload.get("adv_key")
    contact = key and not ev.payload.get("adv_name") and mc.get_contact_by_key_prefix(key)
    if not contact:
        return ev
    return Event(ev.type, {**ev.payload, "adv_name": contact["adv_name"]}, ev.attributes)

def receiver(mc, emit):
    """The function to subscribe to the events of `mc`: it adds what they lack and gives them to `emit`,
    one at a time, in the order they came."""
    order = asyncio.Lock()

    async def receive(ev):
        async with order:   # naming a message may have to ask the radio
            if ev.type in (*MESSAGES, EventType.CHANNEL_DATA_RECV):   # datagrams: named, not shown by default
                ev = await name_message(mc, ev)
            elif ev.type == EventType.RX_LOG_DATA:
                ev = name_advert(mc, ev)
            if ev is not None:
                emit(ev)

    return receive

def is_auto_fetching(mc):
    return getattr(mc, "_auto_fetch_running", False)   # meshcore has no public way to ask

# Fetching runs while anyone holds it: "user" (interactive mode, auto_fetch on) or a token of a watch or command
def _fetch_state(mc):
    """(holders, lock) of the automatic fetching of `mc`."""
    if not hasattr(mc, "fetch_state"):
        mc.fetch_state = (set(), asyncio.Lock())
    return mc.fetch_state

async def hold_fetch(mc, holder, drain=False):
    """Claims the automatic fetching; `drain`: when it starts, fetch what is already waiting."""
    holders, lock = _fetch_state(mc)
    async with lock:
        if not is_auto_fetching(mc):
            if drain:
                await sync(mc)
            await mc.start_auto_message_fetching()
        holders.add(holder)

async def release_fetch(mc, holder):
    """Gives a claim up; the fetching stops with the last one."""
    holders, lock = _fetch_state(mc)
    async with lock:
        holders.discard(holder)
        if not holders and is_auto_fetching(mc):
            await mc.stop_auto_message_fetching()

@contextlib.asynccontextmanager
async def paused_fetch(mc):
    """No automatic fetching inside, for who reads the messages itself."""
    holders, lock = _fetch_state(mc)
    async with lock:   # claims wait until we are done
        if is_auto_fetching(mc):
            await mc.stop_auto_message_fetching()
        try:
            yield
        finally:
            if holders:
                await mc.start_auto_message_fetching()

MIN_REPLY_WAIT = 5  # seconds; the node's suggested timeout is used when it is longer

async def send_cmd(mc, contact, text):
    """Send CLI text to a contact and return its reply."""
    answer = asyncio.create_task(mc.wait_for_event(
        EventType.CONTACT_MSG_RECV,
        attribute_filters={"pubkey_prefix": contact["public_key"][:12], "txt_type": 1},
        timeout=60))
    claim = object()
    try:
        await hold_fetch(mc, claim)
        sent = await mc.commands.send_cmd(contact, text)
        if sent is None or sent.type == EventType.ERROR:
            raise CmdError(f"could not send: {sent.payload if sent else 'no answer'}",
                           ERR_DEVICE if sent else ERR_NO_REPLY)
        wait = max(sent.payload.get("suggested_timeout", 0) / 800, MIN_REPLY_WAIT)
        with waiting("reply"):
            reply = await asyncio.wait_for(answer, wait)
    except asyncio.TimeoutError:
        reply = None
    finally:
        answer.cancel()
        await release_fetch(mc, claim)
    if reply is None:
        raise CmdError(f"no reply from {contact['adv_name']} (is the companion in its ACL? try login)", ERR_NO_REPLY)
    return reply.payload["text"]

def match_mdns(name, services):
    """The mDNS service (see mdns_discover) that `name` designates: the one with that node name,
    else the one whose node name or host name contains it; case does not matter. None if there is none,
    CmdError if there are several: anyone on the network can advertise any name."""
    name = name.lower()
    found = ([s for s in services if name == s["name"].lower()]
             or [s for s in services if name in s["name"].lower() or s["host"] and name in s["host"].lower()])
    if len(found) > 1:
        which = ", ".join(f"{s['name']!r} at {s['addresses'][0]}:{s['port']}" for s in found)
        raise CmdError(f"several companions match {name!r}: {which}; connect to an address", ERR_CONNECT)
    return found[0] if found else None

CONNECTABLE = (AdvType.REPEATER.value, AdvType.ROOM.value, AdvType.SENSOR.value)
CONTACT_TYPES = {1: "client", 2: "repeater", 3: "room", 4: "sensor"}

def is_hex(text):
    return all(c in string.hexdigits for c in text)

def contacts_of(mc, types=None, text=""):
    """The contacts of a companion (no I/O: the ones it has loaded), as (name, kind of node).

    Once `text`, what is typed, holds at least one byte of hex, each contact also has its key prefix
    as an alias: (name, kind, aliases). A contact without a name is then listed by its key prefix."""
    by_key = len(text) >= 2 and is_hex(text)
    res = []
    for c in mc.contacts.values():
        if types is not None and c.get("type") not in types:
            continue
        name, kind = c.get("adv_name"), CONTACT_TYPES.get(c.get("type"), "")
        key = c["public_key"][:MIN_PREFIX]
        meta = f"{kind} ({key})" if kind else key
        if name:
            aliases = ((key, f"{name} ({kind})"),) if by_key else ()
            res.append((name, meta, aliases))
        elif by_key:
            res.append((key, meta))
    return res

def connectables_of(mc, text=""):
    """The contacts a companion can connect to: repeaters, rooms and sensors."""
    return contacts_of(mc, CONNECTABLE, text)

def channels_of(mc):
    """The named channels of a companion (no I/O), as (name, number)."""
    return [(c["channel_name"], f"channel {c['channel_idx']}")
            for c in getattr(mc, "channels", []) if c["channel_name"]]

MIN_PREFIX = 12   # hex digits of a key prefix: the 6 bytes the radio addresses a node by

class AmbiguousContact(Exception):
    """Several contacts answer to what was typed. Not a CmdError: `to` must not take it for an unknown name."""
    code = ERR_USAGE

async def load_contacts(mc):
    """The contacts, read from the radio the first time. meshcore's ensure_contacts does not tell a failure."""
    if not mc.contacts:
        res = await mc.commands.get_contacts()
        if res.type == EventType.ERROR:
            error = event_to_dict(res)
            raise CmdError(f"could not read the contacts: {error['error']}", error["error_code"])
    return mc.contacts

async def resolve_contact(mc, node, key_size=None):
    def find():   # names are whatever nodes advertise: never take the first of several
        typed = node.lower()
        prefix = len(typed) >= MIN_PREFIX and is_hex(typed)
        found = [c for c in mc.contacts.values() if typed and c.get("adv_name", "").lower() == typed
                 or prefix and c["public_key"].lower().startswith(typed)]
        if len(found) > 1:
            who = ", ".join(f"{c.get('adv_name', '')!r} ({c['public_key'][:MIN_PREFIX]})" for c in found)
            raise AmbiguousContact(f"{node!r} may be any of {who}: give more of the public key")
        return found[0] if found else None

    def is_key(node, size):
        return len(node) >= 2 * size and len(node) % 2 == 0 and is_hex(node)

    contact = find()
    if contact:
        return contact
    if key_size and is_key(node, key_size):
        return node
    await load_contacts(mc)
    contact = find()
    if contact is None:
        raise CmdError(f"unknown contact: {node}")
    return contact

# The flood scope of a companion is an override of the default scope configured on the device; "" is no override.
# It cannot be read back, and the companion keeps it until it restarts: what was set from here is remembered.
#   mc.base_scope: the one chosen by the person (`scope`), returned to when a channel is left
#   mc.current_scope: the one in force, None as long as nothing was set from here

def scope_of(mc, attr, default=None):
    value = getattr(mc, attr, None)
    return value if isinstance(value, str) else default

async def set_flood_scope(mc, scope, force_unscoped=False):
    scope = "*" if force_unscoped else "" if scope in (None, "0", "None", "clear") else scope
    res = await mc.commands.set_flood_scope(scope)
    if res is not None and res.type != EventType.ERROR:
        mc.current_scope = scope
    return res

def contact_scope_of(mc, contact):
    """The scope of `contact`, None if it has none: set on this companion (contact_scope), else preset.
    Kept apart from the contacts, which are refreshed and added to as the companion hears them."""
    own = getattr(mc, "contact_scopes", None)
    if isinstance(own, dict) and contact["public_key"] in own:
        return own[contact["public_key"]] or None
    presets = getattr(mc, "preset_scopes", None)
    return presets.get(contact.get("adv_name", "").lower()) if isinstance(presets, dict) else None

# Muting is ours, the companion knows nothing of it. As for scopes: set on a companion, else preset.
# A chat is told by its key: ch<number> of a channel, first MIN_PREFIX hex digits of the key of a contact.

def chat_key(message):
    """The key of the chat a received message (its payload) belongs to, None if it does not tell."""
    if "channel_idx" in message:
        return f"ch{message['channel_idx']}"
    return message.get("pubkey_prefix") or None

def is_muted(mc, key):
    own = getattr(mc, "mutes", None)
    if isinstance(own, dict) and key in own:
        return own[key]
    presets = getattr(mc, "preset_mutes", None)
    if not isinstance(presets, set) or not presets:
        return False
    if key.startswith("ch"):
        name = next((c["channel_name"] for c in getattr(mc, "channels", []) if f"ch{c['channel_idx']}" == key), "")
    else:
        name = (mc.get_contact_by_key_prefix(key) or {}).get("adv_name", "")
    return name.lower() in presets

def set_muted(mc, key, muted):
    if not isinstance(getattr(mc, "mutes", None), dict):
        mc.mutes = {}
    mc.mutes[key] = muted   # False is recorded too, whatever the preset says

async def get_channels(mc):
    if hasattr(mc, 'channels'):
        return mc.channels
    channels, failures = [], 0
    defaults = getattr(mc, "preset_scopes", None)
    defaults = defaults if isinstance(defaults, dict) else {}
    while True:
        res = await mc.commands.get_channel(len(channels))
        if res.type == EventType.ERROR or res.payload.get("channel_idx") != len(channels):
            # "not found" (or unsupported) ends the list; else it is a stray error or the reply to another question
            if res.type == EventType.ERROR and res.payload.get("error_code") in (1, 2):
                break
            silent = res.payload.get("reason") == "no_event_received"
            failures += 1
            if silent or failures > 5:   # a list given up on is not kept
                raise CmdError(f"could not read channel {len(channels)}", ERR_NO_REPLY if silent else ERR_DEVICE)
            await asyncio.sleep(0.2)
            continue
        failures = 0
        info = res.payload
        info["channel_secret"] = info["channel_secret"].hex()
        if info["channel_name"].lower() in defaults:
            info["scope"] = defaults[info["channel_name"].lower()]
        channels.append(info)
    mc.channels = channels
    return channels

async def set_channel(mc, nb, name, key=None):
    """Writes channel slot `nb` and puts what the companion then holds in the list; an empty name frees the slot.
    Without a key, meshcore makes one from the name: only right for a name starting with #."""
    channels = await get_channels(mc)
    res = await mc.commands.set_channel(nb, name, key)
    if res.type != EventType.ERROR:
        if isinstance(getattr(mc, "mutes", None), dict):
            mc.mutes.pop(f"ch{nb}", None)   # it was said of the channel that was there
        res = await mc.commands.get_channel(nb)
    stray = res.type != EventType.ERROR and res.payload.get("channel_idx", nb) != nb   # the reply to another question
    if res.type == EventType.ERROR or stray:
        del mc.channels   # what the slot holds is not known: the list is read again
        if stray:
            raise CmdError(f"channel {nb} was written but could not be read back", ERR_DEVICE)
    else:
        res.payload["channel_secret"] = res.payload["channel_secret"].hex()
        preset = (getattr(mc, "preset_scopes", None) or {}).get(res.payload["channel_name"].lower())
        if preset:   # as a channel read with the list gets it
            res.payload["scope"] = preset
        channels[nb] = res.payload
    return res

async def get_channel_by_name (mc, name):
    if not hasattr(mc, 'channels') :
        await get_channels(mc)

    for c in mc.channels:
        if c['channel_name'] == name:
            return c

    raise CmdError(f"Channel {name} not found")

async def flood_contact(mc, contact):
    """Resets the path to `contact` (or a key prefix), so that what is sent next floods."""
    if isinstance(contact, str) and len(contact) < 64:   # resetting takes the whole key
        await mc.ensure_contacts()
        contact = mc.get_contact_by_key_prefix(contact) or contact
        if isinstance(contact, str):
            return
    res = await mc.commands.reset_path(contact)
    if isinstance(contact, dict) and res.type != EventType.ERROR:
        contact["out_path"], contact["out_path_len"] = "", -1

async def send_msg_acked(mc, contact, text, retries=0, flood_after=2, max_flood=1, timeout=0.0):
    """Sends a message until it is acked, at most 1 + `retries` times.

    ``retries`` is the number of additional firmware attempts. Once flooding
    starts, at most ``max_flood`` attempts are made there. A contact already
    marked as flood counts its first send against that limit. The MSG_SENT
    type is authoritative when it differs from the cached contact path.
    """
    name = contact["adv_name"] if isinstance(contact, dict) else contact
    notify = getattr(mc, "notify", None)
    timestamp = int(time.time())   # the same for all attempts: their number tells them apart
    attempts = retries + 1
    flood = isinstance(contact, dict) and contact.get("out_path_len", -1) < 0
    flood_attempts = 0
    sent = {}          # expected ack code -> MSG_SENT of its attempt: a late ack of an earlier one counts
    sent_attempts = 0
    last_error = None
    received = set()   # ack codes heard, maybe before send_msg returned
    acked = asyncio.get_running_loop().create_future()

    def check():
        code = next((c for c in sent if c in received), None)
        if code is not None and not acked.done():
            acked.set_result(code)

    def on_ack(event):
        received.add(event.attributes.get("code"))
        check()

    subscription = mc.subscribe(EventType.ACK, on_ack)   # before sending, so a fast ack is not missed
    try:
        if flood and max_flood == 0:
            raise CmdError(f"no path to {name}, and maxFlood 0 forbids flooding", ERR_DEVICE)
        for attempt in range(attempts):
            if not flood and attempt == flood_after:   # `flood_after` attempts were made on the path
                if max_flood == 0:
                    break
                await flood_contact(mc, contact)
                flood = isinstance(contact, dict) and contact.get("out_path_len", -1) < 0
            if flood and flood_attempts >= max_flood:
                break
            if acked.done():   # the late ack of an earlier attempt
                break
            if attempt and notify:   # here, so that only a retry that is made is told, and how
                notify({"event": "msg_retry", "node": name, "reason": reason,
                        "attempt": attempt + 1, "attempts": attempts, "flood": flood})
            res = await mc.commands.send_msg(contact, text, timestamp, attempt=attempt)
            sent_attempts += 1
            if res.type == EventType.ERROR:
                last_error = res
                wait, reason = 1.0, "not sent"   # leave the companion a moment
            else:
                code = res.payload["expected_ack"].hex()
                sent[code] = res
                check()
                wait = timeout or res.payload["suggested_timeout"] / 1000 * 1.2
                reason = "no ack"
                flood = res.payload.get("type") == 1
            if flood:
                flood_attempts += 1
            await asyncio.wait([acked], timeout=wait)
            if acked.done():
                break
        if acked.done():
            return sent[acked.result()]
    finally:
        subscription.unsubscribe()
    if last_error is not None and not sent:
        return last_error   # the companion's own error
    raise CmdError(f"no ack from {name} after {sent_attempts} attempt{'s' if sent_attempts != 1 else ''}", ERR_NO_REPLY)