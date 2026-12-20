"""Completion of what is typed at the prompt, independent of any UI toolkit.
The prompt_toolkit adapter is helpers/mesh_completer.py."""
import inspect
import shlex
from dataclasses import dataclass, field

from .. import kernel
from .errors import CmdError
from .introspect import user_params, usage, short_options, lookup

@dataclass
class Candidate:
    text: str
    meta: str = ""          # short hint for the user (usage, kind of node...)
    aliases: tuple = ()     # other (text, meta) the same thing can be typed as: proposed only to what starts like one of them

@dataclass
class CompletionContext:
    sess: object
    conn: str = None        # name of the connection the command would run on (None if it has no target)
    target: object = None   # that connection's object (MeshCore, MeshLink)
    args: list = field(default_factory=list)   # positional arguments already typed
    opts: dict = field(default_factory=dict)   # options already typed: name -> value ("" for a flag, or when none is typed yet)

def _candidates(items, text):
    res, seen = [], set()
    for it in items:
        c = it if isinstance(it, Candidate) else Candidate(it) if isinstance(it, str) else Candidate(*it)
        # listed once, under its text; completed from an alias only for someone who starts typing that
        for t, meta in [(c.text, c.meta), *c.aliases]:
            if t not in seen and t.lower().startswith(text.lower()):
                seen.add(t)
                res.append(Candidate(t, meta))
                break
    return res

def complete_command(sess, text="", root=False):
    on = sess.context(root)
    return _candidates(((n, usage(c)) for (o, n), c in sorted(kernel.COMMANDS.items(), key=lambda kv: kv[0][1]) if o == on), text)

def complete_option(cmd, text="", exclude=()):
    return _candidates(((p.name, "required" if p.default is inspect.Parameter.empty else f"default {p.default!r}")
                        for p in user_params(cmd) if p.name not in exclude), text)

def complete_short_option(cmd, text="", exclude=()):
    return _candidates(((letter, name) for letter, name in short_options(cmd).items() if name not in exclude), text)

def typed_options(cmd, words):
    """The options among `words` (completed ones), by their long name, with their value: --name=value, -nvalue, --flag."""
    shorts, opts = short_options(cmd), {}
    for w in words:
        if w.startswith("--"):
            name, _, value = w[2:].partition("=")
            opts[name] = value
        elif w.startswith("-") and len(w) > 1:
            opts[shorts.get(w[1], w[1])] = w[2:]
    return opts

def complete_param(sess, cmd, name, text="", args=(), opts=None):
    param = next((p for p in user_params(cmd) if p.name == name), None)
    if param is None:
        return []
    provider = cmd.complete.get(name)
    if provider is None:
        return _candidates(["true", "false"], text) if isinstance(param.default, bool) else []
    ctx = CompletionContext(sess, args=list(args), opts=dict(opts or {}))
    if cmd.on:
        ctx.conn = sess.current
        try:
            ctx.target = sess.get(ctx.conn)[0]
        except CmdError:
            return []
    return _candidates(provider(ctx), text)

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

def candidates(sess, text):
    """What can be typed at the end of `text`, as (Candidate, start, insert): `start` is where in `text`
    the word being completed begins and `insert` what replaces it. Independent of any UI toolkit."""
    words, start = split_line(text)
    partial = words[-1]

    if len(words) == 1:                                   # the command
        slash = "/" if partial.startswith("/") else ""
        for c in complete_command(sess, partial[len(slash):], root=bool(slash)):
            yield c, start, slash + c.text
        return

    if not words[0]:
        return
    name, cmd = lookup(sess, words[0])
    if cmd is None:                                       # left to the node's CLI
        return
    positional = [w for w in words[1:-1] if not (w.startswith("-") and len(w) > 1)]

    shorts = short_options(cmd)
    flags = {p.name for p in user_params(cmd) if isinstance(p.default, bool)}
    opts = typed_options(cmd, words[1:-1])
    given = set(opts)

    if partial.startswith("--") and "=" in partial:       # value of an option
        opt, _, value = partial[2:].partition("=")
        at = start + text[start:].index("=") + 1
        for c in complete_param(sess, cmd, opt, value, positional, opts):
            yield c, at, shlex.quote(c.text)
    elif partial.startswith("--"):                        # name of a long option
        for c in complete_option(cmd, partial[2:], exclude=given):
            yield c, start, f"--{c.text}" + ("" if c.text in flags else "=")
    elif partial == "-":                                  # a lone dash: short and long options
        for c in complete_short_option(cmd, exclude=given):
            yield Candidate(f"-{c.text}", c.meta), start, f"-{c.text}"
        for c in complete_option(cmd, exclude=given):
            yield Candidate(f"--{c.text}", c.meta), start, f"--{c.text}" + ("" if c.text in flags else "=")
    elif partial.startswith("-"):                         # value of a short option, glued to it: -pSecret
        name = shorts.get(partial[1], partial[1])
        if name not in flags:
            for c in complete_param(sess, cmd, name, partial[2:], positional, opts):
                yield c, start + 2, shlex.quote(c.text)
    else:                                                 # a positional argument
        params = user_params(cmd)
        if len(positional) < len(params):
            for c in complete_param(sess, cmd, params[len(positional)].name, partial, positional, opts):
                yield c, start, shlex.quote(c.text)