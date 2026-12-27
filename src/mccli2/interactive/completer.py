"""Completion at the prompt: what can be typed from where the person is, and the prompt_toolkit adapter."""
import sys

from prompt_toolkit.completion import Completer, Completion

from .. import kernel
from ..helpers import completion
from ..helpers.introspect import usage
from .process import PREFIXES, COMMAND_STARTS, resolve, peer_commands

def candidates(here, text):
    """completion.candidates, from where the person is."""
    prefix = next((p for p in PREFIXES if text.startswith(p)), "")
    if here.peer and not prefix and not text.startswith(COMMAND_STARTS):
        return
    first, space, _ = text.partition(" ")
    try:
        level, _, on_peer = resolve(here, first)
    except ValueError:
        return
    rest = text[len(prefix):]
    if on_peer:
        if not space:
            commands = peer_commands(here) | {"to": kernel.COMMANDS[(None, "to")]}
            for name, command in sorted(commands.items()):
                if name.startswith(rest):
                    yield completion.Candidate(name, usage(command)), 0, prefix + name
        return
    for c, start, insert in completion.candidates(here.sess, rest, level.conn):
        yield c, start + len(prefix), insert

class MeshCompleter(Completer):
    """ Prompt toolkit adapter of helpers.completion """
    def __init__(self, sess, candidates=candidates):
        self.sess, self.candidates = sess, candidates

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        try:
            found = list(self.candidates(self.sess, text))
        except Exception as e:  # completion is a convenience: a failing provider must not take the prompt down...
            print(f"completion failed: {e!r}", file=sys.stderr)   # ...but must not fail silently either
            return
        for c, at, insert in found:
            yield Completion(insert, start_position=at - len(text), display=c.text, display_meta=c.meta)
