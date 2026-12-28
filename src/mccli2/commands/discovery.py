"""The scan command: what can be connected."""
import asyncio

from .. import backend_companion, backend_serial
from ..helpers.errors import CmdError, ERR_USAGE
from ..helpers import targets
from ..helpers.targets import Target
from .base import command

async def serial_found(session):
    ports = await asyncio.to_thread(backend_serial.scan)
    return [Target("serial", p["address"], name=n, description=p["description"]) for n, p in ports.items()]

@command(session=True)
async def scan(session, timeout=5.0, kind="all"):
    """Scan for what can be connected: BLE companions, TCP companions (mDNS), serial ports.

    timeout: seconds (BLE and mDNS)
    kind: all, ble, tcp, serial
    """
    if kind != "all" and kind not in targets.KINDS:
        raise CmdError(f"kind is one of all, {', '.join(targets.KINDS)}", ERR_USAGE)

    async def ble_found(session):
        return [Target("ble", a, name=n) for n, a in (await backend_companion.scan(timeout)).items()]

    async def tcp_found(session):   # the companions advertised over mDNS, by their first address
        return [Target("tcp", s["addresses"][0], name=s["name"], port=s["port"],
                       description=" ".join(filter(None, [s["host"], s["firmware"] and f"v{s['firmware']}"])))
                for s in await backend_companion.mdns_discover(timeout)]

    scanners = {"serial": serial_found, "tcp": tcp_found, "ble": ble_found}
    wanted = [k for k in scanners if kind in ("all", k)]
    # at once: the BLE scan and the mDNS browsing both spend the timeout listening
    results = await asyncio.gather(*(scanners[k](session) for k in wanted), return_exceptions=True)
    found, errors = {}, {}
    for k, r in zip(wanted, results):
        if isinstance(r, CmdError) and kind == "all":   # a machine without bluetooth still has serial ports
            errors[k] = str(r)
        elif isinstance(r, BaseException):
            raise r
        else:
            found[k] = r
    session.scanned_kinds |= set(found)
    session.scanned = [t for t in session.scanned if t.kind not in found] + [t for ts in found.values() for t in ts]   # what was not scanned stays
    def keys(ts):   # by name, but none is to hide a namesake
        names = [t.name for t in ts]
        return {t.name if t.name and names.count(t.name) == 1 else t.address: describe(t) for t in ts}

    res = {"res": {k: keys(ts) for k, ts in found.items()}}
    return res

def describe(t):
    """A found target as shown in the result of scan."""
    if t.kind == "serial":
        return {"address": t.address, "description": t.description}
    if t.kind == "tcp":
        return {"address": f"{t.address}:{t.port}", "description": t.description}
    return t.address