"""Muting: messages of muted chats are kept under the device name, shown when unmuted or entered.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from meshcore import EventType
from meshcore.events import Event

from mccli2.commands.companion import channel_mute, channel_unmute, contact_mute, contact_unmute, preset_mute
from mccli2.interactive import Here, commands, formatter, navigation, unread, prompt   # commands: registers `to`
from mccli2.interactive.process import process_line

from test_sec_contacts import contact, plain, session

def channel_message(text, ts=1):
    return Event(EventType.CHANNEL_MSG_RECV, {"channel_idx": 1, "text": text, "sender_timestamp": ts})

def contact_message(text, ts=1):
    return Event(EventType.CONTACT_MSG_RECV, {"pubkey_prefix": "a1" * 6, "text": text, "sender_timestamp": ts})

class Mute(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.sess, self.mc = session(contact("Alice", "a1"))
        self.mc._self_info = {"name": "My/Node"}
        self.mc.channels = [{"channel_idx": 0, "channel_name": "Public"}, {"channel_idx": 1, "channel_name": "#test"}]
        self.here = navigation.here = Here(self.sess, "cx")
        self.shown = []
        self.sess.show_kept = lambda mc=None, source=None: unread.flush_all(self.dir, self.here, self.shown.append, mc, source)

    def keep(self, event):
        return unread.keep(self.dir, self.here, self.mc, event)

    def texts(self):
        return [m["text"] for m in self.shown]

    async def test_kept_under_the_device_name_until_unmuted(self):
        self.assertFalse(self.keep(channel_message("shown")))
        await channel_mute(self.mc, "#TEST")
        self.assertTrue(self.keep(channel_message("second", 2)))
        self.assertTrue(self.keep(channel_message("first", 1)))
        self.assertTrue((self.dir / "My_Node.unread" / "ch1.jsonl").is_file())
        self.assertEqual(plain(prompt.render(self.here, self.dir)), "cx(2)> ")
        await channel_unmute(self.mc, self.sess, "1")
        self.assertEqual(self.texts(), ["first", "second"])
        self.assertEqual(self.shown[0]["source"], "cx")
        self.assertEqual(plain(prompt.render(self.here, self.dir)), "cx> ")

    async def test_shown_on_entering_the_chat_and_while_in_it(self):
        await contact_mute(self.mc, "Alice")
        self.assertTrue(self.keep(contact_message("waiting")))
        await navigation.go(self.here, "Alice")
        self.assertEqual(self.texts(), ["waiting"])
        self.assertFalse(self.keep(contact_message("live")))
        await navigation.go(self.here, "..")
        self.assertTrue(self.keep(contact_message("later")))

    async def test_preset_and_override(self):
        await preset_mute(self.sess, "Alice")
        self.mc.preset_mutes = set(self.sess.preset_mutes)
        self.assertEqual(await contact_mute(self.mc), {"contact_mutes": ["Alice"]})
        self.assertEqual((await contact_unmute(self.mc, self.sess, "Alice"))["mute"], "off")
        self.assertFalse(self.keep(contact_message("x")))

    async def test_count_read_back_from_disk(self):
        await channel_mute(self.mc, "#test")
        self.keep(channel_message("one"))
        del self.mc.unread   # as after a restart
        self.assertEqual(plain(prompt.render(self.here, self.dir)), "cx(1)> ")

    async def test_typed(self):
        results = []
        self.sess.display_result = results.append
        async def type_lines(*lines):
            for line in lines:
                task = process_line(self.here, line)
                if task:
                    await task
        await type_lines("to Alice", "./mute", "../channel_mute #test", "../channel_mute")
        self.assertTrue(self.mc.mutes["a1" * 6])
        self.assertEqual(results[-1]["channel_mutes"], ["#test"])
        await type_lines("./unmute", "../channel_unmute")
        self.assertEqual(results[-1]["channel_unmuted"], ["#test"])
        self.assertFalse(any(self.mc.mutes.values()))

    async def test_unmute_all_contacts(self):
        await contact_mute(self.mc, "Alice")
        self.keep(contact_message("kept"))
        self.assertEqual((await contact_unmute(self.mc, self.sess))["contact_unmuted"], ["Alice"])
        self.assertEqual(self.texts(), ["kept"])

    async def test_unread(self):
        self.sess.kept_counts = lambda mc: unread.waiting(self.dir, self.here, mc)
        await contact_mute(self.mc, "Alice")
        await channel_mute(self.mc, "#test")
        self.keep(channel_message("one"))
        self.keep(channel_message("two", 2))
        self.assertEqual((await commands.companion_unread(self.mc, self.sess))["unread"],
                         [{"key": "ch1", "name": "#test", "unread": 2}, {"key": "a1" * 6, "name": "Alice", "unread": 0}])

    async def test_unread_shown(self):
        self.sess.kept_counts = lambda mc: unread.waiting(self.dir, self.here, mc)
        other = session()[1]
        other._self_info = {"name": "Other"}
        other.channels = []
        self.sess.add_connection(other, "cy")
        await channel_mute(self.mc, "#test")
        self.keep(channel_message("one"))
        shown = []
        self.sess.display_result = shown.append
        for line in ("unread", "/unread"):
            await process_line(self.here, line)
        with patch("builtins.print") as printed:
            for res in shown:
                formatter.display_formatted(res)
        plain = [re.sub("\x1b\\[[0-9;]*m", "", c.args[0]) for c in printed.call_args_list]
        mine = "[cx] unread messages for My/Node\n #test: 1"
        self.assertEqual(plain, [mine, mine + "\n[cy] unread messages for Other\n no muted channel or contact"])

if __name__ == "__main__":
    unittest.main()
