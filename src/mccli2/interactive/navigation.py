"""Where the person is (root, connection, chat), and `to`, which moves there."""
from dataclasses import dataclass

from meshcore import MeshCore

from .. import kernel
from ..backend_companion import contacts_of, channels_of, resolve_contact, get_channel_by_name, CONTACT_TYPES
from ..helpers import completion
from ..helpers.errors import CmdError, ERR_NO_CONNECTION, ERR_USAGE

REPEATER = next(t for t, n in CONTACT_TYPES.items() if n == "repeater")

@dataclass
class Here:
    """Where the person is: the root, a connection, or a chat with a peer of it."""
    sess: object
    conn: str = None
    peer: str = None     # contact or channel chatted with
    send: dict = None    # the command that sends to the peer, without its text

    def move(self, conn, peer=None, send=None):
        self.conn, self.peer, self.send = conn, peer, send

    def up(self):
        """One level up, as a new Here."""
        return Here(self.sess, self.conn if self.peer else None)

async def find_peer(sess, conn, name):
    """(name, command that sends to it) of the contact or channel `name` of companion `conn`; None if there is
    nobody to talk to (not a companion, no such name, or a repeater)."""
    mc, lock = sess.get(conn)
    if not name or not isinstance(mc, MeshCore):   # (an unused channel slot has no name)
        return None
    async with lock:
        try:
            contact = await resolve_contact(mc, name)
            if contact.get("type") == REPEATER:
                return None
            return contact["adv_name"], {"cmd": "msg", "node": contact["public_key"]}
        except CmdError:   # not a contact, maybe a channel
            try:
                channel = await get_channel_by_name(mc, name)
            except CmdError:
                return None
            return name, {"cmd": "chan", "chan": str(channel["channel_idx"])}

def split_path(sess, path):
    """(connection, peer or None) of /connection[/peer]; both may hold slashes, the longest connection wins."""
    for conn in sorted(sess.connections, key=len, reverse=True):
        if path in (conn, conn + "/"):
            return conn, None
        if path.startswith(conn + "/"):
            return conn, path[len(conn) + 1:]
    raise CmdError(f"No connection {path!r}", ERR_NO_CONNECTION)

def absolute(here, path):
    """The /connection[/peer] form of a path that starts with . or .."""
    head, _, rest = path.partition("/")
    level = here.up() if head == ".." else here
    return "/" + "/".join(filter(None, [level.conn, level.peer, rest]))

async def go(here, name):
    """What `to name` does, from `here`."""
    sess = here.sess
    if name.split("/")[0] in (".", ".."):
        name = absolute(here, name)
    if name == "/":
        conn, peer = None, None
    elif name.startswith("/"):
        conn, peer = split_path(sess, name[1:])
    elif here.conn is None:   # nobody to talk to: a name can only be a connection
        if name not in sess.connections:
            raise CmdError(f"No connection {name!r}", ERR_NO_CONNECTION)
        conn, peer = name, None
    else:                     # on a connection, a name is someone to talk to
        conn, peer = here.conn, name
    send = None
    if peer is not None:
        found = await find_peer(sess, conn, peer)
        if found is None:
            hint = f": to /{peer}" if peer in sess.connections else ""
            raise CmdError(f"nobody called {peer!r} to talk to on {conn}{hint}", ERR_USAGE)
        peer, send = found
    here.move(conn, peer, send)
    return {"current": conn, "chat": peer} if peer else {"current": conn}

def peers(here, conn):
    """Who can be talked to on connection `conn`, as (name, kind); nobody if it is not a companion."""
    mc = here.sess.get(conn)[0]
    if not isinstance(mc, MeshCore):
        return []
    return contacts_of(mc, [t for t in CONTACT_TYPES if t != REPEATER]) + channels_of(mc)

def destinations(here, text=""):
    """Completion of `to`: who can be talked to on the current companion, then the connections.
    The ../ forms are aliases: proposed only to who starts typing them.
    Once /connection/ is typed, who can be talked to there."""
    for conn in sorted(here.sess.connections, key=len, reverse=True):   # as split_path reads it
        if text.startswith(f"/{conn}/"):
            return [(f"/{conn}/{name}", kind) for name, kind in peers(here, conn)]
    res = []
    for name, kind in peers(here, here.conn) if here.conn else ():
        res.append(completion.Candidate(name, kind, (("../" + name, kind),) if here.peer else ()))
    for n, (c, _) in here.sess.connections.items():
        kind = type(c).__name__
        if here.conn is None:   # at the root, a bare name is a connection
            res.append(completion.Candidate(n, kind, ((f"/{n}", kind),)))
        else:
            res.append(completion.Candidate(f"/{n}", kind, () if here.peer else ((f"../{n}", kind),)))
    return res + [("..", "back"), ("/", "root")]

def register(here=None):
    """Adds the commands of the interactive mode, moving `here` (None: only to document them)."""
    async def to(sess, name):
        """Go to a connection, or talk to a contact or a channel of a companion.

        name: contact or channel of the current companion; /connection, /connection/contact, .. to go back one level, ../name for a neighbour, / for the root (at the root, the / of a connection is not needed)
        """
        return await go(here, name)
    to.interactive = True
    kernel.register(to, session=True, everywhere=True, complete={"name": lambda ctx: destinations(here, ctx.text)})