import inspect
import shlex

from prompt_toolkit import PromptSession
from prompt_toolkit.application import in_terminal
from prompt_toolkit.shortcuts import radiolist_dialog
from prompt_toolkit.patch_stdout import patch_stdout

from . import kernel
from .helpers.introspect import user_params
from .helpers.line_parser import parse_line, split_word, after_first_word
from .helpers.mesh_completer import MeshCompleter

def format_help(res):
    """Text of the result of the help command."""
    def name(c):
        return ("/" if c["root"] else "") + c["name"]

    if res["help"] is None:
        commands = res["commands"]
        width = max((len(name(c)) for c in commands), default=0)
        lines = [f"{name(c):<{width}}  {c['summary']}".rstrip() for c in commands]
        return "\n".join(lines + ["", "help <command> for the usage of a command"])
    lines = [("/" if res["root"] else "") + res["usage"]]
    if res["doc"]:
        lines += ["", res["doc"]]
    if res["shorts"]:
        lines += ["", "short options: " + ", ".join(f"-{s} = --{n}" for s, n in res["shorts"].items())]
    return "\n".join(lines)

def display_result(res):
    print(format_help(res) if "help" in res and "error" not in res else res)


def process(sess, line):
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

    def make_params(cmd, args, opts):
        params = {}
        if cmd.on:
            params["conn"] = sess.current

        remain = list(args)
        for p in user_params(cmd):   # each word goes to the next parameter no option has filled
            if remain and p.name not in opts:
                params[p.name] = cast_value(p, remain.pop(0))
        if remain:   # for the command that asks for them, with a keyword-only `remain` parameter
            if "remain" not in inspect.signature(cmd).parameters:
                raise ValueError(f"unexpected arguments: {' '.join(remain)}")
            params["remain"] = remain
        return params
    
    def parse_cmd(name, command, words, conn):
        cmd = {"cmd": name}
        args, opts = make_opts(command, words[1:])
        params = make_params(command, args, opts)
        cmd = cmd | params | opts
        if conn:   # /node/command
            cmd["conn"] = conn
        return cmd | {"source": cmd.get("conn") or "-"}   # the result says where it comes from: the connection, "-" for the session's own commands

    async def execute(sess, tag, cmd):
        for res in kernel.flat(await kernel.run(sess, cmd)):   # none if sent to the sink of the command
            sess.emit_result({**res, "source": res.get("source", tag)})

    def parse_step(text, words):
        root, conn, name = split_word(words[0])
        try:
            scope = sess.at(conn) if conn else sess   # the session as /node/ sees it
        except kernel.CmdError as e:
            raise ValueError(e)
        command = scope.find_command(name, root)
        if command is not None:
            try:
                return parse_cmd(name, command, words, conn)
            except ValueError as e:   # a command of ours, badly written: never sent to the node
                raise ValueError(f"bad parameters for {name}: {e}")
        # not one of ours: the node's CLI may know it, and gets the text as it was typed (without the /node/ of the word)
        fallback_cmd = None if root else scope.fallback_cmd()
        if fallback_cmd is None:
            raise ValueError(f"bad command: {text}")
        sent = f"{name} {after_first_word(text)}".strip() if conn else text
        return {"cmd": fallback_cmd.name, "args": [sent], "conn": scope.current, "source": scope.current}

    try:
        steps, out = parse_line(line)
        steps = [[parse_step(*cmd) for cmd in step] for step in steps]
    except ValueError as e:
        print(e)
        return
    tag = steps[0][0]["source"]   # for what comes without one, an error of the sink for instance
    if out is None and sess.default_out and not any(c["cmd"] == "help" for step in steps for c in step):   # help is formatted by display_result
        out = sess.default_out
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

async def startup(sess, devices):
    """Async startup tasks."""
    if sess.startup_scan:
        sess.emit_result(await kernel.run(sess, {"cmd": "scan"}))
    for d in devices:
        process(sess, f"/connect {shlex.quote(d)}")   # a device name may hold spaces or operators

async def begin(sess, devices=[]):
    sess.sync_on_connect = True
    sess.preload_contacts = True
    sess.auto_update_contacts = True
    sess.display_result = display_result
    sess.select = select
    p_sess = PromptSession(completer=MeshCompleter(sess))
    with patch_stdout(raw=True):
        sess.spawn(startup(sess, devices))

        while True:
            try:
                line = await p_sess.prompt_async(lambda: f"{sess.current or '-'}> ")
            except (EOFError, KeyboardInterrupt):
                break
            if not line.strip():
                continue
            else:
                process(sess, line)