"""The connect command: completion, choice of the target, opening of each kind of connection."""
import asyncio
import dataclasses
import ipaddress

from meshcore import MeshCore

from ..helpers.errors import CmdError, ERR_CONNECT, ERR_DEVICE, ERR_NO_CONNECTION, ERR_USAGE
from .. import backend_companion, backend_serial, targets
from ..backend_serial import SerialLink
from ..targets import DEFAULT_BAUD, Target
from ..backend_companion import connectables_of
from .base import command, companions, default_gateway, gateways_for
from .companion import open_mesh
from .discovery import scan, serial_found

PORT_RELEASE = 0.5   # seconds a serial port is given to be released after a failed attempt

async def find_gateways(session, name):
    """The companion connections that know a connectable node called `name`, the default gateway first."""
    for gateway in companions(session):
        mc, lock = session.connections[gateway]
        async with lock:
            await mc.ensure_contacts()
    return gateways_for(session, name)

async def resolve_target(session, addr, via, kind=None):
    """The Target `addr` stands for (see targets.resolve), else a contact of the gateway, else a BLE device."""
    try:
        ports = await serial_found(session)
        target = targets.resolve(addr, session.scanned + ports, via, kind)
        if target is None and await find_gateways(session, addr):
            target = Target("mesh", addr)
    except ValueError as e:
        raise CmdError(str(e), ERR_USAGE) from e
    target = target or Target("ble", addr)
    if target.kind == "serial":   # `serial:ttyUSB0` too: the short name of a port
        target = dataclasses.replace(target, address=next((p.address for p in ports if p.name == target.address), target.address))
    if target.kind == "mesh" and target.via is None:
        # the default gateway if it knows the node (or if none does), else the only companion that does
        known = [] if via else await find_gateways(session, target.address)
        gateway = via or default_gateway(session)
        if known and gateway not in known:
            if len(known) > 1:
                raise CmdError(f"{target.address} is known by several companions ({', '.join(known)}): give via", ERR_USAGE)
            gateway = known[0]
        if gateway is None:
            raise CmdError(f"no companion to reach {addr} through: connect one, or give via", ERR_NO_CONNECTION)
        target = target.with_via(gateway)
    return target

QUICK_KINDS = ("serial", "mesh")

def target_label(t):
    """A found target as a line of the selector: kind, address, what it is."""
    where, what = {"tcp": (f"{t.address}:{t.port}", t.name), "mesh": (t.address, f"{t.description} via {t.via}"),
                   "serial": (t.address, t.description)}.get(t.kind, (t.address, t.name))
    return f"{t.kind:<7}{where:<22} {what or ''}".rstrip()

async def choose_target(session, kind, via):
    """What a scan finds (of that kind, reached through that companion), for the person to choose among."""
    if session.select is None:
        raise CmdError("addr is needed: this frontend cannot ask to choose", ERR_USAGE)
    # a scan of BLE or TCP takes seconds and is made once; the serial ports and the mesh nodes are listed again, at once
    todo = [k for k in targets.KINDS if kind in (None, k) and (k in QUICK_KINDS or k not in session.scanned_kinds)]
    results = await asyncio.gather(*(scan(session, kind=k) for k in todo), return_exceptions=True)
    errors = {k: str(r) for k, r in zip(todo, results) if isinstance(r, CmdError)}   # no bluetooth, say, is no reason not to list the rest
    if errors:
        session.emit({"errors": errors})
    for r in results:
        if isinstance(r, BaseException) and not isinstance(r, CmdError):
            raise r
    found = [t for t in session.scanned if kind in (None, t.kind) and via in (None, t.via)]
    if not found:
        raise CmdError("no device found", ERR_CONNECT)
    found.sort(key=lambda t: targets.KINDS.index(t.kind))
    target = await session.select("mccli2 device selector", "Choose the device to connect to:", [(t, target_label(t)) for t in found])
    if target is None:
        raise CmdError("no choice made", ERR_USAGE)
    return target

async def attach_companion(session, mc, name):
    """Makes `mc`, just connected, a connection of the session."""
    try:
        if session.preload_contacts:
            await mc.ensure_contacts()   # the node only sends them when asked, and completion lists them without any I/O
        mc.synced = await backend_companion.listen(mc, lambda e: session.emit({**e, "source": name}), fetch_stored=session.sync_on_connect)
    except BaseException:
        await mc.disconnect()
        raise
    session.add_connection(mc, name)
    session.current = name
    mc.auto_update_contacts = session.auto_update_contacts

def is_ip(host):
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True

async def open_tcp(target):
    """A companion over TCP. A host name that cannot be reached is looked for in mDNS (by node name or host name), as
    meshcore-cli does; what a scan found already comes from there, and an IP address is not a name."""
    try:
        return await backend_companion.connect_tcp(target.address, target.port)
    except CmdError as first:
        if target.name is not None or is_ip(target.address):
            raise
        try:
            service = targets.match_mdns(target.address, await backend_companion.mdns_discover())
        except CmdError:
            service = None
        if service is None:
            raise CmdError(f"{first}; and no {target.address} found with mDNS", ERR_CONNECT) from first
        return await backend_companion.connect_tcp(service["addresses"][0], service["port"])

