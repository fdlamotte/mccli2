"""The commands that restart or stop a node never answer: once echoed, they were taken.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import unittest
from unittest import mock

from mccli2 import backend_serial
from mccli2.backend_serial import SerialLink

class Node:
    """Echoes the line, and says nothing else."""
    def __init__(self, reader, echo=True):
        self.reader, self.echo = reader, echo
    def write(self, data):
        if self.echo:
            self.reader.feed_data(data.rstrip(b"\r") + b"\r\n")
    def close(self):
        pass

class SerialReboot(unittest.IsolatedAsyncioTestCase):
    async def run_cmd(self, text, echo=True):
        reader = asyncio.StreamReader()
        link = SerialLink("ttyX", reader, Node(reader, echo), lambda e: None)
        link.muted = False
        self.addAsyncCleanup(link.disconnect)
        with mock.patch.object(backend_serial, "REPLY_WAIT", 0.1):
            return await link.cmd(text)

    async def test_echoed_reboot(self):
        for text in ("reboot", "poweroff", "shutdown", "clkreboot"):
            self.assertEqual(await self.run_cmd(text), "", text)

    async def test_not_echoed_or_another_command(self):
        for text, echo in (("reboot", False), ("ver", True)):
            with self.assertRaises(Exception):
                await self.run_cmd(text, echo)
