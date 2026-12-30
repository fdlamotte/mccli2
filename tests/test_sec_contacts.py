"""A message or a password must not go to a node other than the one meant.
Run: PYTHONPATH=src python -m unittest discover tests"""
import unittest
from unittest.mock import AsyncMock

from prompt_toolkit.formatted_text import ANSI, to_plain_text
from meshcore import MeshCore
from meshcore.events import Event, EventType

from mccli2 import kernel, commands

def contact(name, key, type=1):
    return {"adv_name": name, "type": type, "public_key": (key * 64)[:64], "out_path": "", "out_path_len": 0, "out_path_hash_mode": 0}

def plain(text):
    """A text as read on a terminal: without its colors."""
    return to_plain_text(ANSI(text))

def session(*contacts):
    mc = MeshCore.__new__(MeshCore)   # no radio: only what the commands use
    mc._contacts = {c["public_key"]: c for c in contacts}
    mc.ensure_contacts = AsyncMock()
    mc.commands = AsyncMock()
    mc.commands.send_msg.return_value = Event(EventType.MSG_SENT, {})
    sess = kernel.MeshSession()
    sess.add_connection(mc, "cx")
    return sess, mc

class Recipient(unittest.IsolatedAsyncioTestCase):
    async def refused(self, contacts, cmd):
        sess, mc = session(*contacts)
        res = await kernel.run(sess, {"conn": "cx", **cmd})
        self.assertIn("error", res)
        mc.commands.send_msg.assert_not_awaited()
        mc.commands.send_login_sync.assert_not_awaited()
        self.assertEqual(list(sess.connections), ["cx"])
        return res

    async def test_two_contacts_of_the_same_name(self):
        both = contact("Alice", "a1"), contact("alice", "b2")
        res = await self.refused(both, {"cmd": "msg", "node": "alice", "text": "secret"})
        self.assertIn("a1a1a1a1a1a1", res["error"])
        self.assertIn("b2b2b2b2b2b2", res["error"])

    async def test_password_is_not_sent_to_a_namesake(self):
        both = contact("Hill", "a1", 2), contact("Hill", "b2", 2)
        await self.refused(both, {"cmd": "connect", "node": "Hill", "password": "hunter2"})

    async def test_short_key_prefix_is_not_a_recipient(self):
        await self.refused([contact("stranger", "c4")], {"cmd": "msg", "node": "c", "text": "typo"})

    async def test_name_that_copies_a_key_prefix(self):
        both = contact("c0ffeec0ffee", "b2"), contact("friend", "c0ffee")
        await self.refused(both, {"cmd": "msg", "node": "c0ffeec0ffee", "text": "secret"})

    async def test_empty_name(self):
        await self.refused([contact("", "a1")], {"cmd": "msg", "node": "", "text": "secret"})

    async def test_one_match_still_works(self):
        sess, mc = session(contact("Alice", "a1"), contact("Bob", "b2"))
        for node in ("alice", "a1a1a1a1a1a1", "a1" * 32):
            res = await kernel.run(sess, {"conn": "cx", "cmd": "msg", "node": node, "text": "hi", "noack": True})
            self.assertNotIn("error", res)
            self.assertEqual(mc.commands.send_msg.await_args.args[0]["public_key"], "a1" * 32)