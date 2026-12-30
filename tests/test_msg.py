"""msg: waiting for the ack, retries, reset of the path.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import unittest
from unittest.mock import AsyncMock

from meshcore.events import Event, EventType, EventDispatcher

from mccli2 import kernel, commands
from mccli2.interactive import process_line, Here

class Radio:
    """A companion that acks the attempts in `acks`."""
    def __init__(self, acks=()):
        self.acks, self.dispatcher, self.notified = set(acks), EventDispatcher(), []
        self.bob = {"adv_name": "bob", "public_key": "aa" * 32, "type": 1, "out_path": "11", "out_path_len": 1}
        self.contacts = {self.bob["public_key"]: self.bob}
        self.commands = AsyncMock()
        self.commands.send_msg.side_effect = self.send_msg
        self.commands.reset_path.return_value = Event(EventType.OK, {})
        self.notify = self.notified.append

    def subscribe(self, *args):
        return self.dispatcher.subscribe(*args)

    async def send_msg(self, contact, text, timestamp=None, attempt=0):
        code = bytes([attempt] * 4)
        if attempt in self.acks:
            await self.dispatcher.dispatch(Event(EventType.ACK, {}, {"code": code.hex()}))
        return Event(EventType.MSG_SENT, {"expected_ack": code, "suggested_timeout": 10})

class Msg(unittest.IsolatedAsyncioTestCase):
    async def run_msg(self, mc, **params):
        await mc.dispatcher.start()
        sess = kernel.MeshSession()
        sess.add_connection(mc, "cx")
        kernel.COMMANDS.setdefault((Radio, "msg"), kernel.COMMANDS[(commands.base.MeshCore, "msg")])
        res = await kernel.run(sess, {"cmd": "msg", "conn": "cx", "node": "bob", "text": "hi", **params})
        await mc.dispatcher.stop()
        return res

    async def test_acked(self):
        mc = Radio([0])
        self.assertNotIn("error", await self.run_msg(mc))
        self.assertEqual(mc.notified, [])

    async def test_no_ack_is_an_error(self):
        mc = Radio()
        res = await self.run_msg(mc)
        self.assertEqual((res["error_code"], mc.commands.send_msg.await_count), (5, 1))
        self.assertEqual(mc.notified, [])

    async def test_retries_then_flood(self):
        mc = Radio()
        res = await self.run_msg(mc, retries=3)
        self.assertIn("after 4 attempts", res["error"])
        self.assertEqual([(e["attempt"], e["flood"]) for e in mc.notified], [(2, False), (3, True), (4, True)])
        mc.commands.reset_path.assert_awaited_once()
        self.assertEqual(mc.bob["out_path_len"], -1)
        self.assertEqual(len({c.args[2] for c in mc.commands.send_msg.await_args_list}), 1)   # one timestamp

    async def test_acked_on_a_retry(self):
        mc = Radio([1])
        self.assertNotIn("error", await self.run_msg(mc, retries=3))
        self.assertEqual(mc.commands.send_msg.await_count, 2)
        mc.commands.reset_path.assert_not_awaited()

    async def test_noack(self):
        mc = Radio()
        self.assertNotIn("error", await self.run_msg(mc, noack=True, retries=3))
        self.assertEqual(mc.commands.send_msg.await_count, 1)

    async def test_typed(self):
        mc = Radio([0])
        sess, sent = kernel.MeshSession(), []
        sess.add_connection(mc, "cx")
        sess.display_result = lambda res: None
        here = Here(sess, "cx")
        kernel.COMMANDS.setdefault((Radio, "msg"), kernel.COMMANDS[(commands.base.MeshCore, "msg")])
        async def run(sess, cmd):
            sent.append(cmd["seq"][0]["par"][0])
        original, kernel.run = kernel.run, run
        try:
            for line in ("msg bob hi", "msg bob hi -r0 -a1 -t2.5 -n"):
                await process_line(here, line)
        finally:
            kernel.run = original
        self.assertEqual(sent[0]["retries"], 3)
        self.assertEqual([sent[1][k] for k in ("retries", "floodAfter", "timeout", "noack")], [0, 1, 2.5, True])
