"""Commands of a repeater, room or sensor: through a companion (MeshLink) or on a serial line (SerialLink)."""
from ..backend_mesh import MeshLink
from ..backend_serial import SerialLink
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