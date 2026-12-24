"""The scan command: what can be connected."""
import asyncio

from .. import backend_companion, backend_serial, targets
from ..helpers.errors import CmdError, ERR_USAGE
from ..targets import Target
from ..backend_companion import connectables_of
from .base import command, companions

async def serial_found(session):
    ports = await asyncio.to_thread(backend_serial.scan)
    return [Target("serial", p["address"], name=n, description=p["description"]) for n, p in ports.items()]

async def mesh_found(session):
    """The repeaters, rooms and sensors the connected companions know."""
    found = []
    for gateway in companions(session):
        mc, lock = session.connections[gateway]
        async with lock:
            await mc.ensure_contacts()
        found += [Target("mesh", name, name=name, via=gateway, description=kind)
                  for name, kind in connectables_of(mc)]
    return found

@command(session=True)
async def scan(session, timeout=5.0, kind="all"):
    """Scan for what can be connected: BLE companions, TCP companions (mDNS), serial ports, and the nodes known to the connected companions.

    timeout: seconds (BLE and mDNS)
    kind: all, ble, tcp, serial or mesh
    """
    if kind != "all" and kind not in targets.KINDS:
        raise CmdError(f"kind is one of all, {', '.join(targets.KINDS)}", ERR_USAGE)

    async def ble_found(session):
        return [Target("ble", a, name=n) for n, a in (await backend_companion.scan(timeout)).items()]

    async def tcp_found(session):   # the companions advertised over mDNS, by their first address
        return [Target("tcp", s["addresses"][0], name=s["name"], port=s["port"],
                       description=" ".join(filter(None, [s["host"], s["firmware"] and f"v{s['firmware']}"])))
                for s in await backend_companion.mdns_discover(timeout)]

    scanners = {"serial": serial_found, "mesh": mesh_found, "tcp": tcp_found, "ble": ble_found}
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
    res = {"res": {k: {t.name or t.address: describe(t) for t in ts} for k, ts in found.items()}}
    return {**res, "errors": errors} if errors else res

def describe(t):
    """A found target as shown in the result of scan."""
    if t.kind == "serial":
        return {"address": t.address, "description": t.description}
    if t.kind == "tcp":
        return {"address": f"{t.address}:{t.port}", "description": t.description}
    if t.kind == "mesh":
        return {"via": t.via, "type": t.description}
    return t.address