"""An answer on a serial line belongs to the command the node has just echoed.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import unittest
from unittest import mock

from mccli2 import backend_serial
from mccli2.backend_serial import SerialLink

class Node:
    """The other end of the line: answers each command with the (delay, bytes) scripted for it."""
    def __init__(self, reader, script):
        self.reader, self.script = reader, script
    def write(self, data):
        for delay, chunk in self.script.get(data.decode().rstrip("\r"), []):
            asyncio.get_running_loop().call_later(delay, self.reader.feed_data, chunk)
    def close(self):
        pass

class SerialReplies(unittest.IsolatedAsyncioTestCase):
    def link(self, script):
        reader, self.events = asyncio.StreamReader(), []
        link = SerialLink("ttyX", reader, Node(reader, script), self.events.append)
        link.muted = False
        self.addAsyncCleanup(link.disconnect)
        return link

    async def test_late_answer_is_not_the_next_commands(self):
        link = self.link({"get radio": [(0, b"get radio\r\n"), (0.3, b"  -> > 869.5\r\n")],
                          "get name": [(0.2, b"get name\r\n"), (0.22, b"  -> > hill\r\n")]})
        with mock.patch.object(backend_serial, "REPLY_WAIT", 0.25):
            with self.assertRaises(Exception):
                await link.cmd("get radio")
            self.assertEqual(await link.cmd("get name"), "> hill")   # the radio line came first, before the echo
        self.assertIn({"event": "line", "text": "  -> > 869.5"}, self.events)

    async def test_a_command_longer_than_the_nodes_buffer(self):
        text = "set owner.info " + "x" * 200
        link = self.link({text: [(0, text[:158].encode() + b"\r\n"), (0.01, b"  -> OK\r\n")]})
        self.assertEqual(await link.cmd(text), "OK")

    async def test_an_echo_cut_short_is_measured_in_bytes(self):
        text = "set owner.info " + "\u017c" * 71   # 157 bytes, 86 characters
        link = self.link({text: [(0, text.encode()[:151] + b"\r\n"), (0.01, b"  -> OK\r\n")]})
        self.assertEqual(await link.cmd(text), "OK")

    async def test_junk_left_in_the_nodes_buffer_before_our_command(self):
        link = self.link({"ver": [(0, b"<\x08ver\r\n"), (0.01, b"  -> v1.19\r\n")]})
        self.assertEqual(await link.cmd("ver"), "v1.19")
