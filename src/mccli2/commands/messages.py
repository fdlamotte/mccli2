"""Message fetching commands of a companion."""
import asyncio

from meshcore import MeshCore
from meshcore.events import EventType

from ..backend_companion import hold_fetch, is_auto_fetching, paused_fetch, release_fetch, sync
from ..helpers.errors import CmdError, ERR_NO_REPLY, ERR_USAGE
from ..helpers.jobs import waiting
from .base import command

@command(on=MeshCore, complete={"state": lambda ctx: ["on", "off"]})
async def auto_fetch(mc, state=None):
    """Fetch messages as they arrive, or leave them in the companion."""
    if state not in (None, "on", "off"):
        raise CmdError("state is on or off", ERR_USAGE)
    if state == "on":
        await hold_fetch(mc, "user", drain=True)
    elif state == "off":   # it stays on as long as a watch or a command needs it
        await release_fetch(mc, "user")
    return {"auto_fetch": "on" if is_auto_fetching(mc) else "off"}

@command(on=MeshCore)
async def recv(mc):
    """Fetch and return the next pending message."""
    return await mc.commands.get_msg()

@command(on=MeshCore)
async def sync_msgs(mc):
    """Fetch all pending messages."""
    async with paused_fetch(mc):
        return {"synced": await sync(mc)}

async def _wait_for_message(mc, timeout):
    tasks = [asyncio.create_task(mc.wait_for_event(event_type, timeout=timeout or None))
             for event_type in (EventType.CONTACT_MSG_RECV, EventType.CHANNEL_MSG_RECV)]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        return next((task.result() for task in done if task.result() is not None), None)
    finally:
        for task in tasks:   # ours may be cancelled while both still wait
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

@command(on=MeshCore)
async def wait_msg(mc, timeout=0.0):
    """Wait for and return the next received message."""
    if not isinstance(timeout, (int, float)) or timeout < 0:
        raise CmdError("timeout must be a non-negative number", ERR_USAGE)
    claim = object()
    try:
        await hold_fetch(mc, claim)
        with waiting("event"):
            result = await _wait_for_message(mc, timeout)
    finally:
        await release_fetch(mc, claim)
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