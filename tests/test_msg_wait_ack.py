"""msg -a waits for the delivery ack, over the real library and a fake companion.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import struct
import unittest
from unittest.mock import patch

from meshcore import MeshCore

from mccli2 import kernel, commands
from mccli2.helpers.errors import ERR_DEVICE, ERR_NO_REPLY, error_code
from mccli2.interactive import process_line, Here, navigation

BOB = {"public_key": "aa" * 32, "adv_name": "bob", "type": 1, "flags": 0, "out_path": "6a", "out_path_len": 1, "out_path_hash_mode": 0}

class Radio:
    """A companion as a transport of the library; `ack_on` is the attempt (from 1) that gets acknowledged."""
    def __init__(self):
        self.ack_on, self.sent = 1, []
        self.refuse_from = None   # the attempt from which sends are refused

    def set_reader(self, reader): self.reader = reader
    def set_disconnect_callback(self, callback): pass
    async def connect(self): return "fake"
    async def disconnect(self): pass

    def push(self, frame, delay=0.001):
        asyncio.get_running_loop().call_later(delay, lambda: asyncio.ensure_future(self.reader.handle_rx(frame)))

    def messages(self):
        return [d for d in self.sent if d[0] == 2]

    async def send(self, data):
        self.sent.append(bytes(data))
        if data[0] == 1:
            self.push(bytes([5, 1, 22, 22]) + bytes(56) + b"fake")
        elif data[0] == 2 and self.refuse_from and len(self.messages()) >= self.refuse_from:
            self.push(bytes([1, 2]))   # not found
        elif data[0] == 2:
            code = struct.pack("<I", len(self.messages()))
            self.push(bytes([6, 0]) + code + struct.pack("<I", 50))
            if len(self.messages()) == self.ack_on:
                self.push(bytes([0x82]) + code + struct.pack("<I", 20), 0.01)
        else:
            self.push(bytes([0]))

class WaitAck(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.radio = Radio()
        self.mc = MeshCore(self.radio)
        await self.mc.connect()
        self.addAsyncCleanup(self.mc.disconnect)
        self.mc._contacts = {BOB["public_key"]: dict(BOB)}
        self.sess, self.shown = kernel.MeshSession(), []
        self.sess.add_connection(self.mc, "cx")
        self.sess.display_result = self.shown.append

    async def msg(self, **params):
        return await kernel.run(self.sess, {"cmd": "msg", "conn": "cx", "node": "bob", "text": "hi", **params})

    async def test_acknowledged(self):
        res = await self.msg(wait_ack=True)
        self.assertEqual((res.get("mc_event_name"), error_code(res)), ("MSG_SENT", 0), res)
        self.assertEqual(len(self.radio.messages()), 1)

    async def test_sent_again_then_by_flood(self):
        self.radio.ack_on = 3
        res = await self.msg(wait_ack=True)
        self.assertEqual(error_code(res), 0, res)
        self.assertEqual([d[0] for d in self.radio.sent[1:]], [2, 2, 13, 2])   # 13: reset the path

    async def test_never_acknowledged(self):
        self.radio.ack_on = None
        res = await self.msg(wait_ack=True)
        self.assertEqual((res.get("error_code"), res.get("error")), (ERR_NO_REPLY, "no ack received"), res)
        self.assertEqual(len(self.radio.messages()), 3)

    async def test_a_prefix_that_is_no_contact(self):   # no path to reset
        self.radio.ack_on = None
        res = await self.msg(node="bb" * 6, wait_ack=True)
        self.assertEqual(res.get("error"), "no ack received", res)
        self.assertEqual([d[0] for d in self.radio.sent[1:] if d[0] != 4], [2, 2, 2])

    async def test_a_refused_send_is_the_error_of_the_companion(self):
        self.radio.refuse_from = 1
        res = await self.msg(wait_ack=True)
        self.assertEqual((res.get("error_code"), res.get("device_error_code")), (ERR_DEVICE, 2), res)
        self.assertEqual([d[0] for d in self.radio.sent[1:]], [2])   # not sent again, the path left alone

    async def test_refused_after_one_that_was_sent(self):
        self.radio.ack_on, self.radio.refuse_from = None, 2
        res = await self.msg(wait_ack=True)
        self.assertEqual(res.get("error"), "no ack received", res)
        self.radio.refuse_from = None
        self.assertEqual(error_code(await self.msg()), 0)

    async def test_without_wait_ack_it_is_sent_once(self):
        self.radio.ack_on = None
        res = await self.msg()
        self.assertEqual(error_code(res), 0, res)
        self.assertEqual(len(self.radio.messages()), 1)

    async def test_typed_in_a_chat(self):
        self.radio.ack_on = None
        here = navigation.here = Here(self.sess, "cx", "bob", {"cmd": "msg", "node": BOB["public_key"]})
        await process_line(here, './msg -a "are you there"')
        self.assertEqual(self.shown[-1].get("error"), "no ack received", self.shown)

    async def test_words_left_over_are_still_refused(self):
        here = navigation.here = Here(self.sess, "cx")
        with patch("builtins.print"):
            for line in ("msg bob hello world", "msg bob hello yes"):
                self.assertIsNone(process_line(here, line), line)
        self.assertEqual(self.radio.messages(), [])
