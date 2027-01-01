"""Message fetching commands of a companion."""
import asyncio

from meshcore import MeshCore
from meshcore.events import EventType

from ..backend_companion import is_auto_fetching, set_auto_fetch, sync
from ..helpers.errors import CmdError, ERR_NO_REPLY, ERR_USAGE
from .base import command

@command(on=MeshCore, complete={"state": lambda ctx: ["on", "off"]})
async def auto_fetch(mc, state=None):
    """Fetch messages as they arrive, or leave them in the companion."""
    if state not in (None, "on", "off"):
        raise CmdError("state is on or off", ERR_USAGE)
    if state == "on" and not is_auto_fetching(mc):
        await sync(mc)
    if state is not None:
        await set_auto_fetch(mc, state == "on")
    return {"auto_fetch": "on" if is_auto_fetching(mc) else "off"}

@command(on=MeshCore)
async def recv(mc):
    """Fetch and return the next pending message."""
    return await mc.commands.get_msg()

@command(on=MeshCore)
async def sync_msgs(mc):
    """Fetch all pending messages."""
    was_fetching = await set_auto_fetch(mc, False) if is_auto_fetching(mc) else False
    try:
        return {"synced": await sync(mc)}
    finally:
        if was_fetching:
            await set_auto_fetch(mc, True)

async def _wait_for_message(mc, timeout):
    tasks = [asyncio.create_task(mc.wait_for_event(event_type, timeout=timeout or None))
             for event_type in (EventType.CONTACT_MSG_RECV, EventType.CHANNEL_MSG_RECV)]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        return next((task.result() for task in done if task.result() is not None), None)
    finally:
        await asyncio.gather(*tasks, return_exceptions=True)

@command(on=MeshCore)
async def wait_msg(mc, timeout=0.0):
    """Wait for and return the next received message."""
    if not isinstance(timeout, (int, float)) or timeout < 0:
        raise CmdError("timeout must be a non-negative number", ERR_USAGE)
    was_fetching = await set_auto_fetch(mc, True)
    try:
        result = await _wait_for_message(mc, timeout)
    finally:
        if not was_fetching:
            await set_auto_fetch(mc, False)
    if result is None:
        raise CmdError("no message received", ERR_NO_REPLY)
    return result

@command(on=MeshCore)
async def wait_ack(mc, timeout=0.0):
    """Wait for the next message acknowledgement."""
    if not isinstance(timeout, (int, float)) or timeout < 0:
        raise CmdError("timeout must be a non-negative number", ERR_USAGE)
    result = await mc.wait_for_event(EventType.ACK, timeout=timeout or None)
    if result is None:
        raise CmdError("no acknowledgement received", ERR_NO_REPLY)
    return result