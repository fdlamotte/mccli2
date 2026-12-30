"""The prompt: a jq script (see formatter for its colors and `clean`) applied to what there is to tell
about where the person is."""
from meshcore import MeshCore

from ..backend_companion import scope_of, CONTACT_TYPES
from ..backend_mesh import MeshLink
from ..helpers.json_tools import jsonable
from . import unread
from .formatter import jq_formatter, printable

# what a prompt script can use besides the colors of the formatters
HELPERS = r'''def route: if .path then "|\(.path)" else "" end;
def scoped: if .scope then "|\(.scope)" else "" end;
def waiting: if .unread > 0 then "(\(.unread))" else "" end;
def tint($kind):
    if $kind == "channel" then green elif $kind == "repeater" then magenta elif $kind == "room" then cyan
    elif $kind == "sensor" then yellow else blue end | bold;
def colored(f): .kind as $kind | f | tint($kind);
'''

# colored as meshcore-cli in classic mode: "/>" at the root, "link|path>", "companion>", "companion/peer|path|scope>"
DEFAULT = r'''if .conn == null then "/>" | bgray
elif .type == "link" then colored(.conn + route + ">")   # not under its companion: `to` takes it as /conn
else (.companion + waiting | bgray)
    + if .target then ("/" | bgray) + colored(.target + route + scoped + ">") else ">" | bgray end
end + " "'''

def path_of(contact):
    """The path of a contact (first byte of each hop, "0" if direct); None when flooding."""
    length = contact.get("out_path_len", -1) if contact else -1
    if length < 0:
        return None
    step = 2 * (contact.get("out_path_hash_mode", 0) + 1)
    return "".join(contact["out_path"][i * step:i * step + 2] for i in range(length)) or "0"

def data(here, directory=None):
    """What a prompt script is given. `directory`: where the messages of muted chats are kept.

    `companion` is the connection one goes through and `target` who is talked to, if anyone: the peer of a chat,
    or the repeater, room or sensor connected to. `kind`, `path` and `contact` are those of the target."""
    con = here.sess.connections.get(here.conn, (None,))[0]
    res = {"conn": here.conn, "type": None, "device": None, "gateway": None, "peer": here.peer,
           "chat": None, "path": None, "scope": None, "unread": 0, "total_unread": 0,
           "companion": here.conn, "target": here.peer, "kind": None, "contact": None, "channel": None}
    contact, companion = None, None
    if isinstance(con, MeshCore):
        res["type"], companion = "companion", con
        res["device"] = (getattr(con, "self_info", None) or {}).get("name")
        if here.peer and here.send:
            res["chat"] = "contact" if "node" in here.send else "channel"
            contact = con.contacts.get(here.send.get("node"))
            res["scope"] = scope_of(con, "current_scope") or None   # the one in force, if not the default of the device
            if res["chat"] == "channel":
                res["kind"] = "channel"
                res["channel"] = next(({k: v for k, v in c.items() if k != "channel_secret"}   # a prompt is seen
                                       for c in getattr(con, "channels", []) if str(c["channel_idx"]) == here.send["chan"]), None)
    elif isinstance(con, MeshLink):
        contact, companion = con.mc.get_contact_by_key_prefix(con.prefix) or con.contact, con.mc
        res |= {"type": "link", "device": contact.get("adv_name"), "gateway": con.gateway,
                "companion": con.gateway, "target": here.conn}
    elif con is not None:
        res["type"] = "serial"
    if contact:
        res["contact"] = jsonable(contact)
        res["kind"] = CONTACT_TYPES.get(contact.get("type"))
    res["path"] = path_of(contact)
    if directory:
        waiting = {c: sum(unread.waiting(directory, here, c).values())
                   for c, _ in here.sess.connections.values() if isinstance(c, MeshCore)}
        res["total_unread"] = sum(waiting.values())
        res["unread"] = waiting.get(companion, 0)
    return res

default = None   # DEFAULT, compiled when first needed

def compiled(script):
    """A function of the data for `script`; ValueError if it is not valid jq."""
    return jq_formatter(HELPERS + script)

def one_line(value):
    """`value` with no control character nor new line left in its strings."""
    if isinstance(value, dict):
        return {one_line(k): one_line(v) for k, v in value.items()}
    if isinstance(value, list):
        return [one_line(v) for v in value]
    return " ".join(printable(value).splitlines()) if isinstance(value, str) else value

def render(here, directory=None):
    """The text of the prompt. A script that fails must not take the prompt away: the default one is used."""
    global default
    # names are chosen by other people: no control characters, and no new line, unless the script adds them
    values = one_line(data(here, directory))
    custom = getattr(here.sess, "prompt", None)
    if custom:
        try:
            return custom[1](values)
        except Exception:
            pass
    default = default or compiled(DEFAULT)
    return default(values)
