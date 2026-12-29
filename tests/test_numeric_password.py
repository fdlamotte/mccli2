import unittest

from meshcore.events import Event, EventType

from mccli2 import kernel
from test_serial_line_break import session

class NumericPassword(unittest.IsolatedAsyncioTestCase):
    async def test_login_and_connect(self):
        for req in ({"cmd": "login", "conn": "c", "node": "rpt"}, {"cmd": "connect", "conn": "c", "node": "rpt", "name": "x"}):
            s, mc = session({"a": {"public_key": "bb" * 32, "adv_name": "rpt", "type": 2, "out_path_len": 0}})
            mc.commands.send_login_sync.return_value = Event(EventType.LOGIN_SUCCESS, {})
            res = await kernel.run(s, req | {"password": 1234})
            self.assertNotIn("error", res)
            self.assertEqual(mc.commands.send_login_sync.await_args.args[1], "1234")
