"""Commands on a contact: on a companion (given the contact's name) or on a node connection (the node itself)."""
from ..backend_mesh import MeshLink
from .base import command

@command(applyToContacts=True, key_size=6)
async def msg(mc, contact, text):
    """Send a message.

    node: contact name (companion only)
    text: message
    """
    return await mc.commands.send_msg(contact, text)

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
    password = "" if password is None else str(password)   # a json caller may give digits as a number
    if nowait:
        dropped = await link.send_login(password)
        return {"login": "sent", "node": link.contact["adv_name"], **({"dropped": dropped} if dropped else {})}
    await link.login(password, timeout)
    return {"logged_in": link.contact["adv_name"]}
