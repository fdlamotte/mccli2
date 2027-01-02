"""The connect command: completion, choice of the target, opening of each kind of connection."""
import asyncio
import dataclasses
import ipaddress

from meshcore.events import EventType

from ..helpers.errors import CmdError, ERR_CONNECT, ERR_DEVICE, ERR_USAGE
from .. import backend_companion, backend_mesh, backend_serial
from ..backend_serial import SerialLink
from ..backend_companion import DEFAULT_BAUD
from ..helpers import targets
from ..helpers.targets import Target
from .base import command
from .discovery import scan, serial_found

PORT_RELEASE = 0.5   # seconds a serial port is given to be released after a failed attempt

async def resolve_target(session, addr, kind=None):
    """The Target `addr` stands for (see targets.resolve), else a BLE device."""
    ports = await serial_found(session)
    try:
        target = targets.resolve(addr, session.scanned + ports, kind) or Target("ble", addr)
    except ValueError as e:
        raise CmdError(str(e), ERR_USAGE) from e
    if target.kind == "serial":   # `serial:ttyUSB0` too: the short name of a port
        target = dataclasses.replace(target, address=next((p.address for p in ports if p.name == target.address), target.address))
    return target

QUICK_KINDS = ("serial",)

def target_label(t):
    """A found target as a line of the selector: kind, address, what it is."""
    where, what = {"tcp": (f"{t.address}:{t.port}", t.name), "serial": (t.address, t.description)}.get(t.kind, (t.address, t.name))
    return f"{t.kind:<7}{where:<22} {what or ''}".rstrip()

async def choose_target(session, kind):
    """What a scan finds (of that kind), for the person to choose among."""
    if session.select is None:
        raise CmdError("addr is needed: this frontend cannot ask to choose", ERR_USAGE)
    # a scan of BLE or TCP takes seconds and is made once; the serial ports are listed again, at once
    todo = [k for k in targets.KINDS if kind in (None, k) and (k in QUICK_KINDS or k not in session.scanned_kinds)]
    results = await asyncio.gather(*(scan(session, kind=k) for k in todo), return_exceptions=True)
    errors = {k: str(r) for k, r in zip(todo, results) if isinstance(r, CmdError)}   # no bluetooth, say, is no reason not to list the rest
    if errors:
        session.emit({"errors": errors})
    for r in results:
        if isinstance(r, BaseException) and not isinstance(r, CmdError):
            raise r
    found = [t for t in session.scanned if kind in (None, t.kind)]
    if not found:
        raise CmdError("no device found", ERR_CONNECT)
    found.sort(key=lambda t: targets.KINDS.index(t.kind))
    target = await session.select("mccli2 device selector", "Choose the device to connect to:", [(t, target_label(t)) for t in found])
    if target is None:
        raise CmdError("no choice made", ERR_USAGE)
    return target

def follow_contacts(session, mc, lock):
    """Reads the contacts again when a node advertises or changes its path, as meshcore's auto update does,
    but never next to a command: the radio answers ERR to a read during a read, and that ERR ends the command."""
    waiting = False

    async def refresh():
        nonlocal waiting
        async with lock:
            waiting = False
            await mc.ensure_contacts(follow=True)

    def changed(ev):
        nonlocal waiting
        if not waiting:   # one that has not started yet will do for both
            waiting = True
            session.spawn(refresh())

    for t in (EventType.ADVERTISEMENT, EventType.PATH_UPDATE):
        mc.subscribe(t, changed)

async def attach_companion(session, mc, name):
    """Makes `mc`, just connected, a connection of the session."""
    try:
        mc.preset_scopes = dict(session.preset_scopes)   # as they are now
        mc.preset_mutes = set(session.preset_mutes)
        if session.reset_scope_on_connect:
            await backend_companion.set_flood_scope(mc, "")   # (a firmware without scopes answers an error)
        if session.preload_contacts:
            await mc.ensure_contacts()
            try:
                await backend_companion.get_channels(mc)
            except CmdError:   # read again when they are needed
                pass
        mc.receive = backend_companion.receiver(mc, lambda ev: None if session.hide(mc, ev) else session.emit(ev, name))
        for type in backend_companion.MESSAGES:   # always: any fetch may bring one
            mc.subscribe(type, mc.receive)
        mc.notify = lambda ev: session.emit(ev, name)   # for the commands that tell something before they are done
        on_login = backend_mesh.login_listener(mc, mc.notify)
        for type in (EventType.LOGIN_SUCCESS, EventType.LOGIN_FAILED):
            mc.subscribe(type, on_login)
        session.show_kept(mc, name)   # first: older than what is waiting in the companion
        if session.sync_on_connect:   # before the automatic fetching, so they do not compete
            mc.synced = await backend_companion.sync(mc)
        if session.auto_message_fetching:
            await backend_companion.hold_fetch(mc, "user")
    except BaseException:
        await mc.disconnect()
        raise
    session.add_connection(mc, name)
    # in a task of its own: mc.disconnect() waits for the handlers, so it cannot be called from one
    mc.subscribe(EventType.DISCONNECTED, lambda ev: session.spawn(session.lost(name, mc, ev.payload.get("reason"))))
    session.on_connected(name)
    if session.auto_update_contacts:
        follow_contacts(session, mc, session.connections[name][1])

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
            services = await backend_companion.mdns_discover()
        except CmdError:
            services = []
        service = backend_companion.match_mdns(target.address, services)
        if service is None:
            raise CmdError(f"{first}; and no {target.address} found with mDNS", ERR_CONNECT) from first
        return await backend_companion.connect_tcp(service["addresses"][0], service["port"])

