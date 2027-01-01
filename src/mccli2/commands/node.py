"""Commands of a repeater, room or sensor: through a companion (MeshLink) or on a serial line (SerialLink)."""
from ..backend_mesh import MeshLink
from ..backend_serial import SerialLink
from ..backend_companion import contacts_of, resolve_contact
from ..helpers.errors import CmdError, ERR_USAGE, cli_reply
from .base import command

@command(on=MeshLink)
async def req_status(link):
    """Request node status."""
    return await link.status()

@command(on=MeshLink)
async def req_neighbours(link):
    """Request node neighbours."""
    result = await link.neighbours()
    neighbours = []
    for neighbour in result["neighbours"]:
        contact = link.mc.get_contact_by_key_prefix(neighbour["pubkey"])
        neighbours.append({**neighbour, **({"name": contact["adv_name"]} if contact else {})})
    return {**result, "neighbours": neighbours}

@command(on=MeshLink)
async def req_acl(link):
    """Request node access control list."""
    result = []
    for entry in await link.acl():
        contact = link.mc.get_contact_by_key_prefix(entry["key"])
        name = contact["adv_name"] if contact else None
        if name is None and link.mc.self_info["public_key"].startswith(entry["key"]):
            name = "self"
        result.append({**entry, **({"name": name} if name else {}),
                       "perm_hex": f"{entry['perm']:02x}"})
    return {"name": link.contact["adv_name"], "acl": result}

@command(on=MeshLink)
async def req_owner(link):
    """Request node owner."""
    return await link.owner()

@command(on=MeshLink)
async def req_owner_info(link):
    """Request node owner information."""
    return await link.owner_info()

@command(on=MeshLink)
async def req_regions(link):
    """Request node regions."""
    return {"repeater": link.contact["adv_name"], "regions": await link.regions()}

@command(on=MeshLink)
async def req_clock(link):
    """Request node clock."""
    return await link.clock()

@command(on=MeshLink, complete={
    "key": lambda ctx: contacts_of(ctx.target.mc, text=ctx.text) + [("self", "self")]
})
async def setperm(link, key, perm):
    """Set a node's ACL permissions."""
    if key == "self" or link.mc.self_info["public_key"].startswith(key.lower()):
        key = link.mc.self_info["public_key"]
    else:
        contact = await resolve_contact(link.mc, key, key_size=6)
        key = contact if isinstance(contact, str) else contact["public_key"]
    try:
        raw = str(perm)
        perm = int(raw[1:], 10) if raw.startswith("#") else int(raw, 0 if raw.lower().startswith("0x") else 16)
    except (TypeError, ValueError):
        raise CmdError("permission must be hexadecimal, 0x-prefixed, or #decimal", ERR_USAGE) from None
    if not 0 <= perm <= 0xFF:
        raise CmdError("permission must be from 0 to 255", ERR_USAGE)
    return {"text": cli_reply(await link.cmd(f"setperm {key} {perm}"))}

@command(applyToContacts=True, name="contact_telemetry", key_size=32)
async def contact_telemetry(mc, contact):
    """Request node telemetry."""
    return {"lpp": await MeshLink(mc, contact, None).telemetry()}

@command(on=MeshLink, fallback=True)
async def cmd(link, text):
    """Run a line in the node's CLI (used for unknown commands)."""
    return {"text": cli_reply(await link.cmd(text))}

SERIAL_LINE = 158   # bytes of a command line: char command[160] in the repeater's and sensor's main.cpp

@command(on=SerialLink, name="cmd", fallback=True)
async def serial_cmd(link, text):
    """Run a line in the node's CLI (used for unknown commands)."""
    if "\r" in text or "\n" in text or len(text.encode()) > SERIAL_LINE:   # the rest would run as another command
        raise CmdError(f"one command per call: no line break, at most {SERIAL_LINE} bytes", ERR_USAGE)
    return {"text": await link.cmd(text)}