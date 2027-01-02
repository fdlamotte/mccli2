"""Which typed lines carry a secret."""
import re

from .. import kernel
from ..helpers import line_parser
from ..helpers.introspect import user_params

SECRET_PARAMS = ("password", "pin", "channel_key")
# a line of a node's CLI that carries a secret
SECRET_LINE = re.compile(r"\s*(password|login|set\s+\S*(password|secret|prv\.key|pwd|pin)\S*)\s", re.I)

def has_secret(words):
    """Whether the words of one command reach a secret: of a CLI line, or of a parameter of a registered command."""
    head = words[0].rpartition("/")[2].lower()
    if head in ("repeat", "retry"):   # what follows their parameters is a command, or a line in quotes
        rest, period_given = words[1:], False
        while rest and rest[0].startswith("-"):
            period_given |= head == "repeat" and rest[0].startswith(("-p", "--period"))
            rest = rest[1:]
        if rest and not period_given:   # the period or the retries, then maybe more options
            rest = rest[1:]
            while rest and rest[0].startswith("-"):
                rest = rest[1:]
        if len(rest) == 1:
            rest = [t[0] for t in line_parser.tokenize(rest[0])[0] if not t[3]]
        return bool(rest) and has_secret(rest)
    words = ["_" if set(w) & set(line_parser.WHITESPACE) else w for w in words]   # a quoted text is not a name
    words[0] = words[0].rpartition("/")[2]   # without /node/, ./ or ../
    if words[0].lower() in ("cmd", "cli"):   # what follows is the CLI line
        words = words[1:]
    if SECRET_LINE.match(" ".join(words) + " "):
        return True
    for (_, name), command in kernel.COMMANDS.items():   # of any context: the line is not resolved yet
        if words and name == words[0].lower():
            for i, p in enumerate(user_params(command)):
                if p.name in SECRET_PARAMS:
                    options = ("--" + p.name, *("-" + s for s, n in command.shorts.items() if n == p.name))
                    if len(words) > i or any(w.startswith(options) for w in words):
                        return True
    return False

def has_cli_secret(words):
    """Whether a CLI line carries a secret, quoted as one word or not, after a contact's name or not."""
    if words[0].rpartition("/")[2].lower() not in ("cmd", "cli", "contact_cli"):
        return False
    return any(SECRET_LINE.match(" ".join(line) + " ") for line in (words[1:], words[2:]))

def takes_secret(name):
    """Whether one of our commands of that name, of any context, takes a password, a pin or a channel key."""
    return any(n == name.lower() and any(p.name in SECRET_PARAMS for p in user_params(command))
               for (_, n), command in kernel.COMMANDS.items())

def cut_secret(line):
    """Whether an operator, glued to what is before or after it, is in a command that reaches a secret."""
    words = []
    for text, start, end, is_op in line_parser.tokenize(line)[0]:
        if not is_op:
            words.append(text)
            continue
        if words and (line[start - 1:start].strip() or line[end:end + 1].strip()) and has_secret(words):
            return True
        if text not in ";&":
            break   # what follows is for the shell
        words = []
    return False