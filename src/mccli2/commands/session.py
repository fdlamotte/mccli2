"""Commands of the session itself: connections, scan, help. Available whatever the current connection."""
import asyncio
from pathlib import PurePath

from ..helpers.errors import CmdError, ERR_NO_CONNECTION
from ..helpers import helpdoc
from .. import backend_companion, backend_serial
from ..backend_serial import SerialLink
from .base import command, connection_names, serial_ports

@command(session=True, complete={"addr": lambda ctx: ctx.sess.scanned_devices()})
async def connect(session, addr, name=None):
    """Connect to a companion over BLE.

    addr: address or name (see scan)
    name: connection name (default: addr)
    """
    if name is None:
        name=str(addr)
    mc = await backend_companion.connect(addr)
    if session.preload_contacts:
        await mc.ensure_contacts()   # the node only sends them when asked, and completion lists them without any I/O

    mc.synced = await backend_companion.listen(mc, lambda e: session.emit({**e, "source": name}), fetch_stored=session.sync_on_connect)
    session.add_connection(mc, name)
    session.current = name
    mc.auto_update_contacts = session.auto_update_contacts
    return {"connected": name}

@command(session=True, complete={"port": serial_ports})
async def connect_serial(session, port, name=None, baud=115200):
    """Connect to a repeater, room or sensor on a serial line, through its CLI.

    port: serial port, by name or device (see scan_serial)
    name: connection name (default: the port's name)
    baud: line speed
    """
    ports = await asyncio.to_thread(backend_serial.scan)
    address = ports[port]["address"] if port in ports else port
    name = name or PurePath(address).name
    if name in session.connections:
        raise CmdError(f"{name} is already connected")
    if any(isinstance(c, SerialLink) and c.port == address for c, _ in session.connections.values()):
        raise CmdError(f"{address} is already connected")
    link = await SerialLink.open(address, baud, lambda e: session.emit({**e, "source": name}))
    session.add_connection(link, name)
    session.current = name
    return {"connected": name, "port": address}

@command(session=True, everywhere=True, complete={"name": connection_names})
async def to(session, name):
    """Switch connection ("/" for none)."""
    if name == "/":
        session.current = None
    elif name not in session.connections:
        raise CmdError(f"No connection {name!r}", ERR_NO_CONNECTION)
    else:
        session.current = name
    return {"current": name}

@command(session=True)
async def connections(session):
    """List connections."""
    return {"connections": list(session.connections), "current": session.current}

@command(session=True)
async def scan(session, timeout=5.0):
    """Scan for BLE devices.

    timeout: seconds
    """
    session.scanned = await backend_companion.scan(timeout)
    return {"res": session.scanned}

@command
async def scan_serial():
    """List the serial ports."""
    return {"res": await asyncio.to_thread(backend_serial.scan)}

@command(session=True, everywhere=True, name="help", complete={"name": helpdoc.command_names})
async def help_command(session, name=None):
    """List commands, or document one.

    name: command ("/name" for root)
    """
    return helpdoc.run(session, name)