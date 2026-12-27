"""Completion of what is typed at the prompt, independent of any UI toolkit.
The prompt_toolkit adapter is interactive/completer.py."""
import inspect
import shlex
from dataclasses import dataclass, field

from .. import kernel
from .errors import CmdError
from .introspect import user_params, usage, short_options
from .line_parser import last_command, split_word

@dataclass
class Candidate:
    text: str
    meta: str = ""          # short hint for the user (usage, kind of node...)
    aliases: tuple = ()     # other (text, meta) the same thing can be typed as: proposed only to what starts like one of them

@dataclass
class CompletionContext:
    sess: object
    text: str = ""          # what is typed of the value being completed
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

def complete_connection(sess, text=""):
    """The connections, as the beginning of a path: /node/command."""
    return [c for c in _candidates(((f"/{n}/", kernel.CONTEXTS.get(type(con), type(con).__name__))
                                    for n, (con, _) in sess.connections.items()), text) if c.text != text]

def complete_command(sess, conn=None, text=""):
    on = sess.context(conn)
    return _candidates(((n, usage(c)) for (o, n), c in sorted(kernel.COMMANDS.items(), key=lambda kv: kv[0][1]) if o == on or on and o is None and c.everywhere), text)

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

def complete_param(sess, conn, cmd, name, text="", args=(), opts=None):
    param = next((p for p in user_params(cmd) if p.name == name), None)
    if param is None:
        return []
    provider = cmd.complete.get(name)
    if provider is None:
        return _candidates(["true", "false"], text) if isinstance(param.default, bool) else []
    ctx = CompletionContext(sess, text=text, conn=conn, args=list(args), opts=dict(opts or {}))
    if cmd.on:
        try:
            ctx.target = sess.get(ctx.conn)[0]
        except CmdError:
            return []
    return _candidates(provider(ctx), text)

def candidates(sess, text, conn=None):
    """What can be typed at the end of `text` on connection `conn` (None: root), as (Candidate, start, insert): `start` is where in `text`
    the word being completed begins and `insert` what replaces it. Independent of any UI toolkit."""
    parsed = last_command(text)
    if parsed is None:                                    # in the sink: a shell command, a file name
        return []
    words, start = parsed
    partial = words[-1]

    root, node, name = split_word(words[0] if len(words) > 1 else partial)
    known = not node or node in sess.connections          # no such connection (yet)
    at = None if root else node or conn                   # whose command it is

    if len(words) == 1:                                   # the command, or the connection it is addressed to: /node/command
        conns = complete_connection(sess, partial) if partial.startswith("/") else []
        prefix = "/" if root else shlex.quote(f"/{node}/") if node else ""
        cmds = complete_command(sess, at, name) if known else []
        return ([(c, start, shlex.quote(c.text)) for c in conns]
                + [(c, start, prefix + c.text) for c in cmds])

    if not words[0]:
        return []
    cmd = sess.find_command(at, name) if known else None
    if cmd is None:                                       # left to the node's CLI
        return []
    conn = node or conn                                   # what is completed below is for that connection
    positional = [w for w in words[1:-1] if not (w.startswith("-") and len(w) > 1)]

    shorts = short_options(cmd)
    flags = {p.name for p in user_params(cmd) if isinstance(p.default, bool)}
    opts = typed_options(cmd, words[1:-1])
    given = set(opts)

    if partial.startswith("--") and "=" in partial:       # value of an option
        opt, _, value = partial[2:].partition("=")
        at = start + text[start:].index("=") + 1
        return [(c, at, shlex.quote(c.text)) for c in complete_param(sess, conn, cmd, opt, value, positional, opts)]
    elif partial.startswith("--"):                        # name of a long option
        return [(c, start, f"--{c.text}" + ("" if c.text in flags else "="))
                for c in complete_option(cmd, partial[2:], exclude=given)]
    elif partial == "-":                                  # a lone dash: short and long options
        short = [(Candidate(f"-{c.text}", c.meta), start, f"-{c.text}") for c in complete_short_option(cmd, exclude=given)]
        return short + [(Candidate(f"--{c.text}", c.meta), start, f"--{c.text}" + ("" if c.text in flags else "="))
                        for c in complete_option(cmd, exclude=given)]
    elif partial.startswith("-"):                         # value of a short option, glued to it: -pSecret
        name = shorts.get(partial[1], partial[1])
        if name not in flags:
            return [(c, start + 2, shlex.quote(c.text))
                    for c in complete_param(sess, conn, cmd, name, partial[2:], positional, opts)]
    else:                                                 # a positional argument
        params = [p for p in user_params(cmd) if p.name not in opts]
        if len(positional) < len(params):
            return [(c, start, shlex.quote(c.text))
                    for c in complete_param(sess, conn, cmd, params[len(positional)].name, partial, positional, opts)]
    return []