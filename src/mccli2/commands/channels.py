"""Commands for channels stored on a companion."""
import secrets

from meshcore import MeshCore

from ..backend_companion import channels_of, get_channel_by_name, get_channels, is_muted, set_muted
from ..backend_companion import set_channel as write_channel

from ..helpers.errors import CmdError, ERR_USAGE
from ..helpers.jobs import locked
from .base import command
from .contact import _parse_path

@command(on=MeshCore)
async def channels(mc):
    """Get channels from companion."""
    return await get_channels(mc)

@command(on=MeshCore)
async def add_channel(mc, name, channel_key=None):
    """Add a channel in the first free slot."""
    if not isinstance(name, str) or not name:
        raise CmdError("add_channel needs a name", ERR_USAGE)

    secret = None
    if channel_key is not None:
        if name.startswith("#"):
            raise CmdError("the key of a # channel is made from its name", ERR_USAGE)
        try:
            secret = bytes.fromhex(channel_key)
        except (TypeError, ValueError):
            secret = b""
        if len(secret) != 16:
            raise CmdError("a channel key is 32 hex digits", ERR_USAGE)
    elif not name.startswith("#"):
        secret = secrets.token_bytes(16)

    slot = next((c["channel_idx"] for c in await get_channels(mc) if not c["channel_name"]), None)
    if slot is None:
        raise CmdError("no free channel slot")
    return await write_channel(mc, slot, name, secret)

@command(on=MeshCore, name="set_channel",
         complete={"chan": lambda ctx: channels_of(ctx.target)})
async def set_channel_command(mc, chan, name, channel_key=None):
    """Set an existing channel's name and key."""
    if not isinstance(name, str) or not name:
        raise CmdError("set_channel needs a name (remove_channel frees a slot)", ERR_USAGE)
    if channel_key is not None and name.startswith("#"):
        raise CmdError("the key of a # channel is made from its name", ERR_USAGE)
    chan = str(chan)
    if chan.isdecimal():
        slot = int(chan)
        if slot >= len(await get_channels(mc)):
            raise CmdError(f"no channel {slot}", ERR_USAGE)
    else:
        slot = (await get_channel_by_name(mc, chan))["channel_idx"]
    secret = None
    if channel_key is not None:
        try:
            secret = bytes.fromhex(channel_key)
        except (TypeError, ValueError):
            secret = b""
        if len(secret) != 16:
            raise CmdError("a channel key is 32 hex digits", ERR_USAGE)
    elif not name.startswith("#"):
        current = (await get_channels(mc))[slot]
        if not current["channel_name"]:
            raise CmdError(f"channel {slot} is empty: give a key, or use add_channel", ERR_USAGE)
        secret = bytes.fromhex(current["channel_secret"])
    return await write_channel(mc, slot, name, secret)

@command(on=MeshCore, complete={"chan": lambda ctx: channels_of(ctx.target)})
async def remove_channel(mc, chan):
    """Remove a channel."""
    chan = str(chan)
    if not chan:
        raise CmdError("remove_channel needs a channel number or name", ERR_USAGE)
    if chan.isdecimal():
        slot = int(chan)
        if slot >= len(await get_channels(mc)):
            raise CmdError(f"no channel {slot}", ERR_USAGE)
    else:
        slot = (await get_channel_by_name(mc, chan))["channel_idx"]
    return await write_channel(mc, slot, "", bytes(16))

@command(on=MeshCore, complete={"chan": lambda ctx: channels_of(ctx.target)})
async def chan(mc, chan="0", text="", *, channel_key=None):
    """Send a message through a channel."""
    if not text:
        raise CmdError("chan needs a text to send", ERR_USAGE)
    chan = str(chan)
    if chan.isdecimal():
        slot = int(chan)
        if slot > 255:
            raise CmdError("a channel number is 0 to 255", ERR_USAGE)
    else:
        slot = (await get_channel_by_name(mc, chan))["channel_idx"]
    listed = await get_channels(mc) if channel_key else getattr(mc, "channels", [])
    current = next((c for c in listed if c["channel_idx"] == slot), None)
    if channel_key and (current is None or current.get("channel_secret") != channel_key):
        raise CmdError(f"channel {slot} is not the one of this chat any more: choose it again with to")
    if current and not current["channel_name"]:
        raise CmdError(f"channel {slot} is empty")
    room = 160 - len(((getattr(mc, "self_info", None) or {}).get("name") or "").encode()) - 2
    if len(text.encode()) > room:
        raise CmdError(f"message too long: {len(text.encode())} bytes, {room} fit on a channel", ERR_USAGE)
    return await mc.commands.send_chan_msg(slot, text)

