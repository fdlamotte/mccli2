"""What the command modules share: the contexts, the @command decorator and what they share about companions."""
import inspect
import functools

from meshcore import MeshCore

from ..helpers.errors import CmdError
from ..backend_companion import contacts_of, connectables_of
from ..backend_mesh import MeshLink
from ..backend_serial import SerialLink
from .. import kernel

kernel.add_context(MeshCore, "Companion")
kernel.add_context(MeshLink, "Repeater, room and sensor")
kernel.add_context(SerialLink, "Serial repeater, room and sensor")

def companions(session):
    """The names of the companion connections."""
    return [n for n, (c, _) in session.connections.items() if isinstance(c, MeshCore)]

def default_gateway(session):
    """The companion connection a node is reached through when none is given: the current one (or the one
    the current node was reached through), else the only companion there is."""
    current = session.connections.get(session.current)
    if current and isinstance(current[0], MeshCore):
        return session.current
    if current and isinstance(current[0], MeshLink):
        return current[0].gateway
    found = companions(session)
    return found[0] if len(found) == 1 else None

def gateways_for(session, name):
    """The companion connections that know a connectable node called `name` (no I/O), the default gateway first."""
    default = default_gateway(session)
    known = [n for n in companions(session)
             if any(cn == name for cn, _ in connectables_of(session.connections[n][0]))]
    return sorted(known, key=lambda n: n != default)

def complete_contact(ctx):
    return contacts_of(ctx.target)

def command(fn = None, *, name=None, on=None, everywhere=False, session=False, shorts={}, fallback=False, applyToContacts=False, complete=None):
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

            @functools.wraps(fn)
            async def on_mc(mc, node, *args, **kwargs):
                await mc.ensure_contacts()
                contact = mc.get_contact_by_name(node)
                if contact is None:
                    raise CmdError(f"Unknown contact {node}")
                return await fn(mc, contact, *args, **kwargs)
            on_mc.__signature__ = sig.replace(parameters=[inspect.Parameter("mc", inspect.Parameter.POSITIONAL_OR_KEYWORD), inspect.Parameter("node", inspect.Parameter.POSITIONAL_OR_KEYWORD)] + extra)
            kernel.register(on_mc, name=cmd_name, on=MeshCore, session=session, shorts=shorts, fallback=fallback,
                    complete={"node": complete_contact, **(complete or {})})
            return fn

        return kernel.register(fn, name=name, on=on, everywhere=everywhere, session=session, shorts=shorts, fallback=fallback, complete=complete)
    return register(fn) if fn else register