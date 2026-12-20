"""What the command modules share: the contexts, the @command decorator and the completion providers."""
import inspect
import functools

from meshcore.packets import AdvType
from meshcore import MeshCore

from ..helpers.errors import CmdError
from ..targets import KINDS
from ..backend_mesh import MeshLink
from ..backend_serial import SerialLink, scan as scan_serial_ports
from .. import kernel

kernel.add_context(MeshCore, "Companion")
kernel.add_context(MeshLink, "Repeater, room and sensor")
kernel.add_context(SerialLink, "Serial repeater, room and sensor")

CONNECTABLE = (AdvType.REPEATER.value, AdvType.ROOM.value, AdvType.SENSOR.value)
CONTACT_TYPES = {1: "client", 2: "repeater", 3: "room", 4: "sensor"}

def contacts_of(mc, types=None):
    """The contacts of a companion (no I/O: the ones it has loaded), as (name, kind of node)."""
    return [(c["adv_name"], CONTACT_TYPES.get(c.get("type"), "")) for c in mc.contacts.values()
            if c.get("adv_name") and (types is None or c.get("type") in types)]

def contact_names(ctx, types=None):
    return contacts_of(ctx.target, types)

def connectable_names(ctx):
    return contact_names(ctx, CONNECTABLE)

def default_gateway(session):
    """The companion connection a node is reached through when none is given: the current one (or the one
    the current node was reached through), else the only companion there is."""
    current = session.connections.get(session.current)
    if current and isinstance(current[0], MeshCore):
        return session.current
    if current and isinstance(current[0], MeshLink):
        return current[0].gateway
    companions = [n for n, (c, _) in session.connections.items() if isinstance(c, MeshCore)]
    return companions[0] if len(companions) == 1 else None

def gateways_for(sess, name):
    """The companion connections that know a connectable node called `name` (no I/O: the contacts they have
    loaded), the default gateway first."""
    default = default_gateway(sess)
    known = [n for n, (c, _) in sess.connections.items()
             if isinstance(c, MeshCore) and any(cn == name for cn, _ in contacts_of(c, CONNECTABLE))]
    return sorted(known, key=lambda n: n != default)

def mesh_targets(sess, gateway=None):
    """The nodes a companion knows that can be connected (no I/O), as (name, hint): the ones of `gateway`, else
    the ones of every companion, the default gateway's first."""
    if gateway is not None:
        mc = sess.connections.get(gateway, (None,))[0]
        return contacts_of(mc, CONNECTABLE) if isinstance(mc, MeshCore) else []
    default = default_gateway(sess)
    gateways = sorted((n for n, (c, _) in sess.connections.items() if isinstance(c, MeshCore)), key=lambda n: n != default)
    return [(name, f"mesh {kind} via {gw}") for gw in gateways for name, kind in contacts_of(sess.connections[gw][0], CONNECTABLE)]

def serial_targets(sess):
    """The serial ports, by short name (a local listing, quick enough to be made at each completion)."""
    return [(n, p["description"], ((p["address"], n),)) for n, p in scan_serial_ports().items()]

def connect_kinds(ctx):
    return [(k, "connection kind") for k in KINDS]

def connect_targets(ctx):
    """What connect completes"""
    sess, opts = ctx.sess, ctx.opts
    kinds = [k for k in KINDS if opts.get("kind") in (None, "", k)]
    via = opts.get("via") or None
    if via or "password" in opts:
        return mesh_targets(sess, via or default_gateway(sess)) if "mesh" in kinds else []
    if "repeater" in opts or "baud" in opts:
        kinds = [k for k in kinds if k == "serial"]
    found = []
    for k in kinds:
        if k == "serial":
            found += serial_targets(sess)
        elif k == "mesh":
            found += mesh_targets(sess)
        else:
            found += sess.scanned_devices(k)
    return found

def companion_names(ctx):
    """Connections to a companion, the gateways to reach a node through."""
    return [(n, "companion") for n, (c, _) in ctx.sess.connections.items() if isinstance(c, MeshCore)]

def via_names(ctx):
    """The companions to reach a node through. Once the node is typed, only the ones that know it (all of them if
    none does: what is typed may be no node of the mesh)."""
    companions = companion_names(ctx)
    if ctx.args:
        known = gateways_for(ctx.sess, ctx.args[0].removeprefix("mesh:"))
        if known:
            return [c for c in companions if c[0] in known]
    return companions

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