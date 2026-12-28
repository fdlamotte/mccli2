"""Commands of a companion (MeshCore)."""
import asyncio
import random
import time, datetime

from meshcore.events import EventType
from meshcore import MeshCore

from ..helpers.errors import CmdError, ERR_USAGE
from ..backend_mesh import MeshLink
from ..helpers.json_tools import event_to_dict
from ..backend_companion import connectables_of, resolve_contact
from ..backend_companion import is_auto_fetching, set_auto_fetch, sync
from ..backend_companion import get_channels, get_channel_by_name, channels_of
from .base import command
from .node import login

@command(on=MeshCore)
async def infos(mc):
    """Show companion infos."""
    res = await mc.commands.send_device_query()
    if not res.is_error():
        res.payload = res.payload | mc.self_info
    return res

@command(on=MeshCore, complete={"state": lambda ctx: ["on", "off"]})
async def auto_fetch(mc, state=None):
    """Fetch messages as they arrive, or leave them in the companion.

    state: on (those already waiting are fetched first) or off; nothing to show the current one
    """
    if state not in (None, "on", "off"):
        raise CmdError("state is on or off", ERR_USAGE)
    if state == "on" and not is_auto_fetching(mc):
        await sync(mc)
    if state is not None:
        await set_auto_fetch(mc, state == "on")
    return {"auto_fetch": "on" if is_auto_fetching(mc) else "off"}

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
    source = session.name_of(mc)
    emit = session.emitter()   # the callback runs in another task: it must not look for the sink there
    # subscribe BEFORE sending; responses carry the tag as hex of its 4 LE bytes
    sub = mc.subscribe(EventType.DISCOVER_RESPONSE,            # results, emitted as they arrive
                       lambda ev: emit({**event_to_dict(ev), "source": source}),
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

@command(on=MeshCore, session=True, name="connect", shorts={"p":"password"}, 
         complete={"node": lambda ctx: connectables_of(ctx.target)})
async def mesh_connect(mc, session, node, name=None, password=None):
    """Connect to a repeater, room or sensor via the companion.

    node: contact name
    name: connection name (default: node)
    password: -p; a login is made if there is no path or a password
    """
    gateway = session.name_of(mc)
    contact = await resolve_contact(mc, node)
    name = name or contact["adv_name"]
    if name in session.connections:
        raise CmdError(f"{name} is already connected")
    link = MeshLink(mc, contact, gateway)
    session.add_connection(link, name, lock=session.connections[gateway][1])
    session.on_connected(name)
    login_res = {"no_login": "already has path"}
    if not link.has_path() or not password is None:
        if password is None:
            password = ""
        try:
            login_res = await login(link, password)
        except CmdError as e:
            login_res = {"no_login": f"error: {e}"}
    return {"connected": name, "gateway": link.gateway, "login": login_res}

@command(on=MeshCore, shorts={'s': 'sync'})
async def clock(mc, param=None, sync=False):
    """ gets time of the node or sync

    param(optional): time value or sync
    sync: same as passing sync
    """
    cur_time = 0

    if sync or param == "sync":
        cur_time = int(time.time())
    elif param:
        cur_time = int(param)

    if cur_time > 0:
        res = await mc.commands.set_time(cur_time)
    else:
        res = await mc.commands.get_time()
        if res and res.type != EventType.ERROR:
            res.payload["text"] = f'{datetime.datetime.fromtimestamp(res.payload["time"]).strftime("%Y-%m-%d %H:%M:%S")}'

    return res

@command(on=MeshCore)
async def channels(mc):
    """ Get channels from companion """
    return await get_channels(mc)

@command(on=MeshCore, complete={"chan": lambda ctx: channels_of(ctx.target)})
async def chan(mc, chan="0", text=""):
    """ 
    Send a message through a channel

    chan: channel number or name
    text: text to send
    """
    if chan.isnumeric():
        nb = int(chan)
    else:
        c = await get_channel_by_name(mc, chan)
        nb = c['channel_idx']

    return await mc.commands.send_chan_msg(nb, text)

@command(on=MeshCore, shorts={"f":"flood"})
async def advert(mc, flood=False):
    """
    Send an advert
    
    flood: flood advert
    """
    return await mc.commands.send_advert(flood)

@command(on=MeshCore, shorts={"u":"force_unscoped"})
async def scope(mc, scope=None, force_unscoped=False):
    """
    Sets scope
    
    scope: scope name, 0 or nothing resets and * forces unscope msgs
    force_unscoped: same as *
    """
    return await mc.commands.set_flood_scope(scope, force_unscoped)