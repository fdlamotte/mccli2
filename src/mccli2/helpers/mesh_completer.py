import sys

from prompt_toolkit.completion import Completer, Completion

from .completion import candidates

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