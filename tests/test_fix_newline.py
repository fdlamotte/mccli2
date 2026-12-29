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

    async def test_pasted_lines_are_not_joined(self):
        await self.type("set name a\nreboot", "advert\r\nreboot")
        self.mc.commands.run_cli_command.assert_not_awaited()
        self.mc.commands.send_advert.assert_not_awaited()

    async def test_final_and_quoted_newlines(self):
        await self.type('msg bob "a\nb"\n')
        self.assertEqual(self.mc.commands.send_msg.await_args.args[1], "a\nb")
