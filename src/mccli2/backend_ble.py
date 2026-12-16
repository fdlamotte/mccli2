"""BLE backend (meshcore_py)."""
import asyncio

from bleak import BleakScanner
from bleak.exc import BleakError
from meshcore import MeshCore

from .kernel import CmdError

_ble_lock = asyncio.Lock()

async def connect(device=None):
    try:
        async with _ble_lock:
            mc = await MeshCore.create_ble(device)  # scans if address is None
        if mc is None:
            raise CmdError("BLE connection failed")
    except Exception as e:
        raise CmdError(f"Error occured why trying to connect to {device}: {e}")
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