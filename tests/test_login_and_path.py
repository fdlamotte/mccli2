"""login's timeout, and the path shown in the prompt.
Run: PYTHONPATH=src python -m unittest discover tests"""
import unittest
from unittest.mock import AsyncMock, MagicMock

from meshcore import EventType

from mccli2 import kernel
from mccli2.backend_mesh import MeshLink
from mccli2.interactive import Here, prompt

def contact(**kw):
    return {"public_key": "a1" * 32, "adv_name": "rep", "out_path": "", "out_path_len": -1,
            "out_path_hash_mode": 0, **kw}
from test_sec_contacts import plain

class Login(unittest.IsolatedAsyncioTestCase):
    async def test_timeout(self):
        mc, c = MagicMock(), contact()
        mc.commands.reset_path = AsyncMock()
        mc.commands.send_login_sync = AsyncMock(return_value=MagicMock(type=EventType.LOGIN_SUCCESS))
        await MeshLink(mc, c, "cx").login("pw", 30.0)
        mc.commands.send_login_sync.assert_awaited_once_with(c, "pw", timeout=30.0)

class Prompt(unittest.TestCase):
    def test_path(self):
        self.assertEqual(prompt.path_of(contact()), None)
        self.assertEqual(prompt.path_of(contact(out_path_len=0)), "0")
        self.assertEqual(prompt.path_of(contact(out_path="b2c3d4e5", out_path_len=2, out_path_hash_mode=1)), "b2d4")

    def test_link(self):
        mc, sess = MagicMock(), kernel.MeshSession()
        mc.get_contact_by_key_prefix.return_value = contact(out_path="b2", out_path_len=1)
        sess.add_connection(MeshLink(mc, contact(), "cx"), "rep")
        self.assertEqual(plain(prompt.render(Here(sess, "rep"))), "rep|b2> ")

if __name__ == "__main__":
    unittest.main()