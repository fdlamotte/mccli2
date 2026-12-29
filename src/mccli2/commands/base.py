"""What the command modules share: the contexts and the @command decorator."""
import inspect
import functools

from meshcore import MeshCore

from ..helpers.errors import CmdError
from ..backend_companion import contacts_of
from ..backend_companion import resolve_contact
from ..backend_mesh import MeshLink
from ..backend_serial import SerialLink
from .. import kernel

kernel.add_context(MeshCore, "Companion")
kernel.add_context(MeshLink, "Repeater, room and sensor")
kernel.add_context(SerialLink, "Serial repeater, room and sensor")

def command(fn = None, *, name=None, on=None, everywhere=False, session=False, shorts={}, fallback=False, applyToContacts=False, key_size=None, complete=None, conn_param=None):
    """ Decorator to register a comand """
    def register(fn):
        if applyToContacts:
            # the command takes (mc, contact, ...): it is registered for a MeshLink (contact is the link's)
            # and for a MeshCore (contact is looked up by the name given as first parameter)
            cmd_name = name or fn.__name__
            sig = inspect.signature(fn)
            extra = list(sig.parameters.values())[2:]

            @functools.wraps(fn)
            async def on_link(link, *args, **kwargs):
                return await fn(link.mc, link.contact, *args, **kwargs)
            on_link.__signature__ = sig.replace(parameters=[inspect.Parameter("link", inspect.Parameter.POSITIONAL_OR_KEYWORD)] + extra)
            kernel.register(on_link, name=cmd_name, on=MeshLink, session=session, shorts=shorts, fallback=fallback, complete=complete)
            if cmd_name.startswith("contact_"):   # the link is the contact: info for contact_info, as in a chat
                kernel.COMMANDS.setdefault((MeshLink, cmd_name.removeprefix("contact_")), on_link)

            @functools.wraps(fn)
            async def on_mc(mc, node, *args, **kwargs):
                contact = await resolve_contact(mc, node, key_size)
                return await fn(mc, contact, *args, **kwargs)
            on_mc.__signature__ = sig.replace(parameters=[inspect.Parameter("mc", inspect.Parameter.POSITIONAL_OR_KEYWORD), inspect.Parameter("node", inspect.Parameter.POSITIONAL_OR_KEYWORD)] + extra)
            kernel.register(on_mc, name=cmd_name, on=MeshCore, session=session, shorts=shorts, fallback=fallback,
                    complete={"node": lambda ctx: contacts_of(ctx.target, text=ctx.text), **(complete or {})})
            return fn

        return kernel.register(fn, name=name, on=on, everywhere=everywhere, session=session, shorts=shorts, fallback=fallback, complete=complete, conn_param=conn_param)
    return register(fn) if fn else register