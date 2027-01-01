"""What the command modules share: the contexts and the @command decorator."""
import inspect
import functools

from meshcore import MeshCore

from ..helpers.errors import CmdError, ERR_USAGE
from ..backend_companion import contacts_of
from ..backend_companion import resolve_contact
from ..backend_mesh import MeshLink
from ..backend_serial import SerialLink
from .. import kernel

kernel.add_context(MeshCore, "Companion")
kernel.add_context(MeshLink, "Repeater, room and sensor")
kernel.add_context(SerialLink, "Serial repeater, room and sensor")

def command(fn = None, *, name=None, on=None, everywhere=False, session=False, shorts={}, fallback=False, applyToContacts=False, key_size=None, complete=None, conn_param=None, available=None, contact_types=None):
    """ Decorator to register a comand """
    def register(fn):
        if applyToContacts:
            # the command takes (mc, contact, ...): it is registered for a MeshLink (contact is the link's)
            # and for a MeshCore (contact is looked up by the name given as first parameter)
            cmd_name = name or fn.__name__
            sig = inspect.signature(fn)
            extra = list(sig.parameters.values())[2:]
            types = None if contact_types is None else frozenset(
                getattr(t, "value", t) for t in (
                    contact_types if isinstance(contact_types, (tuple, list, set, frozenset))
                    else (contact_types,)
                )
            )

            def matches(target):
                if isinstance(target, MeshLink):
                    return target.contact.get("type") in types
                contacts = target.contacts
                return not contacts or any(c.get("type") in types for c in contacts.values())

            def check_contact(contact):
                contact_type = contact.get("type") if isinstance(contact, dict) else None
                if types is not None and contact_type is not None and contact_type not in types:
                    raise CmdError(f"{cmd_name} is not available for this contact type", ERR_USAGE)

            @functools.wraps(fn)
            async def on_link(link, *args, **kwargs):
                check_contact(link.contact)
                return await fn(link.mc, link.contact, *args, **kwargs)
            on_link.__signature__ = sig.replace(parameters=[inspect.Parameter("link", inspect.Parameter.POSITIONAL_OR_KEYWORD)] + extra)
            on_link.contact_types = types
            meshlink_name = cmd_name.removeprefix("contact_")
            link_available = available
            if types is not None:
                link_available = lambda target: matches(target) and (available is None or available(target))
            kernel.register(on_link, name=meshlink_name, on=MeshLink, session=session, shorts=shorts,
                fallback=fallback, complete=complete, 
                available=link_available)

            @functools.wraps(fn)
            async def on_mc(mc, node, *args, **kwargs):
                contact = await resolve_contact(mc, node, key_size)
                check_contact(contact)
                return await fn(mc, contact, *args, **kwargs)
            on_mc.__signature__ = sig.replace(parameters=[inspect.Parameter("mc", inspect.Parameter.POSITIONAL_OR_KEYWORD), inspect.Parameter("node", inspect.Parameter.POSITIONAL_OR_KEYWORD)] + extra)
            on_mc.contact_types = types
            node_complete = (complete or {}).get("node")
            if node_complete is None and types is not None:
                node_complete = lambda ctx: contacts_of(ctx.target, types, ctx.text)
            kernel.register(on_mc, name=cmd_name, on=MeshCore, session=session, shorts=shorts, fallback=fallback,
                    complete={"node": node_complete or (lambda ctx: contacts_of(ctx.target, text=ctx.text)),
                              **(complete or {})},
                    available=(lambda target: matches(target) and (available is None or available(target)))
                    if types is not None else available)
            return fn

        return kernel.register(fn, name=name, on=on, everywhere=everywhere, session=session, shorts=shorts, fallback=fallback, complete=complete, conn_param=conn_param, available=available)
    return register(fn) if fn else register