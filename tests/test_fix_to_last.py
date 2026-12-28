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

    async def test_nothing_after_to(self):
        self.here.move("ser")
        await self.type("to /cx ; reboot", "to /cx & reboot")
        self.assertEqual(self.node.sent, [])
        self.assertEqual(self.here.conn, "ser")

    async def test_chat_message_starting_with_to_runs_nothing(self):
        await self.type("to bob")
        with patch("mccli2.kernel.asyncio.create_subprocess_shell") as shell:
            await self.type("to me & reboot", "to me ; reboot", "to be | turned off")
        shell.assert_not_called()
        self.mc.commands.run_cli_command.assert_not_awaited()

    async def test_to_may_end_a_line(self):
        self.here.move("ser")
        await self.type("ver ; to /cx")
        self.assertEqual((self.node.sent, self.here.conn), (["ver"], "cx"))
