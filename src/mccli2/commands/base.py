"""What the command modules share: the contexts, the @command decorator and the completion providers."""
import inspect
import functools

from meshcore.packets import AdvType
from meshcore import MeshCore

from ..helpers.errors import CmdError
from ..backend_mesh import MeshLink
from ..backend_serial import SerialLink, scan as scan_serial_ports
from .. import kernel

kernel.add_context(MeshCore, "Companion")
kernel.add_context(MeshLink, "Repeater, room and sensor")
kernel.add_context(SerialLink, "Serial repeater, room and sensor")

CONNECTABLE = (AdvType.REPEATER.value, AdvType.ROOM.value, AdvType.SENSOR.value)
CONTACT_TYPES = {1: "client", 2: "repeater", 3: "room", 4: "sensor"}

def contact_names(ctx, types=None):
    return [(c["adv_name"], CONTACT_TYPES.get(c.get("type"), "")) for c in ctx.target.contacts.values()
            if c.get("adv_name") and (types is None or c.get("type") in types)]

def connectable_names(ctx):
    return contact_names(ctx, CONNECTABLE)

def connect_targets(ctx):
    """What connect completes: what the last scan found, and the serial ports (a local listing,
    quick enough to be made at each completion), by short name or by device."""
    ports = scan_serial_ports()
    return ctx.sess.scanned_devices() + [(n, p["description"]) for n, p in ports.items()] + [(p["address"], n) for n, p in ports.items()]

def companion_names(ctx):
    """Connections to a companion, the gateways to reach a node through."""
    return [(n, "companion") for n, (c, _) in ctx.sess.connections.items() if isinstance(c, MeshCore)]

def connection_names(ctx):
    return [(n, type(c).__name__) for n, (c, _) in ctx.sess.connections.items()] + [("/", "no connection")]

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
            command(on_link, name=cmd_name, on=MeshLink, session=session, shorts=shorts, fallback=fallback, complete=complete)

            @functools.wraps(fn)
            async def on_mc(mc, node, *args, **kwargs):
                await mc.ensure_contacts()
                contact = mc.get_contact_by_name(node)
                if contact is None:
                    raise CmdError(f"Unknown contact {node}")
                return await fn(mc, contact, *args, **kwargs)
            on_mc.__signature__ = sig.replace(parameters=[inspect.Parameter("mc", inspect.Parameter.POSITIONAL_OR_KEYWORD), inspect.Parameter("node", inspect.Parameter.POSITIONAL_OR_KEYWORD)] + extra)
            command(on_mc, name=cmd_name, on=MeshCore, session=session, shorts=shorts, fallback=fallback,
                    complete={"node": contact_names, **(complete or {})})
            return fn

        return kernel.register(fn, name=name, on=on, everywhere=everywhere, session=session, shorts=shorts, fallback=fallback, complete=complete)
    return register(fn) if fn else register