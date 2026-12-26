import inspect
import shlex
from dataclasses import dataclass

from prompt_toolkit import PromptSession
from prompt_toolkit.application import in_terminal
from prompt_toolkit.shortcuts import radiolist_dialog
from prompt_toolkit.patch_stdout import patch_stdout
from meshcore import MeshCore

from . import kernel
from .backend_companion import contacts_of, channels_of, resolve_contact, get_channel_by_name, CONTACT_TYPES
from .helpers import completion
from .helpers.errors import CmdError, ERR_NO_CONNECTION, ERR_USAGE
from .helpers.introspect import user_params, usage
from .helpers.line_parser import parse_line, split_word, after_first_word
from .helpers.mesh_completer import MeshCompleter
from .helpers import output_formatter

PREFIXES = ("./", "../")   # here, one level up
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

def destinations(here):
    """Completion of `to`: who can be talked to on the current companion, then the connections.
    The ../ forms are aliases: proposed only to who starts typing them."""
    res = []
    if here.conn and isinstance(here.sess.get(here.conn)[0], MeshCore):
        mc = here.sess.get(here.conn)[0]
        for name, kind in contacts_of(mc, [t for t in CONTACT_TYPES if t != REPEATER]) + channels_of(mc):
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
    kernel.register(to, session=True, everywhere=True, complete={"name": lambda ctx: destinations(here)})

# 3. one reading of ./ and ../ for execution and completion
def resolve(here, word):
    """(level, name, on_peer) of the first word of a command: where it runs, its name without ./ or ../,
    and whether it is a command on the peer of the chat."""
    prefix = next((p for p in PREFIXES if word.startswith(p)), "")
    name = word[len(prefix):]
    if name.startswith(PREFIXES):
        raise ValueError(f"there is only one level of ./ or ../: {word}")
    if not prefix or name == "to":   # `to` is the same whatever its prefix
        return here, name, False
    if prefix == "../":
        return here.up(), name, False
    return here, name, here.peer is not None

def peer_commands(here):
    """What ./name can stand for in a chat: {name: command}, contact_name if there is one, else name,
    provided it acts on a contact (its first parameter is `node`)."""
    if "node" not in here.send:   # a channel
        return {}
    on = here.sess.context(here.conn)
    res = {}
    for name in {n.removeprefix("contact_") for o, n in kernel.COMMANDS if o == on}:
        command = here.sess.find_command(here.conn, "contact_" + name) or here.sess.find_command(here.conn, name)
        params = user_params(command)
        if params and params[0].name == "node":
            res[name] = command
    return res

def unprefix(here, text, words):
    """(level, text, words) of a command: where it runs, and the command without its ./ or ../."""
    head = words[0]
    level, name, on_peer = resolve(here, head)
    if on_peer:
        command = peer_commands(here).get(name)
        if command is None:
            raise ValueError(f"not a command of {here.peer}: {head}")
        return level, text, [command.name, here.send["node"], *words[1:]]
    if head.startswith("./") and here.sess.find_command(level.conn, name) is None:   # a typo is not to be sent to the node
        raise ValueError(f"not a command here: {head}")
    return level, text.replace(head, name, 1), [name, *words[1:]]

def candidates(here, text):
    """completion.candidates, from where the person is."""
    prefix = next((p for p in PREFIXES if text.startswith(p)), "")
    if here.peer and not prefix and not text.startswith("/"):   # a message
        return
    first, space, _ = text.partition(" ")
    try:
        level, _, on_peer = resolve(here, first)
    except ValueError:
        return
    rest = text[len(prefix):]
    if on_peer:
        if not space:
            commands = peer_commands(here) | {"to": kernel.COMMANDS[(None, "to")]}
            for name, command in sorted(commands.items()):
                if name.startswith(rest):
                    yield completion.Candidate(name, usage(command)), 0, prefix + name
        return
    for c, start, insert in completion.candidates(here.sess, rest, level.conn):
        yield c, start + len(prefix), insert

