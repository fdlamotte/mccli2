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

    async def test_name_already_known_does_not_wait_for_the_radio(self):
        lock = self.sess.connections["cx"][1]
        async with lock:   # a command is pending
            await self.type("to bob", "secret")
        await asyncio.sleep(0.02)
        self.mc.commands.run_cli_command.assert_not_awaited()
        self.assertEqual([c.args[1] for c in self.mc.commands.send_msg.await_args_list], ["secret"])

    async def test_lines_are_refused_while_the_move_waits(self):
        await self.type("to bob")
        self.mc._contacts = {}   # nothing loaded: the radio has to be asked
        lock = self.sess.connections["cx"][1]
        async with lock:
            await self.type("to #test", "for the channel")
        await asyncio.sleep(0.02)
        self.mc.commands.send_msg.assert_not_awaited()      # not to bob
        self.mc.commands.run_cli_command.assert_not_awaited()
        self.assertEqual(self.here.peer, "#test")
        await self.type("now it goes")
        self.mc.commands.send_chan_msg.assert_awaited_once_with(1, "now it goes")
