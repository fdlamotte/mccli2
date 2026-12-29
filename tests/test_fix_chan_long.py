import asyncio
import unittest
from unittest.mock import patch

from meshcore.events import Event, EventType

from mccli2 import kernel, commands
from mccli2.interactive import process_line, Here, navigation, commands as interactive_commands
from mccli2.backend_serial import SerialLink
from test_chat import companion, contact

def serial():
    """A SerialLink without a line: what it would write is collected."""
    link = SerialLink.__new__(SerialLink)
    link.sent = []
    async def cmd(text):
        link.sent.append(text)
        return "ok"
    async def disconnect():
        pass
    link.cmd, link.disconnect = cmd, disconnect
    return link

class Typed(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mc, self.node, self.shown = companion(), serial(), []
        self.mc.commands.run_cli_command.return_value = Event(EventType.CLI_REPLY, {"text": ""})
        self.sess = kernel.MeshSession()
        self.sess.add_connection(self.mc, "cx")
        self.sess.add_connection(self.node, "ser")
        self.here = navigation.here = Here(self.sess, "cx")
        self.sess.display_result = self.shown.append

    async def type(self, *lines):
        with patch("builtins.print"):
            for line in lines:
                process_line(self.here, line)
                await asyncio.sleep(0.02)

    async def test_too_long_is_not_sent(self):
        self.mc._self_info = {"name": "me"}
        await self.type("to #test", "x" * 157, "\u017c" * 79)
        self.mc.commands.send_chan_msg.assert_not_awaited()
        self.assertEqual(len(self.shown), 3)   # to, and two errors

    async def test_the_longest_that_fits(self):
        self.mc._self_info = {"name": "me"}
        await self.type("to #test", "x" * 156)
        self.mc.commands.send_chan_msg.assert_awaited_once_with(1, "x" * 156)
