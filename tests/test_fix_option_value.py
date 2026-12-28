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

    async def test_password_after_a_space(self):
        await self.type("connect rpt -p hunter2", "connect rpt --password hunter2")
        self.mc.commands.send_login_sync.assert_not_awaited()
        self.assertNotIn("hunter2", self.sess.connections)

    async def test_glued_and_flags_still_work(self):
        self.mc.commands.send_login_sync.return_value = Event(EventType.LOGIN_SUCCESS, {})
        self.mc.commands.send_advert.return_value = Event(EventType.OK, {})
        await self.type("connect rpt -phunter2", "/to /cx", "advert -f")
        self.assertEqual(self.mc.commands.send_login_sync.await_args.args[1], "hunter2")
        self.mc.commands.send_advert.assert_awaited_once_with(True)
