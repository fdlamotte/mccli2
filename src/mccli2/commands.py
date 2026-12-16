import asyncio
import random

from meshcore.events import Event, EventType

from .kernel import command, CmdError
from . import backend_ble

@command
async def infos(mc):
    return await mc.commands.send_device_query()

@command
async def contacts(mc):
    await mc.ensure_contacts()
    return Event(EventType.CONTACTS, mc.contacts)

@command
async def msg(mc, contact, text):
    await mc.ensure_contacts()
    c = mc.get_contact_by_name(contact)
    if c is None:
        raise CmdError(f"Unknown contact {contact}")
    return await mc.commands.send_msg(c, text)

@command
async def node_discover(mc, timeout=5.0):
    tag = random.randint(1, 0xFFFFFFFF)
    q = asyncio.Queue()
    # subscribe BEFORE sending; responses carry the tag as hex of its 4 LE bytes
    sub = mc.subscribe(EventType.DISCOVER_RESPONSE, q.put_nowait,
                       {"tag": tag.to_bytes(4, "little").hex()})
    try:
        res = await mc.commands.send_node_discover_req(0xFF, tag=tag)
        yield res                                    # fast reply
        if res.is_error():
            return
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while (left := end - loop.time()) > 0:       # completion events
            try:
                yield await asyncio.wait_for(q.get(), left)
            except asyncio.TimeoutError:
                break
    finally:
        sub.unsubscribe()

@command(session=True)
async def connect(session, addr, name=None):
    if name is None:
        name=str(addr)
    mc = await backend_ble.connect(addr)
    session.add_connection(mc, name)
    return Event(EventType.CONNECTED, {"name": name})

@command(session=True)
async def to(session, name):
    if name not in session.connections:
        raise CmdError(f"No connection {name!r}")
    session.current = name
    return Event(EventType.OK, {"current": name})