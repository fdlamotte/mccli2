"""Commands of a repeater, room or sensor: through a companion (MeshLink) or on a serial line (SerialLink)."""
from ..backend_mesh import MeshLink
from ..backend_serial import SerialLink
from ..helpers.errors import CmdError, ERR_USAGE
from .base import command

@command(on=MeshLink, shorts={"p":"password", "t":"timeout", "a":"nowait"})
async def login(link, password="", timeout=0.0, nowait=False):
    """Log into the node.

    password: -p
    timeout: -t; seconds to wait for the answer (0: what the companion suggests)
    nowait: -a; only send the login: the answer is shown when it comes, until another login or request replaces it
    """
    if nowait:
        dropped = await link.send_login(password)
        return {"login": "sent", "node": link.contact["adv_name"], **({"dropped": dropped} if dropped else {})}
    await link.login(password, timeout)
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

SERIAL_LINE = 158   # bytes of a command line: char command[160] in the repeater's and sensor's main.cpp

@command(on=SerialLink, name="cmd", fallback=True)
async def serial_cmd(link, text):
    """Run a line in the node's CLI (used for unknown commands)."""
    if "\r" in text or "\n" in text or len(text.encode()) > SERIAL_LINE:   # the rest would run as another command
        raise CmdError(f"one command per call: no line break, at most {SERIAL_LINE} bytes", ERR_USAGE)
    return {"text": await link.cmd(text)}