def process(here, line):
    sess = here.sess

    def cast_value(p, val):
        if p and isinstance(p.default, bool):
            return val if isinstance(val, bool) else val.lower() in ("true", "1", "yes", "on")
        return type(p.default)(val) if p and isinstance(p.default, (int, float)) else val

    def make_opts(cmd, args):
        opts = {}
        signature = dict(inspect.signature(cmd).parameters)
        pos_args = []

        def default_when_empty(p):
            return True if (p and isinstance(p.default, bool)) else ""

        for a in args:
            if a.startswith("--"):
                if "=" in a:
                    n, val = a[2:].split("=", 1)
                else:
                    n = a[2:]
                    val = default_when_empty(signature.get(n))
                opts[n] = cast_value(signature.get(n), val)
            elif a.startswith("-") and len(a) > 1:
                n = cmd.shorts.get(a[1], a[1])
                val = a[2:] if len(a) > 2 else default_when_empty(signature.get(n))
                opts[n] = cast_value(signature.get(n), val)
            else:
                pos_args.append(a)

        return pos_args, opts

    def make_params(cmd, args, opts, conn):
        params = {}
        if cmd.on:
            params["conn"] = conn

        remain = list(args)
        for p in user_params(cmd):   # each word goes to the next parameter no option has filled
            if remain and p.name not in opts:
                params[p.name] = cast_value(p, remain.pop(0))
        if remain:   # for the command that asks for them, with a keyword-only `remain` parameter
            if "remain" not in inspect.signature(cmd).parameters:
                raise ValueError(f"unexpected arguments: {' '.join(remain)}")
            params["remain"] = remain
        return params
    
    def parse_cmd(name, command, words, node, conn):
        cmd = {"cmd": name}
        args, opts = make_opts(command, words[1:])
        params = make_params(command, args, opts, conn)
        cmd = cmd | params | opts
        if node and command.on:   # /node/command
            cmd["conn"] = node
        if name == "help" and conn and not cmd.get("of"):   # about where it is typed
            cmd["of"] = conn
        return cmd | {"source": cmd.get("conn") or "-"}   # the result says where it comes from: the connection, "-" for the session's own commands

    async def execute(sess, tag, cmd, quiet=False):
        for res in kernel.flat(await kernel.run(sess, cmd)):   # none if sent to the sink of the command
            if quiet and not kernel.error_code(res):   # a message sent: the line typed is there to show it
                continue
            sess.emit_result({**res, "source": res.get("source", tag)})

    def parse_step(text, words):
        level, text, words = unprefix(here, text, words)
        root, node, name = split_word(words[0])
        conn = node or level.conn
        if node and node not in sess.connections:
            raise ValueError(f"No connection {node!r}")
        if node and name == "to":   # it is not a connection's command
            raise ValueError(f"to is not a command of a connection: /to /{node}/name")
        command = sess.find_command(None if root else conn, name)
        if command is not None:
            try:
                return parse_cmd(name, command, words, node, conn)
            except ValueError as e:   # a command of ours, badly written: never sent to the node
                raise ValueError(f"bad parameters for {name}: {e}")
        # not one of ours: the node's CLI may know it, and gets the text as it was typed (without the /node/ of the word)
        fallback_cmd = None if root else sess.fallback_cmd(conn)
        if fallback_cmd is None:
            raise ValueError(f"bad command: {text}")
        sent = f"{name} {after_first_word(text)}".strip() if node else text
        return {"cmd": fallback_cmd.name, "args": [sent], "conn": conn, "source": conn}

    if here.peer and not line.startswith(("/",) + PREFIXES):
        text = line[1:] if line.startswith(" ") else line
        sess.spawn(execute(sess, here.conn, {**here.send, "conn": here.conn, "text": text}, quiet=True))
        return

    try:
        steps, out = parse_line(line)
        steps = [[parse_step(*cmd) for cmd in step] for step in steps]
    except ValueError as e:
        print(e)
        return
    tag = steps[0][0]["source"]   # for what comes without one, an error of the sink for instance
    if out:
        out = {**out, "source": tag}
    cmd = {"seq": [{"par": step} for step in steps]}
    if out:
        cmd["out"] = out
    sess.spawn(execute(sess, tag, cmd))

async def select(title, text, values):
    """Asks to choose among (value, label), as meshcore-cli -S does; None if the person gives up."""
    async with in_terminal():   # the terminal is lent by the prompt, which is waiting for a line
        return await radiolist_dialog(title=title, text=text, values=values).run_async()

async def startup(here, devices):
    """Async startup tasks."""
    sess = here.sess
    if sess.startup_scan:
        sess.emit_result(await kernel.run(sess, {"cmd": "scan"}))
    for d in devices:
        process(here, f"/connect {shlex.quote(d)}")   # a device name may hold spaces or operators

def process_event(res):
    output_formatter.display_formatted(res)

def prompt(here):
    return f"{here.conn}/{here.peer}) " if here.peer else f"{here.conn or '-'}> "

async def begin(sess, devices=[]):
    here = Here(sess)
    register(here)
    sess.on_connected = here.move
    sess.sync_on_connect = True
    sess.preload_contacts = True
    sess.auto_update_contacts = True
    sess.display_result = output_formatter.display_formatted
    sess.display = process_event
    sess.select = select
    p_sess = PromptSession(completer=MeshCompleter(here, candidates))
    with patch_stdout(raw=True):
        sess.spawn(startup(here, devices))

        while True:
            try:
                line = await p_sess.prompt_async(lambda: prompt(here))
            except EOFError:        # ^D leaves the chat, then the program
                if not here.peer:
                    break
                here.move(here.conn)
                continue
            except KeyboardInterrupt:
                break
            if not line.strip():
                continue
            else:
                process(here, line)