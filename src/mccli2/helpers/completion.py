"""Completion of what is typed at the prompt, independent of any UI toolkit.
The prompt_toolkit adapter is interactive/completer.py."""
import inspect
import shlex
from dataclasses import dataclass, field

from .. import kernel
from .errors import CmdError
from .introspect import user_params, usage, short_options, option_params, takes_rest
from .line_parser import last_command, split_word, tokenize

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
            identity = (t, meta)
            if identity not in seen and t.lower().startswith(text.lower()):
                seen.add(identity)
                res.append(Candidate(t, meta))
                break
    return res

def complete_connection(sess, text=""):
    """The connections, as the beginning of a path: /node/command."""
    return [c for c in _candidates(((f"/{n}/", kernel.CONTEXTS.get(type(con), type(con).__name__))
                                    for n, (con, _) in sess.connections.items()), text) if c.text != text]

def complete_command(sess, conn=None, text=""):
    on = sess.context(conn)
    target = sess.get(conn)[0] if conn else None
    return _candidates(((n, usage(c)) for (o, n), c in sorted(kernel.COMMANDS.items(), key=lambda kv: kv[0][1])
                        if (o == on or on and o is None and c.everywhere)
                        and (c.available is None or target is not None and c.available(target))), text)

def complete_option(cmd, text="", exclude=()):
    return _candidates(((p.name, "required" if p.default is inspect.Parameter.empty else f"default {p.default!r}")
                        for p in option_params(cmd) if p.name not in exclude), text)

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
    param = next((p for p in option_params(cmd) if p.name == name), None)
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

def command_candidates(sess, partial, start, conn):
    """The command being typed, or the connection it is addressed to: /node/command."""
    root, node, name = split_word(partial)
    known = not node or node in sess.connections          # no such connection (yet)
    at = None if root else node or conn                   # whose command it is
    conns = complete_connection(sess, partial) if partial.startswith("/") else []
    prefix = "/" if root else shlex.quote(f"/{node}/") if node else ""
    cmds = complete_command(sess, at, name) if known else []
    return ([(c, start, shlex.quote(c.text)) for c in conns]
            + [(c, start, prefix + c.text) for c in cmds])

def quote_value(text):
    """shlex.quote, and quoted too if it starts with a dash, to be read as a value."""
    quoted = shlex.quote(text)
    return f"'{text}'" if quoted == text and text.startswith("-") else quoted

def value_candidates(sess, conn, cmd, name, value, at, args, opts):
    """Values of parameter `name`, `value` being what is typed of it, from `at` in the line."""
    return [(c, at, quote_value(c.text)) for c in complete_param(sess, conn, cmd, name, value, args, opts)]

def option_candidates(cmd, partial, start, given):
    """Names of the options not given yet: `partial` is a lone dash, or starts a long option."""
    flags = {p.name for p in option_params(cmd) if isinstance(p.default, bool)}
    def insert(name):
        return f"--{name}" + ("" if name in flags else "=")
    if partial != "-":                                    # a long one, listed without its dashes
        return [(c, start, insert(c.text)) for c in complete_option(cmd, partial[2:], exclude=given)]
    return ([(Candidate(f"-{c.text}", c.meta), start, f"-{c.text}") for c in complete_short_option(cmd, exclude=given)]
            + [(Candidate(f"--{c.text}", c.meta), start, insert(c.text)) for c in complete_option(cmd, exclude=given)])

def candidates(sess, text, conn=None):
    """What can be typed at the end of `text` on connection `conn` (None: root), as (Candidate, start, insert): `start` is where in `text`
    the word being completed begins and `insert` what replaces it. Independent of any UI toolkit."""
    parsed = last_command(text)
    if parsed is None:                                    # in the sink: a shell command, a file name
        return []
    words, start = parsed
    partial = words[-1]
    if len(words) == 1:
        return command_candidates(sess, partial, start, conn)

    if not words[0]:
        return []
    root, node, name = split_word(words[0])
    known = not node or node in sess.connections
    cmd = sess.find_command(None if root else node or conn, name) if known else None
    if cmd is None:                                       # left to the node's CLI
        return []
    if takes_rest(cmd):   # from its first word on, what is typed is a command of its own
        positional = [i for i, w in enumerate(words) if i and not w.startswith("-")]
        given = typed_options(cmd, words[1:positional[0]]) if positional else {}
        slots = len([p for p in user_params(cmd) if p.name not in given])
        first = positional[slots] if len(positional) > slots else None
        if first is not None:
            starts = []
            for _, s, _, is_op in tokenize(text)[0]:
                starts = [] if is_op else starts + [s]
            at = (starts + [len(text)])[first]
            if first == len(words) - 1 and text[at:at + 1] in ("'", '"'):   # a quoted line: complete inside
                at += 1
            return [(c, at + s, insert) for c, s, insert in candidates(sess, text[at:], conn)]
    conn = node or conn                                   # what is completed below is for that connection
    args = [w for w in words[1:-1] if not (w.startswith("-") and len(w) > 1)]
    opts = typed_options(cmd, words[1:-1])

    if partial.startswith("--") and "=" in partial:       # value of a long option
        opt, _, value = partial[2:].partition("=")
        at = start + text[start:].index("=") + 1
        return value_candidates(sess, conn, cmd, opt, value, at, args, opts)
    if partial == "-" or partial.startswith("--"):        # name of an option
        return option_candidates(cmd, partial, start, set(opts))
    if partial.startswith("-"):                           # value of a short option, glued to it: -pSecret
        opt = short_options(cmd).get(partial[1], partial[1])
        param = next((p for p in option_params(cmd) if p.name == opt), None)
        if param is None or isinstance(param.default, bool):   # a flag takes no value
            return []
        return value_candidates(sess, conn, cmd, opt, partial[2:], start + 2, args, opts)
    params = [p for p in user_params(cmd) if p.name not in opts]   # a positional argument
    if len(args) >= len(params):
        return []
    return value_candidates(sess, conn, cmd, params[len(args)].name, partial, start, args, opts)