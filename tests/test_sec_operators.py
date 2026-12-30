"""A password holding ; & | > must not be cut there and its rest run as a command or written to a file.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import contextlib
import io
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from mccli2 import kernel, commands
from mccli2.backend_mesh import MeshLink
from mccli2.interactive import commands as interactive_commands, navigation
from mccli2.interactive import process_line, Here
from mccli2.interactive.secret_lines import cut_secret

class Operators(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.link = MeshLink.__new__(MeshLink)
        self.link.contact = {"adv_name": "rpt"}
        self.link.cmd, self.link.login = AsyncMock(return_value="OK"), AsyncMock()
        self.link.mc = MagicMock()
        self.link.contact["public_key"] = "a1" * 32
        patcher = patch.object(MeshLink, "login", self.link.login)   # login makes its own link to the contact
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sess = kernel.MeshSession()
        self.sess.add_connection(self.link, "rpt")
        self.sess.display_result = lambda res: None
        self.here = Here(self.sess, "rpt")
        navigation.here = self.here

    async def type(self, line):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            process_line(self.here, line)
            await asyncio.sleep(0.05)
        return out.getvalue()

    async def test_cut_password_is_not_sent(self):
        for line in ("password abc;def", "password abc&def", "password abc|def", "password abc>no-such-dir/x",
                     "set guest.password abc;def", "/rpt/password abc;def", "login abc;def", "login -pabc;def",
                     "clock; password abc;def"):
            await self.refused(line)

    async def test_every_name_of_a_secret(self):
        for line in ("set bridge.secret abc;def", "set wifi.pwd abc|def", "set prv.key abc&def", "set pin 12;34",
                     "PASSWORD abc;def", "LOGIN abc;def", "SET Bridge.Secret abc;def", "./password abc;def",
                     "../password abc;def", "/rpt/set bridge.secret abc;def", "cmd set wifi.pwd abc;def",
                     "connect rpt name abc;def", "/rpt/connect rpt name abc;def", "connect rpt -pabc;def",
                     "connect ble:x --pin=12;34"):
            await self.refused(line)

    async def test_glued_on_one_side(self):
        for line in ("password |abc", "password ;abc", "password abc| def", "password abc; def", "password abc &def",
                     "login ;abc", "login| def", "login; clock", "connect rpt name ;abc", "set bridge.secret >abc",
                     "set guest.password abc>> x", "password ;;abc", "password abc;"):
            await self.refused(line)

    async def refused(self, line):
        with self.subTest(line):
            self.assertIn("quote", await self.type(line))
            self.link.cmd.assert_not_awaited()
            self.link.login.assert_not_awaited()

    async def test_quoted_or_spaced_still_work(self):
        await self.type('cmd "password abc;def"')
        self.link.cmd.assert_awaited_once_with("password abc;def")
        await self.type("login -p'abc;def'")
        self.link.login.assert_awaited_once_with("abc;def", 0.0)
        await self.type("login abc ; clock")
        self.assertEqual(self.link.login.await_args.args, ("abc", 0.0))
        self.link.cmd.assert_awaited_with("clock")

    def test_other_lines_are_not_refused(self):
        for line in ("set name x;reboot", "connect rpt; clock", "get name|cat", "login abc ; clock", "password abc & clock",
                     'cmd "password abc";clock', "help password;clock", "msg bob password;clock"):
            with self.subTest(line):
                self.assertFalse(cut_secret(line))