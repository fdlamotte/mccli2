import asyncio

from bleak import BleakScanner
from bleak.exc import BleakError
from meshcore import MeshCore
from meshcore.events import Event, EventType

from .helpers.errors import CmdError
from .helpers.errors import *
from .helpers.json_tools import event_to_dict

_ble_lock = asyncio.Lock()

async def connect(device=None):
    try:
        async with _ble_lock:
            mc = await MeshCore.create_ble(device)  # scans if address is None
        if mc is None:
            raise CmdError("BLE connection failed", ERR_CONNECT)
    except Exception as e:
        raise CmdError(f"Error occured why trying to connect to {device}: {e}", ERR_CONNECT) from e
    return mc

async def scan(timeout=5.0):
    """MeshCore devices in range, as {advertised name: address}."""
    try:
        async with _ble_lock:
            found = await BleakScanner.discover(timeout=timeout, return_adv=True)
    except BleakError as e:
        raise CmdError(f"scan failed: {e}")
    return {adv.local_name: d.address for d, adv in found.values()
            if adv.local_name and adv.local_name.startswith("MeshCore")}

async def sync(mc):
    count = 0
    for _ in range(10000):  # a node that never says "no more" must not keep us here
        res = await mc.commands.get_msg()
        if res is None or res.type in (EventType.NO_MORE_MSGS, EventType.ERROR):
            break
        count += 1
    return count

async def listen(mc, emit, fetch_stored=False):

    async def on_msg(ev):
        if ev.payload.get("txt_type") == 1:  # reply to a CLI command: the MeshLink waiting for it takes it
            return
        payload = dict(ev.payload)
        contact = mc.get_contact_by_key_prefix(payload.get("pubkey_prefix"))
        if contact:
            payload["name"] = contact["adv_name"]
        emit(event_to_dict(Event(ev.type, payload, ev.attributes)))

    for t in (EventType.CONTACT_MSG_RECV, EventType.CHANNEL_MSG_RECV):
        mc.subscribe(t, on_msg)
    stored = await sync(mc) if fetch_stored else None  # before the automatic fetching, so they do not compete
    await mc.start_auto_message_fetching()
    return stored