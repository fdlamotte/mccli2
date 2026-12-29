"""Commands on a contact: on a companion (given the contact's name) or on a node connection (the node itself)."""
from ..backend_mesh import MeshLink
from ..helpers.errors import CmdError, ERR_NO_REPLY
from .base import command

class Refused(Exception):
    """The companion did not take a message."""

async def send_until_ack(mc, contact, text, **retries):
    """meshcore's send_msg_with_retry, which says nothing of a send the companion refused: here, if it has taken
    none yet, that ends the retries and its error is returned."""
    send, taken = mc.commands.send_msg, []
    async def checked(*args, **kwargs):
        res = await send(*args, **kwargs)
        if res.is_error() and not taken:
            raise Refused(res)
        taken.append(res)
        return res
    mc.commands.send_msg = checked   # what send_msg_with_retry sends with
    try:
        return await mc.commands.send_msg_with_retry(contact, text, **retries)
    except Refused as e:
        return e.args[0]
    finally:
        mc.commands.send_msg = send

@command(applyToContacts=True, key_size=6, shorts={"a":"wait_ack"})
async def msg(mc, contact, text, *, wait_ack=False):
    """Send a message.

    node: contact name (companion only)
    text: message
    wait_ack: -a; wait for the delivery ack; without one, send again (up to 3 attempts, the path is reset to flood after 2)
    """
    if not wait_ack:
        return await mc.commands.send_msg(contact, text)
    # the settings meshcore-cli has by default; a path can only be reset for a known contact, not for a bare prefix
    flood_after = 2 if isinstance(contact, dict) else 3
    res = await send_until_ack(mc, contact, text, max_attempts=3, flood_after=flood_after, max_flood_attempts=1)
    if res is None:
        raise CmdError("no ack received", ERR_NO_REPLY)
    return res

@command(applyToContacts=True, key_size=32)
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

@command(applyToContacts=True, shorts={"p":"password", "t":"timeout", "a":"nowait"})
async def login(mc, contact, password="", timeout=0.0, nowait=False):
    """Log into a repeater, room or sensor.

    node: contact name (companion only)
    password: -p
    timeout: -t; seconds to wait for the answer (0: what the companion suggests)
    nowait: -a; only send the login: the answer is shown when it comes, until another login or request replaces it
    """
    link = MeshLink(mc, contact, None)   # no connection is made
    if nowait:
        dropped = await link.send_login(password)
        return {"login": "sent", "node": link.contact["adv_name"], **({"dropped": dropped} if dropped else {})}
    await link.login(password, timeout)
    return {"logged_in": link.contact["adv_name"]}
