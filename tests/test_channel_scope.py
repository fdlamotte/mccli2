"""Scopes of channels: defaults of the session, scopes of a companion, applied by `to`.
Run: PYTHONPATH=src python -m unittest discover tests"""
import unittest
from unittest.mock import AsyncMock, call

from meshcore import EventType
from meshcore.events import Event

from mccli2.commands.companion import channel_scope, contact_scope, preset_scope, scope
from mccli2.interactive import Here, navigation, prompt

from test_sec_contacts import contact, plain, session

class Scopes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sess, self.mc = session(contact("Alice", "a1"))
        self.mc.channels = [{"channel_idx": 0, "channel_name": "Public"},
                            {"channel_idx": 1, "channel_name": "#test", "scope": "fr"}]
        self.set = self.mc.commands.set_flood_scope = AsyncMock(return_value=Event(EventType.OK, {}))
        self.here = Here(self.sess, "cx")

    async def test_to_applies_and_resets(self):
        await navigation.go(self.here, "#test")
        self.assertEqual(plain(prompt.render(self.here)), "cx/#test|fr> ")
        await navigation.go(self.here, "../Alice")
        await navigation.go(self.here, "../Public")
        self.assertEqual(self.set.await_args_list, [call("fr"), call("")])

    async def test_back_to_the_scope_chosen_before(self):
        self.mc.channels[0]["scope"] = "de"
        await scope(self.mc, "eu")
        for name in ("#test", "Public", "../Alice"):   # from a scoped channel to another one
            await navigation.go(self.here, name if name == "#test" else "../" + name.removeprefix("../"))
        self.assertEqual(self.set.await_args_list, [call("eu"), call("fr"), call("de"), call("eu")])

    async def test_scope_typed_in_a_channel_stays(self):
        await navigation.go(self.here, "#test")
        await scope(self.mc, "nl")
        await navigation.go(self.here, "..")
        self.assertEqual(self.set.await_args_list, [call("fr"), call("nl")])

    async def test_firmware_without_scopes(self):
        self.set.return_value = Event(EventType.ERROR, {"error_code": 1})
        await navigation.go(self.here, "#test")
        self.assertEqual(self.here.peer, "#test")

    async def test_scope_untouched_without_channel_scopes(self):
        await navigation.go(self.here, "Public")
        await navigation.go(self.here, "..")
        self.set.assert_not_awaited()

    async def test_contact(self):
        self.mc.preset_scopes = {"alice": "de"}
        await navigation.go(self.here, "Alice")
        await navigation.go(self.here, "..")
        await contact_scope(self.mc, "Alice", "0")   # removed here, the preset notwithstanding
        await navigation.go(self.here, "Alice")
        self.assertEqual(self.set.await_args_list, [call("de"), call("")])
        self.assertEqual((await contact_scope(self.mc, "Alice", "eu"))["scope"], "eu")

    async def test_commands(self):
        await preset_scope(self.sess, "#Test", "de")
        self.assertEqual(self.sess.preset_scopes, {"#test": "de"})
        self.assertEqual(self.mc.channels[1]["scope"], "fr")   # the companion keeps its own
        self.assertEqual(await channel_scope(self.mc, "0", "eu"), {"channel": "Public", "scope": "eu"})
        await channel_scope(self.mc, "#test", "0")
        self.assertNotIn("scope", self.mc.channels[1])

if __name__ == "__main__":
    unittest.main()