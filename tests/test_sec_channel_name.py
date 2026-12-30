"""A contact cannot take the name of a channel: contact names are chosen by whoever advertises.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import unittest
from unittest.mock import AsyncMock, Mock

from meshcore import MeshCore
from meshcore.events import Event, EventType

from mccli2 import kernel, commands
from mccli2.interactive import commands as interactive_commands, navigation   # registers `to`
from mccli2.interactive import process_line, Here

def contact(name, key, type=1):
    return {"adv_name": name, "type": type, "public_key": key * 32, "out_path": "", "out_path_len": 0, "out_path_hash_mode": 0}

class Channel(unittest.IsolatedAsyncioTestCase):
    async def chat(self, contacts, name, text):
        mc = MeshCore.__new__(MeshCore)   # no radio: only what the commands use
        mc._contacts = {c["public_key"]: c for c in contacts}
        mc.channels = [{"channel_idx": 0, "channel_name": "Public"}, {"channel_idx": 1, "channel_name": "#test"}]
        mc.ensure_contacts = AsyncMock()
        mc.commands = AsyncMock()
        mc.commands.send_msg.return_value = mc.commands.send_chan_msg.return_value = Event(
            EventType.MSG_SENT, {"expected_ack": b"ack!", "suggested_timeout": 1000})
        def subscribe(type, callback):   # the ack is there at once
            callback(Event(type, {}, {"code": b"ack!".hex()}))
            return Mock()
        mc.subscribe = subscribe
        sess = kernel.MeshSession()
        sess.add_connection(mc, "cx")
        sess.display_result = lambda res: None
        navigation.here = here = Here(sess, "cx")
        for line in (f"to {name}", text):
            process_line(here, line)
            await asyncio.sleep(0.02)
        return mc

    async def test_contact_named_like_a_channel(self):
        for advertised, typed, idx in (("Public", "Public", 0), ("public", "public", 0), ("#test", "#test", 1)):
            with self.subTest(advertised):
                mc = await self.chat([contact(advertised, "e5")], typed, "for the channel")
                mc.commands.send_msg.assert_not_awaited()
                mc.commands.send_chan_msg.assert_awaited_once_with(idx, "for the channel")

    async def test_contact_still_reachable(self):
        mc = await self.chat([contact("bob", "aa")], "bob", "hi")
        mc.commands.send_msg.assert_awaited_once()
        mc.commands.send_chan_msg.assert_not_awaited()