"""A typed line: a message of the chat, or commands to run."""
import contextvars
from dataclasses import replace

from .. import kernel
from ..helpers.introspect import user_params
from ..helpers.options import make_opts, make_params
from ..helpers.line_parser import parse_line, split_word, after_first_word, tokenize
from .formatter import printable
from .secret_lines import cut_secret, takes_secret, SECRET_PARAMS

typed_at = contextvars.ContextVar("typed_at")
PREFIXES = ("./", "../")   # here, one level up
COMMAND_STARTS = ("/", "to ") + PREFIXES
DEFAULTS = {"msg": {"retries": 3}}   # options a person gets without typing them: command -> {parameter: value}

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
    peer_param = "node" if "node" in here.send else "channel" if "chan" in here.send else None
    if peer_param is None:
        return {}
    on = here.sess.context(here.conn)
    res = {}
    mc = here.sess.get(here.conn)[0]
    contact = getattr(mc, "contacts", {}).get(here.send["node"]) if peer_param == "node" else None
    prefix = "contact_" if peer_param == "node" else "channel_"
    peer = contact
    for command_on, command_name in kernel.COMMANDS:
        if command_on != on or not command_name.startswith(prefix):
            continue
        command = here.sess.find_command(here.conn, command_name)
        params = user_params(command)
        if params and params[0].name == peer_param and (peer_param == "channel" or
                (peer and kernel.contact_allowed(command, peer))):
            res[command_name.removeprefix(prefix)] = command
    return res

def unprefix(here, text, words):
    """(level, text, words) of a command: where it runs, and the command without its ./ or ../."""
    head = words[0]
    level, name, on_peer = resolve(here, head)
    if on_peer:
        command = peer_commands(here).get(name)
        if command is None:
            raise ValueError(f"not a command of {here.peer}: {head}")
        peer_arg = here.send.get("node", here.send.get("chan"))
        return level, text, [command.name, peer_arg, *words[1:]]
    if head.startswith("./") and here.sess.find_command(level.conn, name) is None:   # a typo is not to be sent to the node
        raise ValueError(f"not a command here: {head}")
    return level, text.replace(head, name, 1), [name, *words[1:]]

def compile_line(here, line):
    """(command, tag, moves) of a line of commands typed at `here`; ValueError if it cannot be run."""
    sess = here.sess

    def parse_cmd(name, command, words, node, conn, text):
        cmd = {"cmd": name} | DEFAULTS.get(name, {})
        typed = [text[s:e].startswith("-") for _, s, e, _ in tokenize(text)[0][1:]]   # a quoted word is a value
        # but one quoted like a password option would be taken for another parameter, and shown there
        hidden = tuple(o for p in user_params(command) if p.name in SECRET_PARAMS
                       for o in ("--" + p.name, *("-" + s for s, n in command.shorts.items() if n == p.name)))
        if any(w.startswith(hidden) and not t for w, t in zip(words[len(words) - len(typed):], typed)):
            option = hidden[-1] + ("=" if hidden[-1].startswith("--") else "")   # a long option takes it after =
            raise ValueError(f"do not quote the whole option, write {option}\"...\"")
        args, opts = make_opts(command, words[1:], [False] * (len(words) - 1 - len(typed)) + typed)   # the peer of a chat was not typed
        params = make_params(command, args, opts, conn)
        if "remain" in params:   # as typed, to be read when it runs; a single word is a whole line, quoted
            rest = params["remain"]
            params["remain"] = rest[0] if len(rest) == 1 else text[tokenize(text)[0][-len(rest)][1]:]
        cmd = cmd | params | opts
        if node and command.on:   # /node/command
            cmd["conn"] = node
        if command.conn_param and conn and not cmd.get(command.conn_param):
            cmd[command.conn_param] = conn
        return cmd | {"source": cmd.get("conn") or "-"}   # the result says where it comes from: the connection, "-" for the session's own commands

    def parse_step(text, words):
        level, text, words = unprefix(here, text, words)
        root, node, name = split_word(words[0])
        conn = node or level.conn
        if not name:
            raise ValueError(f"no command in: {text}")
        if node and node not in sess.connections:
            raise ValueError(f"No connection {node!r}")
        if node and name == "to":   # it is not a connection's command
            raise ValueError(f"to is not a command of a connection: /to /{node}/name")
        command = sess.find_command(None if root else conn, name)
        if command is not None:
            try:
                return parse_cmd(name, command, words, node, conn, text)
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

    if cut_secret(line):
        raise ValueError('nothing sent: ; & | > would cut the password; quote it (-p"a;b"), '
                         'or for a CLI line: cmd "password a;b"; '
                         'a space on both sides separates two commands')
    steps, out = parse_line(line)
    steps = [[parse_step(*cmd) for cmd in step] for step in steps]
    cmds = [c for step in steps for c in step]
    if any(c["cmd"] == "to" for c in cmds[:-1]) or out and cmds[-1]["cmd"] == "to":   # what follows is read where `to` is typed
        raise ValueError("to ends a line: nothing may follow it")
    tag = steps[0][0]["source"]   # for what comes without one, an error of the sink for instance
    cmd = {"seq": [{"par": step} for step in steps]}
    if out:
        cmd["out"] = {**out, "source": tag}
    return cmd, tag, cmds[-1]["cmd"] == "to"

def process_line(here, line):
    """Runs a typed line; returns the task doing it, None if there is nothing to wait for."""
    sess = here.sess
    if here.moving:
        print("not sent: `to` is not done yet, type the line again once it is")
        return

    async def execute(tag, cmd, quiet=False, moves=False):
        try:
            for res in kernel.flat(await kernel.run(sess, cmd)):   # none if sent to the sink of the command
                if quiet and not kernel.error_code(res):   # a message sent: the line typed is there to show it
                    continue
                sess.emit_result({**res, "source": res.get("source", tag)})
        finally:
            if moves:
                here.moving = False

    if here.peer and not line.startswith(COMMAND_STARTS):
        text = line[1:] if line.startswith(" ") else line
        return sess.spawn(execute(here.conn, {**DEFAULTS.get(here.send["cmd"], {}), **here.send, "conn": here.conn, "text": text}, quiet=True))

    try:
        cmd, tag, moves = compile_line(here, line)
    except ValueError as e:
        print(printable(str(e)))   # it can name the peer of the chat
        return
    # where the line was typed, for the commands that read others later (see repeat): tasks inherit it
    typed_at.set(replace(here, send=dict(here.send) if here.send else None, moving=False))
    here.moving = moves
    return sess.spawn(execute(tag, cmd, moves=moves))