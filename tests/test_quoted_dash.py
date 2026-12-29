import asyncio
import unittest
from unittest.mock import patch

from meshcore.events import Event, EventType

from mccli2 import kernel, commands
from mccli2.interactive import process_line, Here, navigation, commands as interactive_commands
from mccli2.backend_serial import SerialLink
from mccli2.helpers import line_parser
from mccli2.interactive.secret_lines import has_secret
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

    async def test_quoted_dash_is_text(self):
        await self.type('msg bob "-5 outside"', "msg bob '-)'", 'msg bob "--cmd=advert"')
        self.assertEqual([c.args[1] for c in self.mc.commands.send_msg.await_args_list],
                         ["-5 outside", "-)", "--cmd=advert"])

    async def test_in_a_chat_command(self):
        await self.type("to bob", './msg "-5"')
        self.assertEqual(self.mc.commands.send_msg.await_args.args[1], "-5")

    async def test_completion_of_a_name_that_starts_with_a_dash(self):
        from mccli2.interactive import candidates
        c = contact("-x", 1, "dd")
        self.mc._contacts[c["public_key"]] = c
        inserts = [i for _, _, i in candidates(self.here, "msg ")]
        self.assertIn("'-x'", inserts)
        await self.type("msg '-x' hi")
        self.assertEqual(self.mc.commands.send_msg.await_args.args[0]["adv_name"], "-x")

    async def test_password_of_a_node_with_a_quoted_dash_name(self):
        self.mc.commands.send_login_sync.return_value = Event(EventType.LOGIN_SUCCESS, {})
        node = contact("-a", 2, "dd")
        self.mc._contacts[node["public_key"]] = node
        line = "login '-a' hunter2"
        await self.type(line)
        to, password = self.mc.commands.send_login_sync.await_args.args[:2]
        self.assertEqual((to["adv_name"], password), ("-a", "hunter2"))
        self.assertNotIn("hunter2", repr(self.shown))
        self.assertTrue(has_secret(line_parser.parse_line(line)[0][0][0][1]))

    async def test_a_password_option_quoted_as_a_whole_is_refused(self):
        for line in ('connect rpt "-phunter2"', "connect rpt '--password=hunter2'", 'login bob "-phunter2"'):
            with patch("builtins.print") as out:
                self.assertIsNone(process_line(self.here, line), line)
            self.assertNotIn("hunter2", repr(out.call_args_list))
            self.assertTrue(has_secret(line_parser.parse_line(line)[0][0][0][1]), line)
        self.mc.commands.send_login_sync.assert_not_awaited()
        self.assertEqual(list(self.sess.connections), ["cx", "ser"])

    async def test_the_hint_is_how_the_option_is_written(self):
        for line, hint in (('login bob "-phunter2"', '-p"..."'), ('/connect x "--pin=1234"', '--pin="..."')):
            with patch("builtins.print") as out:
                process_line(self.here, line)
            self.assertIn(f"write {hint}", out.call_args.args[0], line)

