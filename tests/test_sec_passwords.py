"""Passwords must not come back in results (stdout, logs, files of "out").
Run: PYTHONPATH=src python -m unittest discover tests"""
import json
import unittest
from unittest.mock import AsyncMock

from meshcore import MeshCore
from meshcore.events import Event, EventType

from mccli2 import kernel, commands
from mccli2.backend_mesh import MeshLink

PW = "s3cretpw"

def contact(name):
    return {"adv_name": name, "type": 2, "public_key": "aa" * 32, "out_path": "", "out_path_len": 0, "out_path_hash_mode": 0}

class Passwords(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mc = MeshCore.__new__(MeshCore)   # no radio
        mc._contacts = {"aa" * 32: contact("rpt")}
        mc.ensure_contacts = AsyncMock()
        mc.commands = AsyncMock()
        mc.commands.run_cli_command.return_value = Event(EventType.CLI_REPLY, {"text": "OK"})
        mc.commands.send_login_sync.return_value = Event(EventType.LOGIN_SUCCESS, {})
        self.link = MeshLink(mc, contact("rpt"), "cx")
        self.link.cmd = AsyncMock(return_value=f"password now: {PW}")   # what the repeater firmware answers
        self.sess = kernel.MeshSession()
        self.sess.add_connection(mc, "cx")
        self.sess.add_connection(self.link, "rpt")

    async def hidden(self, cmd):
        res = await kernel.run(self.sess, cmd)
        self.assertNotIn("error", res)
        self.assertNotIn(PW, json.dumps(res))

    async def test_cli_line(self):
        await self.hidden({"conn": "rpt", "cmd": "cmd", "args": [f"password {PW}"]})
        self.link.cmd.assert_awaited_with(f"password {PW}")   # sent as is
        await self.hidden({"conn": "rpt", "cmd": "cmd", "text": f"set guest.password {PW}"})
        await self.hidden({"conn": "cx", "cmd": "cli", "args": [f"password {PW}"]})

    async def test_positional_password(self):
        await self.hidden({"conn": "rpt", "cmd": "login", "args": [PW]})
        await self.hidden({"conn": "cx", "cmd": "connect", "args": ["rpt", "other", PW]})

    async def test_refused_request(self):
        res = await kernel.run(self.sess, {"cmd": "login", "args": [PW]})
        self.assertIn("error", res)
        self.assertNotIn(PW, json.dumps(res))

    async def test_length_of_the_new_password_is_told(self):
        res = await kernel.run(self.sess, {"conn": "rpt", "cmd": "cmd", "args": [f"password {PW}"]})
        self.assertEqual(res["text"], f"password now: *** ({len(PW)} characters)")

    async def test_secret_that_fits_no_parameter(self):
        for cmd in ({"conn": "rpt", "cmd": "login", "passwrd": PW},
                    {"conn": "cx", "cmd": "connect", "args": ["rpt", "other", "x", PW]},
                    {"conn": "rpt", "cmd": "login", "args": PW},
                    {"conn": "cx", "cmd": "connect", "node": "rpt", "args": [PW]}):
            with self.subTest(cmd):
                res = await kernel.run(self.sess, cmd)
                self.assertNotIn(PW, json.dumps(res))
                self.assertEqual(res["req"], {"cmd": cmd["cmd"], "conn": cmd["conn"]})

    async def test_only_the_command_and_connection_are_echoed(self):
        res = await kernel.run(self.sess, {"conn": "cx", "cmd": "cli", "args": ["get name"]})
        self.assertEqual(res["req"], {"cmd": "cli", "conn": "cx"})

    async def test_tag_is_echoed_and_not_a_parameter(self):
        res = await kernel.run(self.sess, [{"conn": "cx", "cmd": "cli", "args": ["get name"], "tag": 7},
                                           {"conn": "rpt", "cmd": "login", "args": [PW], "tag": {"id": "b"}},
                                           {"cmd": "nosuch", "tag": "c"}])
        self.assertNotIn("error", res[1])
        self.assertEqual([r["req"]["tag"] for r in res], [7, {"id": "b"}, "c"])