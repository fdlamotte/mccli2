"""What the command modules share: the contexts and the @command decorator."""
import inspect
import functools

from meshcore import MeshCore

from ..helpers.errors import CmdError, ERR_USAGE
from ..backend_companion import contacts_of, get_channels
from ..backend_companion import resolve_contact
from ..backend_mesh import MeshLink
from ..backend_serial import SerialLink
from .. import kernel

kernel.add_context(MeshCore, "Companion")
kernel.add_context(MeshLink, "Repeater, room and sensor")
kernel.add_context(SerialLink, "Serial repeater, room and sensor")

async def _resolve_channel(mc, channel):
    if channel is None:
        return None
    value = str(channel)
    channels = await get_channels(mc)
    found = next((c for c in channels if c["channel_name"] and
                  (str(c["channel_idx"]) == value or c["channel_name"].lower() == value.lower())), None)
    if found is None:
        raise CmdError(f"Channel {channel} not found", ERR_USAGE)
    return found

def command(fn = None, *, name=None, on=None, everywhere=False, session=False, shorts={}, fallback=False,
            applyToContacts=False, applyToChannels=False, key_size=None, complete=None, conn_param=None, available=None, contact_types=None, interactive=False, locked=True, job=True, shown=(), ends_with_conn=False):
    """ Decorator to register a comand """
    def register(fn):
        fn.interactive = interactive
        if applyToContacts:
            # the command takes (mc, contact, ...): it is registered for a MeshLink (contact is the link's)
            # and for a MeshCore (contact is looked up by the name given as first parameter)
            cmd_name = name or fn.__name__
            sig = inspect.signature(fn)
            params = list(sig.parameters.values())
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
                available=link_available, interactive=interactive)

            if session:
                @functools.wraps(fn)
                async def on_mc(mc, session_arg, node, *args, **kwargs):
                    contact = await resolve_contact(mc, node, key_size)
                    check_contact(contact)
                    return await fn(mc, contact, session_arg, *args, **kwargs)
                wrapper_params = [sig.parameters["mc"], params[2],
                                  inspect.Parameter("node", inspect.Parameter.POSITIONAL_OR_KEYWORD)] + list(sig.parameters.values())[3:]
            else:
                @functools.wraps(fn)
                async def on_mc(mc, node, *args, **kwargs):
                    contact = await resolve_contact(mc, node, key_size)
                    check_contact(contact)
                    return await fn(mc, contact, *args, **kwargs)
                wrapper_params = [sig.parameters["mc"],
                                  inspect.Parameter("node", inspect.Parameter.POSITIONAL_OR_KEYWORD)] + extra
            on_mc.__signature__ = sig.replace(parameters=wrapper_params)
            on_mc.contact_types = types
            node_complete = (complete or {}).get("node")
            if node_complete is None and types is not None:
                node_complete = lambda ctx: contacts_of(ctx.target, types, ctx.text)
            kernel.register(on_mc, name=cmd_name, on=MeshCore, session=session, shorts=shorts, fallback=fallback,
                    complete={"node": node_complete or (lambda ctx: contacts_of(ctx.target, text=ctx.text)),
                              **(complete or {})},
                    available=(lambda target: matches(target) and (available is None or available(target)))
                    if types is not None else available, interactive=interactive)
            return fn

        if applyToChannels:
            cmd_name = name or fn.__name__
            sig = inspect.signature(fn)
            params = list(sig.parameters.values())
            channel_param = params[1]
            channel_complete = (complete or {}).get(channel_param.name)
            if channel_complete is None:
                channel_complete = lambda ctx: [(c["channel_name"], f"channel {c['channel_idx']}")
                                                 for c in getattr(ctx.target, "channels", [])
                                                 if c["channel_name"]]

            if session:
                @functools.wraps(fn)
                async def on_mc(mc, session_arg, channel=None, *args, **kwargs):
                    channel = await _resolve_channel(mc, channel)
                    return await fn(mc, channel, session_arg, *args, **kwargs)
                wrapper_params = [sig.parameters["mc"], params[2], channel_param] + params[3:]
            else:
                @functools.wraps(fn)
                async def on_mc(mc, channel=None, *args, **kwargs):
                    channel = await _resolve_channel(mc, channel)
                    return await fn(mc, channel, *args, **kwargs)
                wrapper_params = [sig.parameters["mc"], channel_param] + params[2:]
            on_mc.__signature__ = sig.replace(parameters=wrapper_params)
            kernel.register(on_mc, name=cmd_name, on=MeshCore, session=session, shorts=shorts, fallback=fallback, complete={channel_param.name: channel_complete, **(complete or {})}, available=available, interactive=interactive)
            return fn

        return kernel.register(fn, name=name, on=on, everywhere=everywhere, session=session, shorts=shorts, fallback=fallback, complete=complete, conn_param=conn_param, available=available, interactive=interactive, locked=locked, job=job, shown=shown, ends_with_conn=ends_with_conn)
    return register(fn) if fn else register