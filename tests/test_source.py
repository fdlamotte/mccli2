"""The source of a result is the connection of the command that gave it, whatever the line it was typed in.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import json
import os
import tempfile
import unittest

from mccli2 import kernel
from mccli2.interactive import process_line, Here

class Node:
    def __init__(self, name):
        self.name = name

async def whoami(node):
    return {"who": node.name}

async def boom(node):
    raise kernel.CmdError("boom")

async def srcroot(session):
    return {"root": True}

kernel.register(whoami, on=Node)
kernel.register(boom, on=Node)
kernel.register(srcroot, session=True)

def session(current="b"):
    s = kernel.MeshSession()
    for name in "abc":
        s.add_connection(Node(name.upper()), name)
    return Here(s, current)

class Source(unittest.IsolatedAsyncioTestCase):
    async def typed(self, line, current="b"):
        here, shown = session(current), []
        s = here.sess
        s.display_result = shown.append
        process_line(here, line)
        while s.tasks:
            await asyncio.gather(*list(s.tasks))
        return [(r.get("who") or r.get("root") or r.get("error"), r.get("source")) for r in shown]

    async def test_one_command(self):
        self.assertEqual(await self.typed("whoami"), [("B", "b")])
        self.assertEqual(await self.typed("/a/whoami"), [("A", "a")])

    async def test_each_result_of_a_line_has_the_connection_of_its_command(self):
        for line in ("/a/whoami ; /c/whoami", "/a/whoami & /c/whoami"):
            self.assertEqual(await self.typed(line), [("A", "a"), ("C", "c")], line)
        self.assertEqual(await self.typed("whoami ; /a/whoami ; /c/whoami"), [("B", "b"), ("A", "a"), ("C", "c")])

    async def test_root_commands_have_no_connection(self):
        self.assertEqual(await self.typed("/srcroot ; /a/whoami"), [(True, "-"), ("A", "a")])

    async def test_errors_say_where_they_come_from(self):
        self.assertEqual(await self.typed("/a/whoami ; /c/boom"), [("A", "a"), ("boom", "c")])
        self.assertEqual(await self.typed("/c/boom ; /a/whoami"), [("boom", "c")])    # stops at the first error

    async def test_what_goes_to_a_sink_has_them_too(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out.json")
            self.assertEqual(await self.typed(f"/a/whoami ; /c/whoami > {path}"), [])
            with open(path) as f:
                self.assertEqual([(r["who"], r["source"]) for r in map(json.loads, f)], [("A", "a"), ("C", "c")])

class Kernel(unittest.IsolatedAsyncioTestCase):
    async def test_source_is_only_there_if_asked_for(self):
        s = session().sess
        res = await kernel.run(s, [{"cmd": "whoami", "conn": "a"}, {"cmd": "whoami", "conn": "c", "source": "mine"}])
        self.assertEqual([{k: v for k, v in r.items() if k not in ("req", "conn")} for r in res],
                         [{"who": "A"}, {"who": "C", "source": "mine"}])
        res = await kernel.run(s, {"par": [{"cmd": "whoami", "conn": "a", "source": 1}, {"cmd": "boom", "conn": "a", "source": 2}]})
        self.assertEqual([r["source"] for r in res], [1, 2])    # errors too

if __name__ == "__main__":
    unittest.main()