"""A typed line: a message of the chat, or commands to run."""
import inspect
import re

from .. import kernel
from ..helpers import line_parser
from ..helpers.introspect import user_params
from ..helpers.line_parser import parse_line, split_word, after_first_word
from .formatter import printable

PREFIXES = ("./", "../")   # here, one level up
COMMAND_STARTS = ("/", "to ") + PREFIXES

SECRET_PARAMS = ("password", "pin")
# a line of a node's CLI that carries a secret
SECRET_LINE = re.compile(r"\s*(password|login|set\s+\S*(password|secret|prv\.key|pwd|pin)\S*)\s", re.I)

# one reading of ./ and ../ for execution and completion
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

def has_secret(words):
    """Whether the words of one command reach a secret: of a CLI line, or of a parameter of a registered command."""
    words = ["_" if set(w) & set(line_parser.WHITESPACE) else w for w in words]   # a quoted text is not a name
    words[0] = words[0].rpartition("/")[2]   # without /node/, ./ or ../
    if words[0].lower() in ("cmd", "cli"):   # what follows is the CLI line
        words = words[1:]
    if SECRET_LINE.match(" ".join(words) + " "):
        return True
    for (_, name), command in kernel.COMMANDS.items():   # of any context: the line is not resolved yet
        if words and name == words[0].lower():
            for i, p in enumerate(user_params(command)):
                if p.name in SECRET_PARAMS:
                    options = ("--" + p.name, *("-" + s for s, n in command.shorts.items() if n == p.name))
                    if len(words) > i or any(w.startswith(options) for w in words):
                        return True
    return False

def takes_secret(name):
    """Whether one of our commands of that name, of any context, takes a password or a pin."""
    return any(n == name.lower() and any(p.name in SECRET_PARAMS for p in user_params(command))
               for (_, n), command in kernel.COMMANDS.items())

def cut_secret(line):
    """Whether an operator, glued to what is before or after it, is in a command that reaches a secret."""
    words = []
    for text, start, end, is_op in line_parser.tokenize(line)[0]:
        if not is_op:
            words.append(text)
            continue
        if words and (line[start - 1:start].strip() or line[end:end + 1].strip()) and has_secret(words):
            return True
        if text not in ";&":
            break   # what follows is for the shell
        words = []
    return False

def process_line(here, line):
    """Runs a typed line; returns the task doing it, None if there is nothing to wait for."""
    sess = here.sess
    if here.moving:
        print("not sent: `to` is not done yet, type the line again once it is")
        return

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

        def no_value(p, option, i, glued):
            """An option that takes a value, given none and followed by a word: that word was meant for it."""
            if p and not isinstance(p.default, bool) and i + 1 < len(args) and not args[i + 1].startswith("-"):
                raise ValueError(f"{option} takes its value glued to it: {option}{glued}VALUE")

        for i, a in enumerate(args):
            if a.startswith("--"):
                if "=" in a:
                    n, val = a[2:].split("=", 1)
                else:
                    n = a[2:]
                    no_value(signature.get(n), a, i, "=")
                    val = default_when_empty(signature.get(n))
                opts[n] = cast_value(signature.get(n), val)
            elif a.startswith("-") and len(a) > 1:
                n = cmd.shorts.get(a[1], a[1])
                if len(a) == 2:
                    no_value(signature.get(n), a, i, "")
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
        if command.conn_param and conn and not cmd.get(command.conn_param):
            cmd[command.conn_param] = conn
        return cmd | {"source": cmd.get("conn") or "-"}   # the result says where it comes from: the connection, "-" for the session's own commands

    async def execute(sess, tag, cmd, quiet=False, moves=False):
        try:
            for res in kernel.flat(await kernel.run(sess, cmd)):   # none if sent to the sink of the command
                if quiet and not kernel.error_code(res):   # a message sent: the line typed is there to show it
                    continue
                sess.emit_result({**res, "source": res.get("source", tag)})
        finally:
            if moves:
                here.moving = False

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
        if takes_secret(name):   # ours, typed where it does not exist: not to a node, over the air, with its secret
            raise ValueError(f"not a command here, nothing sent: {name}")
        # not one of ours: the node's CLI may know it, and gets the text as it was typed (without the /node/ of the word)
        fallback_cmd = None if root else sess.fallback_cmd(conn)
        if fallback_cmd is None:
            raise ValueError(f"bad command: {text}")
        sent = f"{name} {after_first_word(text)}".strip() if node else text
        return {"cmd": fallback_cmd.name, "args": [sent], "conn": conn, "source": conn}

    if here.peer and not line.startswith(COMMAND_STARTS):
        text = line[1:] if line.startswith(" ") else line
        return sess.spawn(execute(sess, here.conn, {**here.send, "conn": here.conn, "text": text}, quiet=True))

    try:
        if cut_secret(line):
            raise ValueError('nothing sent: ; & | > would cut the password; quote it (-p"a;b"), '
                             'or for a CLI line: cmd "password a;b"; '
                             'a space on both sides separates two commands')
        steps, out = parse_line(line)
        steps = [[parse_step(*cmd) for cmd in step] for step in steps]
        cmds = [c for step in steps for c in step]
        if any(c["cmd"] == "to" for c in cmds[:-1]) or out and cmds[-1]["cmd"] == "to":   # what follows is read where `to` is typed
            raise ValueError("to ends a line: nothing may follow it")
    except ValueError as e:
        print(printable(str(e)))   # it can name the peer of the chat
        return
    tag = steps[0][0]["source"]   # for what comes without one, an error of the sink for instance
    if out:
        out = {**out, "source": tag}
    cmd = {"seq": [{"par": step} for step in steps]}
    if out:
        cmd["out"] = out
    moves = any(c["cmd"] == "to" for step in steps for c in step)
    here.moving = moves
    return sess.spawn(execute(sess, tag, cmd, moves=moves))