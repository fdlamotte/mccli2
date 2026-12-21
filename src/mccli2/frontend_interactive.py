import inspect
import os
import shlex

from prompt_toolkit import PromptSession
from prompt_toolkit.application import in_terminal
from prompt_toolkit.shortcuts import radiolist_dialog
from prompt_toolkit.patch_stdout import patch_stdout

from . import kernel
from .helpers.introspect import lookup, user_params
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
    def scan(line):
        """Cuts a line at its unquoted operators; returns (steps, out).
        steps: lists of the texts of commands (; between steps, & between the commands of a step).
        out: None, or the sink that the first | > or >> opens (what follows is the command or the file, as typed)."""
        steps, step, start, quote, out, i = [], [], 0, None, None, 0
        while i < len(line) and out is None:
            c = line[i]
            if quote:
                if c == quote:
                    quote = None
                elif c == "\\" and quote == '"':
                    i += 1
            elif c in "'\"":
                quote = c
            elif c == "\\":
                i += 1
            elif c in ";&|>":
                step.append(line[start:i].strip())
                start = i + 1
                if c in ";|>":
                    steps.append(step)
                    step = []
                if c == "|":
                    out = {"pipe": line[start:].strip()}
                elif c == ">":
                    append = line[start:start + 1] == ">"
                    names = shlex.split(line[start + append:])
                    if len(names) != 1:
                        raise ValueError("> is followed by one file name")
                    out = {"file": os.path.expanduser(names[0]), "append": append}
            i += 1
        if quote:
            raise ValueError("no closing quotation")
        if out is None:
            step.append(line[start:].strip())
            steps.append(step)
        if steps and steps[-1][-1] == "":   # a ; or a & ending the line
            steps[-1].pop()
        if steps and not steps[-1]:
            steps.pop()
        if not steps or any(not c for st in steps for c in st) or (out and "pipe" in out and not out["pipe"]):
            raise ValueError("empty command")
        return steps, out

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

    def make_params(cmd, args):
        params = {}
        if cmd.on:
            params["conn"] = sess.current

        for p, a in zip(user_params(cmd), args):
            params[p.name] = cast_value(p, a)
        return params
    
    def parse(name, command, words):
        cmd = {"cmd": name}
        args, opts = make_opts(command, words[1:])
        params = make_params(command, args)
        cmd = cmd | params | opts
        return cmd

    async def execute(sess, tag, cmd):
        for res in kernel.flat(await kernel.run(sess, cmd)):   # none if sent to the sink of the command
            sess.emit_result({**res, "source": tag})

    def parse_text(text):
        word = text.split(None, 1)[0]
        name, command = lookup(sess, word)
        if command is not None:
            try:
                return parse(name, command, shlex.split(text))
            except ValueError as e:   # a command of ours, badly written: never sent to the node
                raise ValueError(f"bad parameters for {name}: {e}")
        # not one of ours: the node's CLI may know it, and gets the text as it was typed
        fallback_cmd = None if word[0] == "/" else sess.fallback_cmd()
        if fallback_cmd is None:
            raise ValueError(f"bad command: {text}")
        return {"cmd": fallback_cmd.name, "args": [text], "conn": sess.current}

    try:
        steps, out = scan(line)
        steps = [[parse_text(t) for t in step] for step in steps]
    except ValueError as e:
        print(e)
        return
    tag = f"{steps[0][0].get('conn','-')}"
    if out is None and sess.default_out and not any(c["cmd"] == "help" for step in steps for c in step):   # help is formatted by display_result
        out = sess.default_out
    if out:
        out = {**out, "source": tag}
    steps = [step[0] if len(step) == 1 else {"par": step} for step in steps]
    cmd = steps[0] if len(steps) == 1 else {"seq": steps}
    if out:
        cmd = {**cmd, "out": out}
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
        process(sess, f"connect {d}")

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