@command(on=MeshCore, shorts={"p": "path"},
         complete={"chan": lambda ctx: channels_of(ctx.target)})
async def chan_data(mc, chan, datatype, payload, *, path=None):
    """Send binary data through a channel."""
    chan = str(chan)
    if chan.isdecimal():
        slot = int(chan)
        if slot > 255:
            raise CmdError("a channel number is 0 to 255", ERR_USAGE)
    else:
        slot = (await get_channel_by_name(mc, chan))["channel_idx"]
    try:
        data_type = int(datatype, 0) if isinstance(datatype, str) else int(datatype)
    except (TypeError, ValueError):
        raise CmdError("datatype must be an integer from 1 to 65535", ERR_USAGE) from None
    if not 1 <= data_type <= 0xffff:
        raise CmdError("datatype must be an integer from 1 to 65535", ERR_USAGE)
    try:
        data = bytes.fromhex(payload)
    except (TypeError, ValueError):
        raise CmdError("payload must be hexadecimal", ERR_USAGE) from None
    if len(data) > 163:
        raise CmdError("payload must be at most 163 bytes", ERR_USAGE)
    path_bytes, path_hash_mode = None, 0
    if path is not None:
        hops, path_hash_mode = await _parse_path(mc, path)
        path_bytes = bytes.fromhex("".join(hops))
        path_hash_mode = path_hash_mode or 0
    return await mc.commands.send_channel_data(
        slot, data_type, data, path=path_bytes, path_hash_mode=path_hash_mode
    )

def _other_companions(ctx):
    source = getattr(ctx.target, "mc", ctx.target)
    return [(name, "companion") for name in ctx.sess.connections
            if name != ctx.sess.name_of(source)]

@command(applyToChannels=True, session=True,
         complete={"destination": _other_companions})
async def channel_copy(mc, channel, session, destination):
    """Copy a channel to another connected companion."""
    if destination == session.name_of(mc):
        raise CmdError("destination must be another companion", ERR_USAGE)
    target, lock = session.get(destination)
    key = None if channel["channel_name"].startswith("#") else channel["channel_secret"]
    async with locked(lock):
        return await add_channel(target, channel["channel_name"], key)

async def find_channel(mc, channel):
    """The named channel of number or name."""
    found = next((c for c in await get_channels(mc) if c["channel_name"] and
                  (str(c["channel_idx"]) == str(channel) or c["channel_name"].lower() == str(channel).lower())), None)
    if found is None:
        raise CmdError(f"Channel {channel} not found")
    return found

@command(applyToChannels=True)
async def channel_scope(mc, channel=None, scope=None):
    """Show or set a channel's scope."""
    channels = await get_channels(mc)
    if channel is None:
        return {"channel_scopes": {c["channel_name"]: c["scope"] for c in channels if "scope" in c}}
    if not isinstance(channel, dict):
        channel = await find_channel(mc, channel)
    if scope in ("0", ""):
        channel.pop("scope", None)
    elif scope is not None:
        channel["scope"] = scope
    return {"channel": channel["channel_name"], "scope": channel.get("scope")}

async def muted_channels(mc):
    return [c for c in await get_channels(mc) if c["channel_name"] and is_muted(mc, f"ch{c['channel_idx']}")]

@command(applyToChannels=True)
async def channel_mute(mc, channel=None):
    """Mute a channel on this companion."""
    if channel is None:
        return {"channel_mutes": [c["channel_name"] for c in await muted_channels(mc)]}
    if not isinstance(channel, dict):
        channel = await find_channel(mc, channel)
    set_muted(mc, f"ch{channel['channel_idx']}", True)
    return {"channel": channel["channel_name"], "mute": "on"}

@command(applyToChannels=True, session=True)
async def channel_unmute(mc, channel=None, sess=None):
    """Unmute a channel on this companion."""
    if channel is not None and not isinstance(channel, dict):
        if hasattr(channel, "show_kept") and isinstance(sess, str):
            channel, sess = sess, channel
        channel = await find_channel(mc, channel)
    found = await muted_channels(mc) if channel is None else [channel]
    for current in found:
        set_muted(mc, f"ch{current['channel_idx']}", False)
    sess.show_kept()
    if channel is None:
        return {"channel_unmuted": [c["channel_name"] for c in found]}
    return {"channel": found[0]["channel_name"], "mute": "off"}