"""Where the person is (root, connection, chat), and `to`, which moves there."""
import contextlib
from dataclasses import dataclass

from meshcore import MeshCore, EventType

from . import prompt
from ..backend_companion import contacts_of, channels_of, resolve_contact, get_channels, set_flood_scope, scope_of, contact_scope_of, CONTACT_TYPES
from ..helpers import completion
from .formatter import printable
from ..helpers.errors import CmdError, ERR_NO_CONNECTION, ERR_USAGE, ERR_DEVICE

ERR_UNSUPPORTED = 1   # error code of the companion for a command it does not know
REPEATER = next(t for t, n in CONTACT_TYPES.items() if n == "repeater")

here = None

@dataclass
class Here:
    """Where the person is: the root, a connection, or a chat with a peer of it."""
    sess: object
    conn: str = None
    peer: str = None     # contact or channel chatted with
    send: dict = None    # the command that sends to the peer, without its text
    moving: bool = False   # a `to` is not done yet: where the next line would go is not known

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
    if mc.contacts and hasattr(mc, "channels"):   # nothing to ask the radio: do not wait for a pending command
        lock = contextlib.nullcontext()
    async with lock:
        # a channel is set up by the user, a contact name is whatever a node advertises: the channel wins
        try:
            channels = await get_channels(mc)
        except CmdError:
            if name.startswith("#"):   # only a channel is called that: not to be taken for a contact
                raise
            channels = []   # unreadable just now: a contact can still be talked to
        named = [c for c in channels if c["channel_name"].lower() == name.lower()]
        if named:
            channel = next((c for c in named if c["channel_name"] == name), named[0])
            # with its key: the slot may be given to another channel while the chat lasts
            return channel["channel_name"], {"cmd": "chan", "chan": str(channel["channel_idx"]),
                                             "channel_key": channel.get("channel_secret")}
        try:
            contact = await resolve_contact(mc, name)
            if contact.get("type") == REPEATER:
                return None
            return contact["adv_name"], {"cmd": "msg", "node": contact["public_key"]}
        except CmdError:
            return None

def peer_scope(mc, send):
    """The scope of the channel or contact `send` sends to, None if it has none."""
    if send and send.get("cmd") == "msg":
        contact = mc.contacts.get(send["node"])
        return contact_scope_of(mc, contact) if contact else None
    channel = channel_of(mc, send)
    return channel.get("scope") if channel else None

def channel_of(mc, send):
    """The channel `send` sends to, None if it does not send to a channel."""
    if not send or send.get("cmd") != "chan":
        return None
    return next((c for c in getattr(mc, "channels", []) if str(c["channel_idx"]) == send["chan"]), None)

async def enter_scope(sess, conn, scope):
    """Puts companion `conn` in the scope of the channel or contact entered; with None (nothing scoped), back in the
    scope it was in before."""
    if conn not in sess.connections:
        return
    mc, lock = sess.get(conn)
    if not isinstance(mc, MeshCore) or getattr(mc, "no_scopes", None) is True:
        return
    current = scope_of(mc, "current_scope")
    if scope is None and current is None:   # nothing was set from here: nothing to undo
        return
    wanted = scope_of(mc, "base_scope", "") if scope is None else scope
    if wanted == current:
        return
    async with lock:
        res = await set_flood_scope(mc, wanted)
    if res is not None and res.type == EventType.ERROR and res.payload.get("error_code") == ERR_UNSUPPORTED:
        mc.no_scopes = True
        print(f"the firmware of {printable(conn)} has no scopes")
    elif res is None or res.type == EventType.ERROR:
        raise CmdError(f"could not set the scope of {conn}", ERR_DEVICE)

async def leave_scope(sess, conn):
    """enter_scope(None) for who is leaving: a failure is told, and does not keep them there."""
    try:
        await enter_scope(sess, conn, None)
    except Exception as e:
        print(printable(str(e)))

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
    if here.conn != conn:
        await leave_scope(sess, here.conn)
    if conn is not None:
        await enter_scope(sess, conn, peer_scope(sess.get(conn)[0], send))
    here.move(conn, peer, send)
    sess.show_kept()   # of the chat entered
    info = prompt.data(here)
    res = {"current": conn, "chat": peer} if peer else {"current": conn}
    res |= {k: info[k] for k in ("type", "kind", "device", "gateway", "scope") if info[k] is not None}
    if info["contact"]:
        res["path"] = info["path"]   # None: flood
    return res

def peers(here, conn, text=""):
    """Who can be talked to on connection `conn`, as Candidates; nobody if it is not a companion.
    `text` is what is typed of the peer (see contacts_of)."""
    mc = here.sess.get(conn)[0]
    if not isinstance(mc, MeshCore):
        return []
    found = contacts_of(mc, [t for t in CONTACT_TYPES if t != REPEATER], text) + channels_of(mc)
    return [completion.Candidate(*p) for p in found]

def destinations(here, text=""):
    """Completion of `to`: who can be talked to on the current companion, then the connections.
    The ../ forms are aliases: proposed only to who starts typing them.
    Once /connection/ is typed, who can be talked to there."""
    for conn in sorted(here.sess.connections, key=len, reverse=True):   # as split_path reads it
        base = f"/{conn}/"
        if text.startswith(base):
            return [completion.Candidate(base + p.text, p.meta, tuple((base + t, m) for t, m in p.aliases))
                    for p in peers(here, conn, text[len(base):])]
    res = []
    for p in peers(here, here.conn, text.removeprefix("../")) if here.conn else ():
        forms = ((p.text, p.meta), *p.aliases)
        up = tuple(("../" + t, m) for t, m in forms) if here.peer else ()
        res.append(completion.Candidate(p.text, p.meta, p.aliases + up))
    for n, (c, _) in here.sess.connections.items():
        kind = type(c).__name__
        if here.conn is None:   # at the root, a bare name is a connection
            res.append(completion.Candidate(n, kind, ((f"/{n}", kind),)))
        else:
            res.append(completion.Candidate(f"/{n}", kind, () if here.peer else ((f"../{n}", kind),)))
    return res + [("..", "back"), ("/", "root")]