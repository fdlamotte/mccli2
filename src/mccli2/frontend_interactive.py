import inspect
import shlex
import traceback

from prompt_toolkit import PromptSession
from prompt_toolkit.patch_stdout import patch_stdout

from . import kernel
from .kernel import CmdError

def process(sess, line):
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
        key = (on, name)
        params = list(inspect.signature(kernel.COMMANDS[key]).parameters.values())[1:]
        cmd = {"cmd": name}
        for p, a in zip(params, args):
            # a numeric default (timeout=5.0) means the argument is a number
            cmd[p.name] = type(p.default)(a) if isinstance(p.default, (int, float)) else a
        if on:
            cmd["conn"] = sess.current
        return cmd

    async def execute(sess, tag, cmd):
        try:
            print(f"[{tag}] {await kernel.run(sess, cmd)}")
        except Exception as e:
            print(f"[{tag}] error: {e}")
            traceback.print_exc()

    try:
        cmd = parse(shlex.split(line))
    except (KeyError, ValueError):
        return print(f"bad command: {line}")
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