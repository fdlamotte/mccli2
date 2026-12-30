"""A command of ours that takes a secret is never sent to the CLI of a node.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import contextlib
import io
import unittest
from unittest.mock import AsyncMock

from meshcore import MeshCore

from mccli2 import kernel, commands
from mccli2.backend_mesh import MeshLink
from mccli2.backend_serial import SerialLink
from mccli2.interactive import process_line, Here

PW = "s3cretpw"

class NodeCli(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mc = MeshCore.__new__(MeshCore)   # no radio
        contact = {"adv_name": "rpt", "type": 2, "public_key": "aa" * 32}
        link = MeshLink(mc, contact, "cx")
        serial = SerialLink.__new__(SerialLink)   # no line
        link.cmd = serial.cmd = self.sent = AsyncMock(return_value="OK")
        self.sess = kernel.MeshSession()
        for name, con in (("cx", mc), ("rpt", link), ("ser", serial)):
            self.sess.add_connection(con, name)
        self.sess.display_result = lambda res: None

    async def typed(self, conn, line):
        """What is printed when `line` is typed on `conn`."""
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            process_line(Here(self.sess, conn), line)
            while self.sess.tasks:
                await asyncio.gather(*list(self.sess.tasks))
        return printed.getvalue()

    async def test_not_sent(self):
        for conn, line in (("rpt", f"connect rpt -p {PW}"), ("ser", f"connect rpt -p{PW}"),
                           ("ser", f"login {PW}"), ("cx", f"/rpt/connect rpt --password={PW}"),
                           ("rpt", f"CONNECT rpt {PW}"), ("rpt", f"ver ; connect rpt -p {PW}"),
                           ("rpt", f"add_channel family {PW}"), ("ser", f"add_channel family {PW}")):
            with self.subTest(conn=conn, line=line):
                printed = await self.typed(conn, line)
                self.assertIn("nothing sent", printed)
                self.assertNotIn(PW, printed)
                self.sent.assert_not_awaited()

    async def test_the_cli_of_the_node_is_still_reached(self):
        for line in (f"password {PW}", f'cmd "login {PW}"'):   # its own command, and one asked for
            await self.typed("rpt", line)
        self.assertEqual([c.args[0] for c in self.sent.await_args_list], [f"password {PW}", f"login {PW}"])

if __name__ == "__main__":
    unittest.main()
