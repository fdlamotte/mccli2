"""A command without conn is a session command, one with conn is a command of that connection.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import unittest

from mccli2 import kernel, commands
from mccli2 import interactive as fi
from mccli2.interactive import commands as interactive_commands, navigation   # registers `to`
from mccli2.helpers.errors import ERR_NO_CONNECTION, ERR_USAGE

class Box:
    pass

async def peek(box):
    return {"peeked": True}

kernel.register(peek, on=Box)

def session():
    s = kernel.MeshSession()
    s.add_connection(Box(), "a")
    return s

class Kernel(unittest.IsolatedAsyncioTestCase):
    async def test_conn_is_mandatory(self):
        s = session()   # even with a single connection
        res = await kernel.run(s, {"cmd": "peek"})
        self.assertEqual((res["error"], res["error_code"]), ("peek needs a conn", ERR_NO_CONNECTION))
        self.assertEqual((await kernel.run(s, {"cmd": "peek", "conn": "a"}))["conn"], "a")
        self.assertEqual((await kernel.run(s, {"cmd": "nosuch"}))["error_code"], ERR_USAGE)

    async def test_session_commands_take_no_conn(self):
        s = session()
        self.assertIn("error", await kernel.run(s, {"cmd": "help", "conn": "a"}))
        res = await kernel.run(s, {"cmd": "help", "of": "a"})
        self.assertIn("peek", [c["name"] for c in res["commands"]])

class Interactive(unittest.IsolatedAsyncioTestCase):
    async def test_help_and_to_are_typed_as_is_on_a_connection(self):
        s, shown = session(), []
        s.display_result = shown.append
        here = fi.Here(s, "a")
        navigation.here = here
        for line in ("help", "/help", "/a/help", "to /"):
            fi.process_line(here, line)
            await asyncio.sleep(0.02)
        for res in shown[:3]:
            self.assertEqual(res["req"]["of"], "a")
            self.assertLessEqual({"help", "to", "peek"}, {c["name"] for c in res["commands"] if not c["root"]})
        self.assertIsNone(here.conn)
        here.move("a")
        self.assertTrue({"help", "to", "peek"} <= {i for _, _, i in fi.candidates(here, "")})
