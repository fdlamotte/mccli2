import inspect
import shlex
import sys

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.patch_stdout import patch_stdout

from . import kernel
from .kernel import Candidate, CmdError

def lookup(sess, word):
    root = word.startswith("/")
    name = word[1:] if root else word
    return name, kernel.COMMANDS.get((sess.context(root), name))

def split_line(text):
    words, cur, start, quote, i = [], None, 0, None, 0
    while i < len(text):
        c = text[i]
        if quote:
            if c == quote:
                quote = None
            elif c == "\\" and quote == '"' and text[i+1:i+2] in ('"', "\\"):
                i += 1
                cur += text[i]
            else:
                cur += c
        elif c.isspace():
            if cur is not None:
                words.append(cur)
                cur = None
        else:
            if cur is None:
                cur, start = "", i
            if c in "'\"":
                quote = c
            elif c == "\\" and i + 1 < len(text):
                i += 1
                cur += text[i]
            else:
                cur += c
        i += 1
    return (words + [""], len(text)) if cur is None else (words + [cur], start)

class MeshCompleter(Completer):

    def __init__(self, sess):
        self.sess = sess

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        try:
            found = list(self.candidates(text))
        except Exception as e:  # completion is a convenience: a failing provider must not take the prompt down...
            print(f"completion failed: {e!r}", file=sys.stderr)   # ...but must not fail silently either
            return
        for c, at, insert in found:
            yield Completion(insert, start_position=at - len(text), display=c.text, display_meta=c.meta)

    def candidates(self, text):
        sess = self.sess
        words, start = split_line(text)
        partial = words[-1]

        if len(words) == 1:                                   # the command
            slash = "/" if partial.startswith("/") else ""
            for c in kernel.complete_command(sess, partial[len(slash):], root=bool(slash)):
                yield c, start, slash + c.text
            return

        if not words[0]:
            return
        name, cmd = lookup(sess, words[0])
        if cmd is None:                                       # left to the node's CLI
            return
        positional = [w for w in words[1:-1] if not (w.startswith("-") and len(w) > 1)]

        shorts = kernel.short_options(cmd)
        flags = {p.name for p in kernel.user_params(cmd) if isinstance(p.default, bool)}
        given = {w[2:].partition("=")[0] if w.startswith("--") else shorts.get(w[1], w[1])
                 for w in words[1:-1] if w.startswith("-") and len(w) > 1}

        if partial.startswith("--") and "=" in partial:       # value of an option
            opt, _, value = partial[2:].partition("=")
            at = start + text[start:].index("=") + 1
            for c in kernel.complete_param(sess, cmd, opt, value, positional):
                yield c, at, shlex.quote(c.text)
        elif partial.startswith("--"):                        # name of a long option
            for c in kernel.complete_option(cmd, partial[2:], exclude=given):
                yield c, start, f"--{c.text}" + ("" if c.text in flags else "=")
        elif partial == "-":                                  # a lone dash: short and long options
            for c in kernel.complete_short_option(cmd, exclude=given):
                yield Candidate(f"-{c.text}", c.meta), start, f"-{c.text}"
            for c in kernel.complete_option(cmd, exclude=given):
                yield Candidate(f"--{c.text}", c.meta), start, f"--{c.text}" + ("" if c.text in flags else "=")
        elif partial.startswith("-"):                         # value of a short option, glued to it: -pSecret
            name = shorts.get(partial[1], partial[1])
            if name not in flags:
                for c in kernel.complete_param(sess, cmd, name, partial[2:], positional):
                    yield c, start + 2, shlex.quote(c.text)
        else:                                                 # a positional argument
            params = kernel.user_params(cmd)
            if len(positional) < len(params):
                for c in kernel.complete_param(sess, cmd, params[len(positional)].name, partial, positional):
                    yield c, start, shlex.quote(c.text)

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

    def make_params(cmd, args):
        params = {}
        if cmd.on:
            params["conn"] = sess.current

        for p, a in zip(kernel.user_params(cmd), args):
            params[p.name] = cast_value(p, a)
        return params
    
    def parse(name, command, words):
        cmd = {"cmd": name}
        args, opts = make_opts(command, words[1:])
        params = make_params(command, args)
        cmd = cmd | params | opts
        return cmd

    async def execute(sess, tag, cmd):
        sess.emit_result({**await kernel.run(sess, cmd), "source": tag})

    word = line.split(None, 1)[0]
    name, command = lookup(sess, word)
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
    sess.sync_on_connect = True
    sess.preload_contacts = True
    sess.auto_update_contacts = True
    sess.display_result = display_result
    p_sess = PromptSession(completer=MeshCompleter(sess))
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