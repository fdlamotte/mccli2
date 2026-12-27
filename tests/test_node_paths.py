"""/node/command: a command of a connection that is not the current one.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import unittest

from mccli2 import kernel
from mccli2.interactive import process_line, Here
from mccli2.helpers.completion import candidates
from mccli2.helpers.line_parser import split_word, after_first_word

class Node:
    def __init__(self, name):
        self.name = name

class Other:
    pass

async def ver(node):
    return {"ver": node.name}

async def flagged(node, who="", flag=False):
    return {}

async def cmd(node, text):
    return {"cli": node.name, "text": text}

async def root_cmd(session):
    return {"root": True}

kernel.register(ver, on=Node)
kernel.register(flagged, on=Node)
kernel.register(cmd, on=Node, fallback=True)
kernel.register(root_cmd, name="rootcmd", session=True)

def session():
    s = kernel.MeshSession()
    for name, con in (("a", Node("A")), ("b", Node("B")), ("My Repeater/1", Node("C")), ("other", Other())):
        s.add_connection(con, name)
    return s

class Words(unittest.TestCase):
    def test_split_word(self):
        self.assertEqual(split_word("ver"), (False, None, "ver"))
        self.assertEqual(split_word("/rootcmd"), (True, None, "rootcmd"))
        self.assertEqual(split_word("/b/ver"), (False, "b", "ver"))
        self.assertEqual(split_word("/My Repeater/1/ver"), (False, "My Repeater/1", "ver"))

    def test_after_first_word(self):
        self.assertEqual(after_first_word("ver  a b "), "a b")
        self.assertEqual(after_first_word('"/My Repeater/ver" x "y z"'), 'x "y z"')
        self.assertEqual(after_first_word("ver"), "")

class Run(unittest.IsolatedAsyncioTestCase):
    async def run_lines(self, *lines):
        s, shown = session(), []
        here = Here(s, "a")
        s.display_result = shown.append
        for line in lines:
            process_line(here, line)
        await asyncio.sleep(0.05)
        return shown

    async def test_node_path(self):
        shown = await self.run_lines("ver", "/b/ver", '"/My Repeater/1/ver"', "/b/ver ; ver")
        self.assertEqual([r["ver"] for r in shown], ["A", "B", "C", "B", "A"])

    async def test_unknown_connection_or_command_runs_nothing(self):
        self.assertEqual(await self.run_lines("/nosuch/ver", "/other/ver", "/unknown"), [])

    async def test_fallback_goes_to_that_node_without_its_prefix(self):
        shown = await self.run_lines("hello x y", "/b/hello x  y", "/b/hello")
        self.assertEqual([(r["cli"], r["text"]) for r in shown], [("A", "hello x y"), ("B", "hello x  y"), ("B", "hello")])

    async def test_root_command(self):
        self.assertEqual([r.get("root") for r in await self.run_lines("/rootcmd")], [True])

class Completion(unittest.TestCase):
    def texts(self, text):
        return sorted((c.text, ins) for c, start, ins in candidates(session(), text, "a"))

    def test_connections_after_a_slash(self):
        self.assertIn(("/b/", "/b/"), self.texts("/"))
        self.assertIn(("rootcmd", "/rootcmd"), self.texts("/"))
        self.assertIn(("/My Repeater/1/", "'/My Repeater/1/'"), self.texts("/My"))
        self.assertNotIn("/b/", [t for t, _ in self.texts("/b/")])    # not what is already typed

    def test_commands_of_a_node(self):
        self.assertEqual(self.texts("/b/v"), [("ver", "/b/ver")])
        self.assertEqual(self.texts("'/My Repeater/1/'v"), [("ver", "'/My Repeater/1/'ver")])   # as the completion wrote it, then v
        self.assertEqual(self.texts("/other/v"), [])             # nothing of that type
        self.assertEqual(self.texts("/nosuch/v"), [])

    def test_arguments_of_a_node_command_are_completed_for_that_node(self):
        self.assertIn(("flag", "--flag"), self.texts("/b/flagged --f"))
        seen = []
        kernel.COMMANDS[(Node, "flagged")].complete["who"] = lambda ctx: seen.append(ctx.conn) or ["x"]
        self.assertEqual(self.texts("/b/flagged "), [("x", "x")])
        self.assertEqual(seen, ["b"])                            # not the current connection

if __name__ == "__main__":
    unittest.main()
