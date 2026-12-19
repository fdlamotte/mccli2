import asyncio
import random

from meshcore.events import EventType
from meshcore import MeshCore

from .kernel import command, CmdError, ERR_NO_CONNECTION, command_names, connectable_names, connection_names
from .backend_mesh import MeshLink
from . import backend_companion, kernel

kernel.add_context(MeshCore, "Companion")
kernel.add_context(MeshLink, "Repeater, room and sensor")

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

@command(on=MeshCore)
async def infos(mc):
    """Show companion infos."""
    res = await mc.commands.send_device_query()
    if not res.is_error():
        res.payload = res.payload | mc.self_info
    return res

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
    source = next(n for n, (c, _) in session.connections.items() if c is mc)
    # subscribe BEFORE sending; responses carry the tag as hex of its 4 LE bytes
    sub = mc.subscribe(EventType.DISCOVER_RESPONSE,            # results, emitted as they arrive
                       lambda ev: session.emit_result({**kernel.event_to_dict(ev), "source": source}),
                       {"tag": tag.to_bytes(4, "little").hex()})
    try:
        res = await mc.commands.send_node_discover_req(0xFF, tag=tag)
        if not res.is_error():
            await asyncio.sleep(timeout)
        return res
    finally:
        sub.unsubscribe()

@command(on=MeshCore, fallback=True)
async def cli(mc, text):
    """Run a line in the companion's CLI (used for unknown commands)."""
    res = await mc.commands.run_cli_command(text)
    return res

@command(on=MeshCore, session=True, name="connect", shorts={"p":"password"}, complete={"node": connectable_names})
async def mesh_connect(mc, session, node, name=None, password=None):
    """Connect to a repeater, room or sensor via the companion.

    node: contact name
    name: connection name (default: node)
    password: -p; a login is made if there is no path or a password
    """
    await mc.ensure_contacts()
    name = name or node
    if name in session.connections:
        raise CmdError(f"{name} is already connected")
    contact = mc.get_contact_by_name(node)
    if contact is None:
        raise CmdError(f"unknown contact: {node}")
    gateway = next(n for n, (c, _) in session.connections.items() if c is mc)
    link = MeshLink(mc, contact, gateway)
    session.add_connection(link, name, lock=session.connections[gateway][1])
    session.current = name
    login_res = {"no_login": "already has path"}
    if not link.has_path() or not password is None:
        if password is None:
            password = ""
        try:
            login_res = await login(link, password)
        except CmdError as e:
            login_res = {"no_login": f"error: {e}"}
    return {"connected": name, "gateway": link.gateway, "login": login_res}

@command(applyToContacts=True)
async def msg(mc, contact, text):
    """Send a message.

    node: contact name (companion only)
    text: message
    """
    return await mc.commands.send_msg(contact, text)

@command(applyToContacts=True)
async def reset_path(mc, contact):
    """Reset the path to a contact."""
    return await mc.commands.reset_path(contact)

@command(applyToContacts=True)
async def path(mc, contact):
    """Show the path to a contact."""
    path = contact["out_path"]
    path_len = contact["out_path_len"]
    return {"adv_name" : contact["adv_name"],
            "out_path_hash_mode" : contact["out_path_hash_mode"],
            "out_path_len" : path_len,
            "out_path" : path}

@command(applyToContacts=True)
async def contact_info(mc, contact):
    """Show a contact."""
    return contact

@command(on=MeshLink, shorts={"p":"password"})
async def login(link, password=""):
    """Log into the node.

    password: -p
    """
    await link.login(password)
    return {"logged_in": link.contact["adv_name"]}

@command(on=MeshLink)
async def req_status(link):
    """Request node status."""
    return await link.status()

@command(on=MeshLink)
async def req_telemetry(link):
    """Request node telemetry."""
    return {"lpp": await link.telemetry()}

@command(on=MeshLink, fallback=True)
async def cmd(link, text):
    """Run a line in the node's CLI (used for unknown commands)."""
    return {"text": await link.cmd(text)}

@command(session=True, everywhere=True, name="help", complete={"name": command_names})
async def help_command(session, name=None):
    """List commands, or document one.

    name: command ("/name" for root)
    """
    return kernel.help_command(session, name) if name else {"help": None, "commands": kernel.help_commands(session)}
