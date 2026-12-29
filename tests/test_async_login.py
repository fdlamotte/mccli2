"""login -a, and the answers to logins that no command is waiting for.
Run: PYTHONPATH=src python -m unittest discover tests"""
import unittest
from unittest.mock import AsyncMock, MagicMock

from meshcore import EventType
from meshcore.events import Event

from mccli2.backend_mesh import MeshLink, login_listener
from mccli2.commands.contact import login
from mccli2.helpers.errors import CmdError
from mccli2.interactive import formatter

def link(mc, key="a1", name="rep"):
    return MeshLink(mc, {"public_key": key * 32, "adv_name": name}, "cx")

def node(mc, key="a1", name="rep"):
    return mc, link(mc, key, name).contact

def answer(type=EventType.LOGIN_SUCCESS, key="a1"):
    return Event(type, {"pubkey_prefix": key * 6})

class AsyncLogin(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mc, self.events = MagicMock(), []
        self.mc.get_contact_by_key_prefix.side_effect = lambda p: {"adv_name": "rep" if p[:2] == "a1" else "other"}
        self.mc.commands.reset_path = AsyncMock()
        self.mc.commands.send_login = AsyncMock(return_value=Event(EventType.MSG_SENT, {}))
        self.listen = login_listener(self.mc, self.events.append)

    async def test_sent_then_answered(self):
        self.assertEqual(await login(*node(self.mc), "pw", nowait=True), {"login": "sent", "node": "rep"})
        self.listen(answer())
        self.assertEqual(self.events, [{"event": "login", "node": "rep", "ok": True, "is_admin": False}])

    async def test_second_login_drops_the_first(self):
        await login(*node(self.mc), nowait=True)
        res = await login(*node(self.mc, "b2", "other"), nowait=True)
        self.assertEqual(res["dropped"], "rep")

    async def test_waited_for_is_not_told_twice(self):
        async def send(*args, **kwargs):
            self.listen(answer())
            return answer()
        self.mc.commands.send_login_sync = send
        await link(self.mc).login()
        self.assertEqual(self.events, [])

    async def test_refused(self):
        async def send(*args, **kwargs):   # the library only waits for a success
            self.listen(answer(EventType.LOGIN_FAILED))
        self.mc.commands.send_login_sync = send
        with self.assertRaisesRegex(CmdError, "refused"):
            await link(self.mc).login()

    async def test_late_after_timeout(self):
        self.mc.commands.send_login_sync = AsyncMock(return_value=None)
        with self.assertRaisesRegex(CmdError, "no answer"):
            await link(self.mc).login()
        self.listen(answer())
        self.assertTrue(self.events[0]["ok"])

    def test_formats(self):
        for res in ({"event": "login", "node": "rep", "ok": False}, {"login": "sent", "node": "rep"}):
            self.assertIn("rep", formatter.jq_formatter(formatter.FORMATTERS["login"])(res))

if __name__ == "__main__":
    unittest.main()
