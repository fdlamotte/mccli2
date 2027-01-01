"""What is typed at the prompt, cut at its operators and quotes, independent of any UI toolkit.
Used to run a line (parse_line) and to complete it (last_command)."""
import os

WHITESPACE = " \t\r\n"   # shlex's own: the same words as the shlex.split that evaluates each command
OPERATORS = ";&|>"   # ; and & separate commands, | > and >> open the sink (what follows is shell, or a file name)

def tokenize(line):
    """Cuts a line into words (quotes and backslashes removed) and operators.
    Returns (tokens, closed): tokens are (text, start, end, is_op) with start and end in `line`;
    `closed` is False if the line ends in a quote or on a backslash, which is tolerated: completion needs it."""
    tokens, cur, start, quote, dangling, i = [], None, 0, None, False, 0
    def end_word():
        nonlocal cur
        if cur is not None:
            tokens.append((cur, start, i, False))
            cur = None
    while i < len(line):
        c = line[i]
        if quote:
            if c == quote:
                quote = None
            elif c == "\\" and quote == '"' and line[i + 1:i + 2] in ('"', "\\"):
                i += 1
                cur += line[i]
            else:
                cur += c
        elif c in WHITESPACE:
            end_word()
        elif c in OPERATORS:
            end_word()
            op = ">>" if line[i:i + 2] == ">>" else c
            tokens.append((op, i, i + len(op), True))
            i += len(op) - 1
        else:
            if cur is None:
                cur, start = "", i
            if c in "'\"":
                quote = c
            elif c == "\\" and i + 1 < len(line):
                i += 1
                cur += line[i]
            else:
                dangling = c == "\\"   # a backslash with nothing to escape
                cur += c
        i += 1
    end_word()
    return tokens, quote is None and not dangling

def parse_line(line):
    """Returns (steps, out) of a line to run, or raises ValueError.
    steps: lists (; between them) of lists (& between them) of commands, each as (text as typed, its words).
    out: None, or the sink opened by the first | > or >>: {"pipe": shell command} or {"file": name, "append": bool}."""
    tokens, closed = tokenize(line)
    if not closed:
        raise ValueError("unclosed quote or trailing backslash")
    for a, b in zip(tokens, tokens[1:]):   # a pasted text: two lines are not one command
        if not a[3] and not b[3] and {"\r", "\n"} & set(line[a[2]:b[1]]):
            raise ValueError("several lines: type or paste them one at a time")
    steps, out = [[[]]], None
    for tok in tokens:
        text, start, end, is_op = tok
        if not is_op:
            steps[-1][-1].append(tok)
        elif text == ";":
            steps.append([[]])
        elif text == "&":
            steps[-1].append([])
        else:
            rest = line[end:].strip()
            names = [rest] if text == "|" else [t[0] for t in tokenize(rest)[0]]
            if len(names) != 1 or not names[0]:
                raise ValueError(f"{text} is followed by {'a command' if text == '|' else 'one file name'}")
            out = {"pipe": rest} if text == "|" else {"file": os.path.expanduser(names[0]), "append": text == ">>"}
            break
    if not all(cmd for step in steps for cmd in step):
        raise ValueError("empty command")
    return [[(line[c[0][1]:c[-1][2]], [t[0] for t in c]) for c in step] for step in steps], out

def split_word(word):
    """What the first word of a command designates, as (root, conn, name): "name" is a command of the current connection,
    "/name" a root command, "/node/name" a command of connection `node` (what precedes the last / is the connection)."""
    if not word.startswith("/"):
        return False, None, word
    conn, sep, name = word[1:].rpartition("/")
    return (False, conn, name) if sep else (True, None, name)

def after_first_word(text):
    """What follows the first word of a command, as typed."""
    return text[tokenize(text)[0][0][2]:].strip()

def last_command(line):
    """What completion works on: (words, start) of the command being typed at the end of `line`, `start` being where
    its last word begins (an empty word if the line ends with a space). None once the line has opened a sink."""
    tokens, _ = tokenize(line)
    words, starts = [], []
    for text, start, end, is_op in tokens:
        if not is_op:
            words.append(text)
            starts.append(start)
        elif text in ";&":
            words, starts = [], []
        else:
            return None
    if not words or tokens[-1][2] < len(line):
        words.append("")
        starts.append(len(line))
    return words, starts[-1]