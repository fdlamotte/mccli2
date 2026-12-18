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
    
    def parse(words):
        """'msg bob hello' -> {'cmd': 'msg', 'contact': 'bob', 'text': 'hello'}"""
        name, *args = words
        if name[0] == "/" : # root
            name = name[1:]
            on = None
        elif sess.current is None:
            on = None
        else:
            on = type(sess.get()[0])

        cmd = kernel.COMMANDS[(on,name)]
        args, opts = make_opts(cmd, args)
        params = make_params(cmd, args) | opts

        return {"cmd": name} | params

    async def execute(sess, tag, cmd):
        try:
            print(f"[{tag}] {await kernel.run(sess, cmd)}")
        except Exception as e:
            print(f"[{tag}] error: {e}")

    try:
        cmd = parse(shlex.split(line))
    except (KeyError, ValueError):
        fallback_cmd = sess.fallback_cmd(line)
        if fallback_cmd is None:
            print(f"bad command: {line}")
            return
        cmd = {"cmd":fallback_cmd.name,"args":[line],"conn":sess.current}
    tag = f"{cmd.get('conn','-')}"
    sess.spawn(execute(sess, tag, cmd))

async def start(sess, devices=[]):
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