async def watch_serial(session, link, name):
    """Waits for the line of `link` to be lost (disconnecting cancels its reading instead)."""
    await asyncio.wait([link.task])
    await session.lost(name, link, "serial_disconnect")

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
    link = await SerialLink.open(address, baud, lambda e: session.emit(e, name))
    res = {"connected": name, "kind": "serial", "role": "repeater", "port": address}
    if not repeater:   # a line where nothing was heard is not a repeater: say so instead of connecting to silence
        try:
            res["version"] = await link.cmd("ver")
        except CmdError as e:
            if e.code != ERR_DEVICE:   # (a CLI that does not know `ver` is still a CLI)
                await link.disconnect()
                raise CmdError(f"nothing answers on {address}, neither as a companion nor as a repeater (--repeater to connect anyway)", ERR_CONNECT) from None
        except asyncio.CancelledError:   # killed: do not keep the port
            await link.disconnect()
            raise
    session.add_connection(link, name)
    session.spawn(watch_serial(session, link, name))
    session.on_connected(name)
    return res

def complete_addr(ctx):
    """What connect completes."""
    sess, opts = ctx.sess, ctx.opts
    kinds = [k for k in targets.KINDS if opts.get("kind") in (None, "", k)]
    if "repeater" in opts or "baud" in opts:
        kinds = [k for k in kinds if k == "serial"]
    found = []
    for k in kinds:
        if k == "serial":   # a local listing, quick enough to be made at each completion
            found += [(n, p["description"], ((p["address"], n),)) for n, p in backend_serial.scan().items()]
        else:
            found += sess.scanned_devices(k)
    return found

def complete_kind(ctx):
    return [(k, "connection kind") for k in targets.KINDS]

@command(session=True, complete={"addr": complete_addr, "kind": complete_kind})
async def connect(session, addr=None, name=None, repeater=False, baud=DEFAULT_BAUD, kind=None, pin=None):
    """Connect to a companion (BLE, TCP or serial) or to a repeater, room or sensor on a serial line.

    addr: [ble:|tcp:|serial:]address, tcp as host[:port] (port 5000 by default); without the kind, it is told from the last scan or from the address (else it is taken for a BLE device); without addr, asks to choose among what a scan finds (BLE and TCP are scanned the first time only, scan again to refresh; kind, repeater, baud and pin narrow the choice)
    name: connection name (default: from the address)
    repeater: serial line of a repeater, room or sensor: do not try the companion protocol first
    baud: serial line speed
    kind: ble, tcp or serial: only connect to that kind of target (an address that does not tell its kind is taken for one of it); completion lists only that kind
    pin: BLE pin: pairs with the companion (through the OS) using it
    """
    if addr is None:
        kind = kind or ("serial" if repeater or baud != DEFAULT_BAUD else "ble" if pin is not None else None)
        target = await choose_target(session, kind)
    else:
        target = await resolve_target(session, addr, kind)
    if (repeater or baud != DEFAULT_BAUD) and target.kind != "serial":
        raise CmdError(f"repeater and baud only apply to a serial line, not to {target.kind}", ERR_USAGE)
    if pin is not None and target.kind != "ble":
        raise CmdError(f"pin only applies to a BLE companion, not to {target.kind}", ERR_USAGE)
    name = name or target.default_name()
    if name in session.connections:
        raise CmdError(f"{name} is already connected")
    wanted = {name, (target.kind, target.address, target.port)}
    if wanted & session.connecting:   # checking the session alone would let two through while they open
        raise CmdError(f"{name} is already being connected")
    session.connecting |= wanted
    try:
        return await open_target(session, target, name, repeater, baud, pin)
    finally:
        session.connecting -= wanted

async def open_target(session, target, name, repeater, baud, pin):
    if target.kind == "serial":
        return await open_serial(session, target.address, name, baud, repeater)
    mc = await (open_tcp(target) if target.kind == "tcp" else backend_companion.connect_ble(target.address, None if pin is None else str(pin)))
    await attach_companion(session, mc, name)
    return {"connected": name, "kind": target.kind}

@command(session=True, everywhere=True, conn_param="name", complete={"name": lambda ctx: list(ctx.sess.connections)})
async def disconnect(session, name=None):
    """Close a connection, and those made through it.

    name: connection name (interactive: the current one by default)
    """
    if name is None:
        raise CmdError("which connection?", ERR_USAGE)
    return {"disconnected": await session.disconnect(name)}

@command(session=True)
async def connections(session):
    """List connections."""
    return {"connections": list(session.connections)}