async def open_serial(session, address, name, baud, repeater):
    """A node on a serial line: a companion, else (it does not answer the companion protocol) a repeater, room
    or sensor driven through its CLI; `repeater` goes straight to the CLI."""
    if any(address in (getattr(c, "port", None), getattr(c, "serial_port", None)) for c, _ in session.connections.values()):
        raise CmdError(f"{address} is already connected")
    if not repeater:
        mc = await backend_companion.connect_serial(address, baud)
        if mc is not None:
            mc.serial_port = address
            await attach_companion(session, mc, name)
            return {"connected": name, "kind": "serial", "role": "companion", "port": address}
        await asyncio.sleep(PORT_RELEASE)   # the failed attempt closes the port in the background
    link = await SerialLink.open(address, baud, lambda e: session.emit({**e, "source": name}))
    res = {"connected": name, "kind": "serial", "role": "repeater", "port": address}
    if not repeater:   # a line where nothing was heard is not a repeater: say so instead of connecting to silence
        try:
            res["version"] = await link.cmd("ver")
        except CmdError as e:
            if e.code != ERR_DEVICE:   # (a CLI that does not know `ver` is still a CLI)
                await link.disconnect()
                raise CmdError(f"nothing answers on {address}, neither as a companion nor as a repeater (--repeater to connect anyway)", ERR_CONNECT) from None
    session.add_connection(link, name)
    session.current = name
    return res

def complete_addr(ctx):
    """What connect completes."""
    sess, opts = ctx.sess, ctx.opts
    kinds = [k for k in targets.KINDS if opts.get("kind") in (None, "", k)]
    via = opts.get("via") or None
    mesh_only = via is not None or "password" in opts
    if mesh_only:
        kinds = [k for k in kinds if k == "mesh"]
    elif "repeater" in opts or "baud" in opts:
        kinds = [k for k in kinds if k == "serial"]
    gateway = (via or default_gateway(sess)) if mesh_only else None
    found = []
    for k in kinds:
        if k == "serial":   # a local listing, quick enough to be made at each completion
            found += [(n, p["description"], ((p["address"], n),)) for n, p in backend_serial.scan().items()]
        elif k == "mesh":   # the default gateway's nodes first
            default = default_gateway(sess)
            for gw in sorted(companions(sess), key=lambda n: n != default):
                if gateway in (None, gw):
                    found += [(name, f"mesh {kind} via {gw}") for name, kind in connectables_of(sess.connections[gw][0])]
        else:
            found += sess.scanned_devices(k)
    return found

def complete_via(ctx):
    """The companions to reach a node through. Once the node is typed, only the ones that know it (all of them if
    none does: what is typed may be no node of the mesh)."""
    known = gateways_for(ctx.sess, ctx.args[0].removeprefix("mesh:")) if ctx.args else []
    return [(n, "companion") for n in companions(ctx.sess) if not known or n in known]

def complete_kind(ctx):
    return [(k, "connection kind") for k in targets.KINDS]

@command(session=True, shorts={"p": "password"}, complete={"addr": complete_addr, "via": complete_via, "kind": complete_kind})
async def connect(session, addr=None, name=None, via=None, password=None, repeater=False, baud=DEFAULT_BAUD, kind=None, pin=None):
    """Connect to a companion (BLE, TCP or serial), a repeater, room or sensor (serial, or through a companion).

    addr: [ble:|tcp:|serial:|mesh:]address, tcp as host[:port] (port 5000 by default); without the kind, it is told from the last scan, from the address, or from the contacts; without addr, asks to choose among what a scan finds (BLE and TCP are scanned the first time only, scan again to refresh; kind, via, password, repeater and baud narrow the choice)
    name: connection name (default: from the address)
    via: companion connection to reach a repeater, room or sensor through (default: the current one, else the only one that knows the node)
    password: -p; login password of a node reached through a companion
    repeater: serial line of a repeater, room or sensor: do not try the companion protocol first
    baud: serial line speed
    kind: ble, tcp, serial or mesh: only connect to that kind of target (an address that does not tell its kind is taken for one of it); completion lists only that kind
    pin: BLE pin: pairs with the companion (through the OS) using it
    """
    if addr is None:
        kind = kind or ("mesh" if via or password is not None else "serial" if repeater or baud != DEFAULT_BAUD else "ble" if pin is not None else None)
        target = await choose_target(session, kind, via)
    else:
        target = await resolve_target(session, addr, via, kind)
    if via is not None and target.kind != "mesh":
        raise CmdError(f"via only applies to a node reached through a companion, not to {target.kind}", ERR_USAGE)
    if (repeater or baud != DEFAULT_BAUD) and target.kind != "serial":
        raise CmdError(f"repeater and baud only apply to a serial line, not to {target.kind}", ERR_USAGE)
    if password is not None and target.kind != "mesh":
        raise CmdError(f"password only applies to a node reached through a companion, not to {target.kind}", ERR_USAGE)
    if pin is not None and target.kind != "ble":
        raise CmdError(f"pin only applies to a BLE companion, not to {target.kind}", ERR_USAGE)
    name = name or target.default_name()
    if name in session.connections:
        raise CmdError(f"{name} is already connected")

    if target.kind == "mesh":
        mc, lock = session.get(target.via)
        if not isinstance(mc, MeshCore):
            raise CmdError(f"{target.via} is not a companion", ERR_USAGE)
        async with lock:
            return {"kind": "mesh", **await open_mesh(session, target.via, target.address, name, password)}
    if target.kind == "serial":
        return await open_serial(session, target.address, name, baud, repeater)
    mc = await (open_tcp(target) if target.kind == "tcp" else backend_companion.connect_ble(target.address, None if pin is None else str(pin)))
    await attach_companion(session, mc, name)
    return {"connected": name, "kind": target.kind}