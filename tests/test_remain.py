import unittest
from unittest.mock import patch

from mccli2 import commands, kernel
from mccli2.interactive import process_line, Here
from mccli2.helpers.introspect import usage


async def plain(first, second=None):
    pass


async def greedy(first, *, remain=()):
    pass


def parse(line):
    """The command dict `line` gives (None if it is refused), and what was printed."""
    sess, got = kernel.MeshSession(), []

    def spawn(coro):
        got.append(coro.cr_frame.f_locals["cmd"]["seq"][0]["par"][0])
        coro.close()
    sess.spawn = spawn
    with patch("builtins.print") as out:
        process_line(Here(sess), line)
    return (got[0] if got else None), str(out.call_args)


class RemainTest(unittest.TestCase):
    def setUp(self):
        patcher = patch.dict(kernel.COMMANDS)
        patcher.start()
        self.addCleanup(patcher.stop)
        kernel.register(plain)
        kernel.register(greedy)

    def test_refused_by_default(self):
        cmd, printed = parse("plain a b c d")
        self.assertIsNone(cmd)
        self.assertIn("unexpected arguments: c d", printed)

    def test_caught_by_the_command(self):
        cmd, _ = parse("greedy a b c")
        self.assertEqual((cmd["first"], cmd["remain"]), ("a", ["b", "c"]))
        self.assertNotIn("remain", usage(greedy))

    def test_parameter_filled_by_option_is_skipped(self):
        cmd, _ = parse("plain --first=x y")
        self.assertEqual((cmd["first"], cmd["second"]), ("x", "y"))
        cmd, printed = parse("plain --first=x y z")
        self.assertIsNone(cmd)
        self.assertIn("unexpected arguments: z", printed)
