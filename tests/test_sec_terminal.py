"""Text written by other nodes must not drive the terminal.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import contextlib
import io
import unittest

from mccli2 import kernel, commands
from mccli2.interactive import commands as interactive_commands, navigation, prompt
from mccli2.interactive import process_line, formatter, Here

CLIPBOARD = "\x1b]52;c;ZXZpbA==\x07"   # OSC 52: writes the clipboard
BAD = ("\x1b]", "\x07", "\x1b[2J", "\x9b", "\r", "\u202e", "\u2066")
EVIL = f"x{CLIPBOARD}\x1b[2J\x9b2J\r\u202e\u2066y"

def shown(res):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        formatter.display_formatted(res)
    return out.getvalue()

class Terminal(unittest.IsolatedAsyncioTestCase):
    def assertClean(self, text):
        for bad in BAD:
            self.assertNotIn(bad, text)

    def test_replies_and_errors(self):
        for res in ({"req": {"cmd": "cmd"}, "text": EVIL},
                    {"req": {"cmd": "cli"}, "text": EVIL},
                    {"req": {"cmd": "login"}, "error": f"login to {EVIL} refused"},
                    {"req": {"cmd": "connect"}, "error": EVIL},
                    {"mc_event_name": "CONTACT_MSG_RECV", "name": EVIL, "text": EVIL}):
            with self.subTest(res.get("req", res)):
                out = shown(res)
                self.assertIn("x", out)
                self.assertClean(out.replace("\x1b[36m", "").replace("\x1b[0m", ""))

    def test_custom_formatter_gets_clean_text(self):
        formatter.add_formatter("mine", ".who.name, .list[0]")
        self.addCleanup(formatter.remove_formatter, "mine")
        self.assertClean(shown({"req": {"cmd": "mine"}, "who": {"name": EVIL}, "list": [EVIL]}))

    def test_lines_of_a_reply_are_kept(self):
        self.assertEqual(shown({"req": {"cmd": "cmd"}, "text": "one\ntwo \U0001F469\u200D\U0001F680"}),
                         "one\ntwo \U0001F469\u200D\U0001F680\n")

    def test_error_is_one_line(self):
        self.assertEqual(shown({"req": {"cmd": "login"}, "error": "login to a\n[cx] bob: forged refused"}).count("\n"), 1)

    def test_prompt(self):
        sess = kernel.MeshSession()
        sess.prompt = ("", prompt.compiled(r'"\(.conn)/\(.peer)> "'))   # no colors of its own: any escape would be theirs
        out = prompt.render(Here(sess, "cx", f"a\nb{EVIL}"))
        self.assertNotIn("\n", out)
        self.assertClean(out)

    async def test_complaint_about_a_line(self):
        sess = kernel.MeshSession()
        here = Here(sess, "cx", EVIL, {"node": "aa" * 32})
        sess.add_connection(object(), "cx")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            process_line(here, "./nosuch")
        self.assertIn("not a command", out.getvalue())
        self.assertClean(out.getvalue())