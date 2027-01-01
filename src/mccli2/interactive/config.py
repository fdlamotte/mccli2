"""The configuration directory of the interactive mode: its history and its init script."""
import os
import sys
from pathlib import Path

from prompt_toolkit.history import FileHistory, InMemoryHistory

from ..helpers import line_parser
from .secret_lines import has_secret, has_cli_secret, cut_secret

def config_dir():
    """~/.config/mccli2 on Linux ($XDG_CONFIG_HOME is followed), ~/.mccli2 elsewhere."""
    if sys.platform.startswith("linux"):
        xdg = os.environ.get("XDG_CONFIG_HOME", "")
        return (Path(xdg) if os.path.isabs(xdg) else Path.home() / ".config") / "mccli2"
    return Path.home() / ".mccli2"

def holds_secret(line):
    """Whether a typed line carries a password, a pin or a channel key."""
    words = []
    for text, _, _, is_op in [*line_parser.tokenize(line)[0], (";", 0, 0, True)]:
        if not is_op:
            words.append(text)
            continue
        if len(words) > 1 and (has_secret(words) or has_cli_secret(words)):   # a command alone (login) says nothing
            return True
        words = []
    return cut_secret(line)

class History(FileHistory):
    """The history kept in a file. A line with a secret is only remembered until the program ends."""
    def store_string(self, string):
        if holds_secret(string):
            return
        try:
            super().store_string(string)
        except OSError:
            pass   # the history is not worth stopping for

def open_history(directory):
    path = directory / "history"
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_APPEND, 0o600))   # messages are private
    except OSError as e:
        print(f"history not saved: {e}")
        return InMemoryHistory()
    return History(str(path))

def init_lines(directory, script=None):
    """The lines of the init script, without blank lines and # comments. `script`: the file asked for,
    which has to be readable; else the init file of `directory`, and none if there is no such file."""
    path = Path(script).expanduser() if script is not None else directory / "init"
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as e:
        if script is not None:
            raise ValueError(f"init script not read: {e}")
        if not isinstance(e, FileNotFoundError):
            print(f"init script not read: {e}")
        return []
    return [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
