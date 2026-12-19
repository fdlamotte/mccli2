import inspect
import shlex

from prompt_toolkit import PromptSession
from prompt_toolkit.patch_stdout import patch_stdout

from . import kernel
from .kernel import CmdError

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

    def make_params(cmd, args):
        params = {}
        signature = dict(inspect.signature(cmd).parameters)
        if cmd.on: # skip target
            params["conn"] = sess.current
            signature.pop(next(iter(signature)))
        if cmd.session: # skip session
            signature.pop(next(iter(signature)))

        for p, a in zip(signature.values(), args):
            params[p.name] = cast_value(p, a)
        return params
    
    def lookup(word):
        """The command a word names, as (name, command or None); a leading / means the root."""
        if word[0] == "/":
            name, on = word[1:], None
        else:
            name, on = word, None if sess.current is None else type(sess.get()[0])
        return name, kernel.COMMANDS.get((on, name))

    def parse(name, command, words):
        cmd = {"cmd": name}
        args, opts = make_opts(command, words[1:])
        params = make_params(command, args)
        cmd = cmd | params | opts
        return cmd

    async def execute(sess, tag, cmd):
        try:
            print(f"[{tag}] {await kernel.run(sess, cmd)}")
        except Exception as e:
            print(f"[{tag}] error: {e}")

    word = line.split(None, 1)[0]
    name, command = lookup(word)
    if command is not None:
        try:
            cmd = parse(name, command, shlex.split(line))
        except ValueError as e:   # a command of ours, badly written: never sent to the node
            print(f"bad parameters for {name}: {e}")
            return
    else:
        # not one of ours: the node's CLI may know it, and gets the line as it was typed
        fallback_cmd = None if word[0] == "/" else sess.fallback_cmd()
        if fallback_cmd is None:
            print(f"bad command: {line}")
            return
        cmd = {"cmd":fallback_cmd.name,"args":[line],"conn":sess.current}
    tag = f"{cmd.get('conn','-')}"
    sess.spawn(execute(sess, tag, cmd))

async def begin(sess, devices=[]):
    sess.sync_on_connect = True   # show the messages the node stored while we were away
    p_sess = PromptSession()
    with patch_stdout():
        for d in devices:
            process(sess, f"connect {d}")

        while True:
            try:
                line = await p_sess.prompt_async(lambda: f"{sess.current or '-'}> ")
            except (EOFError, KeyboardInterrupt):
                break
            if not line.strip():
                continue
            else:
                process(sess, line)