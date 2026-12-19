import asyncio
import random

from meshcore.events import EventType
from meshcore import MeshCore

from .kernel import command, CmdError, ERR_NO_CONNECTION, connectable_names, connection_names
from .backend_mesh import MeshLink
from . import backend_companion, kernel

kernel.add_context(MeshCore)
kernel.add_context(MeshLink)

@command(session=True, complete={"addr": lambda ctx: ctx.sess.scanned_devices()})
async def connect(session, addr, name=None):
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
    if name == "/":
        session.current = None
    elif name not in session.connections:
        raise CmdError(f"No connection {name!r}", ERR_NO_CONNECTION)
    else:
        session.current = name
    return {"current": name}

@command(session=True)
async def connections(session):
    return {"connections": list(session.connections), "current": session.current}

@command(session=True)
async def scan(session, timeout=5.0):
    session.scanned = await backend_companion.scan(timeout)
    return {"res": session.scanned}

@command(on=MeshCore)
async def infos(mc):
    res = await mc.commands.send_device_query()
    if not res.is_error():
        res.payload = res.payload | mc.self_info
    return res

@command(on=MeshCore)
async def contacts(mc):
    await mc.ensure_contacts()
    return {"contacts": mc.contacts}

@command(on=MeshCore, session=True)
async def node_discover(mc, session, timeout=5.0):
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
    res = await mc.commands.run_cli_command(text)
    return res

@command(on=MeshCore, session=True, name="connect", shorts={"p":"password"}, complete={"node": connectable_names})
async def mesh_connect(mc, session, node, name=None, password=None):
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
    return await mc.commands.send_msg(contact, text)

@command(applyToContacts=True)
async def reset_path(mc, contact):
    return await mc.commands.reset_path(contact)

@command(applyToContacts=True)
async def path(mc, contact):
    path = contact["out_path"]
    path_len = contact["out_path_len"]
    return {"adv_name" : contact["adv_name"],
            "out_path_hash_mode" : contact["out_path_hash_mode"],
            "out_path_len" : path_len,
            "out_path" : path}

@command(applyToContacts=True)
async def contact_info(mc, contact):
    return contact

@command(on=MeshLink, shorts={"p":"password"})
async def login(link, password=""):
    await link.login(password)
    return {"logged_in": link.contact["adv_name"]}

@command(on=MeshLink)
async def req_status(link):
    return await link.status()

@command(on=MeshLink)
async def req_telemetry(link):
    return {"lpp": await link.telemetry()}

@command(on=MeshLink, fallback=True)
async def cmd(link, text):
    return {"text": await link.cmd(text)}
