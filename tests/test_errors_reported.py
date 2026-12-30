"""A command that failed says so: a CLI's error reply, a login that did not get in, a channel list cut short.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import AsyncMock, Mock

from meshcore import MeshCore
from meshcore.events import Event, EventType

from mccli2 import kernel, commands
from mccli2.backend_companion import get_channels
from mccli2.backend_mesh import MeshLink
from mccli2.commands.connect import attach_companion
from mccli2.helpers.errors import CmdError, ERR_DEVICE, ERR_NO_REPLY, error_code
from mccli2.interactive.formatter import display_formatted
from mccli2.interactive.navigation import find_peer

RPT = {"public_key": "cc" * 32, "adv_name": "rpt", "type": 2, "out_path": "", "out_path_len": -1, "out_path_hash_mode": 0}

def companion():
    mc = MeshCore.__new__(MeshCore)   # no radio: only what the commands use
    mc._contacts = {c["public_key"]: c for c in (RPT, {**RPT, "public_key": "aa" * 32, "adv_name": "rpt2", "type": 1},
                                               {**RPT, "public_key": "dd" * 32, "adv_name": "#family", "type": 1})}
    mc.ensure_contacts = AsyncMock()
    mc.commands = AsyncMock()
    sess = kernel.MeshSession()
    sess.add_connection(mc, "cx")
    return sess, mc

class CliReplies(unittest.IsolatedAsyncioTestCase):
    async def run_cli(self, event):
        sess, mc = companion()
        mc.commands.run_cli_command.return_value = event
        return await kernel.run(sess, {"cmd": "cli", "conn": "cx", "text": "rebot"})

    async def test_companion(self):
        for reply in ("Unknown command", "Err - bad params", "ERR: bad pubkey", "unknown config: foo"):
            res = await self.run_cli(Event(EventType.CLI_REPLY, {"text": reply}))
            self.assertEqual((res.get("error_code"), res.get("error")), (ERR_DEVICE, reply))
        res = await self.run_cli(Event(EventType.CLI_REPLY, {"text": "> Errol"}))
        self.assertEqual(res.get("text"), "> Errol")
        self.assertNotIn("error", res)

    async def test_firmware_without_cli_commands(self):
        res = await self.run_cli(Event(EventType.ERROR, {"error_code": 1, "code_string": "ERR_CODE_UNSUPPORTED_CMD"}))
        self.assertEqual(res.get("error_code"), ERR_DEVICE, res)
        self.assertIn("firmware", res["error"])

    async def test_node(self):
        sess, mc = companion()
        link = MeshLink(mc, RPT, "cx")
        link.cmd = AsyncMock(return_value="Unknown command")
        sess.add_connection(link, "rpt")
        res = await kernel.run(sess, {"cmd": "cmd", "conn": "rpt", "text": "rebot"})
        self.assertEqual(res.get("error_code"), ERR_DEVICE, res)

class Connect(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sess, self.mc = companion()
        self.mc.commands.send_login_sync.return_value = Event(EventType.LOGIN_FAILED, {})

    def connect(self, **params):
        return {"cmd": "connect", "conn": "cx", "node": "rpt", **params}

    async def test_wrong_password_stops_a_list_of_commands(self):
        res = await kernel.run(self.sess, [self.connect(password="bad"), {"cmd": "infos", "conn": "cx"}])
        self.assertEqual((len(res), error_code(res)), (1, ERR_DEVICE), res)
        self.assertIn("rpt", self.sess.connections)   # connected all the same: `login` can be tried again
        with redirect_stdout(io.StringIO()) as out:
            display_formatted(res[0])
        self.assertIn("connected to rpt", out.getvalue())
        self.assertNotIn("could not connect", out.getvalue())

    async def test_no_password_given(self):
        res = await kernel.run(self.sess, self.connect())
        self.assertEqual(error_code(res), 0, res)

    async def test_channels_that_cannot_be_read_do_not_stop_connecting_a_companion(self):
        mc = companion()[1]
        mc.subscribe = Mock()
        mc.commands.get_channel.return_value = Event(EventType.ERROR, {"reason": "no_event_received"})
        sess = kernel.MeshSession()
        sess.preload_contacts = True
        await attach_companion(sess, mc, "cy")
        self.assertIn("cy", sess.connections)

def slot(idx):
    return Event(EventType.CHANNEL_INFO, {"channel_idx": idx, "channel_name": f"#{idx}", "channel_secret": bytes(16)})

NOT_FOUND = Event(EventType.ERROR, {"error_code": 2, "code_string": "ERR_CODE_NOT_FOUND"})
BUSY = Event(EventType.ERROR, {"error_code": 4, "code_string": "ERR_CODE_BAD_STATE"})

class To(unittest.IsolatedAsyncioTestCase):
    """`to` while the channels cannot be read."""
    def setUp(self):
        self.sess, self.mc = companion()
        self.mc.commands.get_channel.return_value = Event(EventType.ERROR, {"reason": "no_event_received"})

    async def test_a_contact_can_still_be_talked_to(self):
        peer, send = await find_peer(self.sess, "cx", "rpt2")
        self.assertEqual((peer, send["cmd"]), ("rpt2", "msg"))

    async def test_a_hash_name_is_not_taken_for_a_contact(self):
        with self.assertRaises(CmdError):
            await find_peer(self.sess, "cx", "#family")

class Channels(unittest.IsolatedAsyncioTestCase):
    def radio(self, *answers):
        sess, mc = companion()
        mc.commands.get_channel.side_effect = answers
        return mc

    async def test_stray_error_is_asked_again(self):
        mc = self.radio(slot(0), BUSY, slot(1), NOT_FOUND)
        self.assertEqual([c["channel_idx"] for c in await get_channels(mc)], [0, 1])

    async def test_reply_about_another_slot_is_asked_again(self):
        mc = self.radio(slot(0), slot(0), slot(1), NOT_FOUND)
        self.assertEqual([c["channel_idx"] for c in await get_channels(mc)], [0, 1])

    async def test_incomplete_list_is_not_kept(self):
        for answers, code, asked in (([BUSY] * 6, ERR_DEVICE, 7),
                                     ([Event(EventType.ERROR, {"reason": "no_event_received"})], ERR_NO_REPLY, 2)):
            mc = self.radio(slot(0), *answers)
            with self.assertRaises(CmdError) as raised:
                await get_channels(mc)
            self.assertEqual((raised.exception.code, mc.commands.get_channel.await_count), (code, asked))
            self.assertFalse(hasattr(mc, "channels"))
