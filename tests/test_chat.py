"""Chat mode.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import unittest
from unittest.mock import AsyncMock, Mock

from meshcore import MeshCore
from meshcore.events import Event, EventType

from mccli2 import kernel, commands
from mccli2 import interactive as fi
from mccli2.interactive import commands as interactive_commands, navigation   # registers `to`
from mccli2.interactive import process_line, candidates, Here

def contact(name, type, key):
    return {"adv_name": name, "type": type, "public_key": key * 32, "out_path": "", "out_path_len": 0, "out_path_hash_mode": 0}

def companion():
    mc = MeshCore.__new__(MeshCore)   # no radio: only what the commands use
    mc._contacts = {c["public_key"]: c for c in (contact("bob", 1, "aa"), contact("F4ABC/P", 4, "bb"), contact("rpt", 2, "cc"))}
    mc.channels = [{"channel_idx": 1, "channel_name": "#test"}]
    mc.ensure_contacts = AsyncMock()
    mc.commands = AsyncMock()
    ok = Event(EventType.MSG_SENT, {"expected_ack": b"ack!", "suggested_timeout": 1000})
    mc.commands.send_msg.return_value = mc.commands.send_chan_msg.return_value = ok
    def subscribe(type, callback):   # the ack is there at once
        callback(Event(type, {}, {"code": b"ack!".hex()}))
        return Mock()
    mc.subscribe = subscribe
    return mc

class Chat(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mc, self.shown = companion(), []
        self.sess = kernel.MeshSession()
        self.sess.add_connection(self.mc, "cx")
        self.here = Here(self.sess, "cx")
        navigation.here = self.here
        self.sess.display_result = self.shown.append

    async def type(self, *lines):
        for line in lines:
            process_line(self.here, line)
            await asyncio.sleep(0.02)

    def sent(self):
        return [c.args[1] for c in self.mc.commands.send_msg.await_args_list]

    async def test_text_is_sent_as_typed(self):
        lines = ["I don't know", "signal > 10 here", "ok; see you & bye", "...ok"]
        await self.type("to bob")
        await self.type(*lines, " /path")
        self.assertEqual(self.sent(), lines + ["/path"])
        self.assertEqual(len(self.shown), 1)   # only the result of to

    async def test_channel(self):
        await self.type("to #test", "hi all")
        self.mc.commands.send_chan_msg.assert_awaited_once_with(1, "hi all")

    async def test_no_chat_without_a_name(self):
        self.mc.channels.append({"channel_idx": 2, "channel_name": ""})
        await self.type('to ""')
        self.assertIsNone(self.here.peer)

    async def test_contact_command(self):
        await self.type("to bob", "./path", "./info")
        self.assertEqual([r.get("adv_name") for r in self.shown[1:]], ["bob", "bob"])
        self.assertEqual(self.sent(), [])

    async def test_wrong_command_is_not_sent(self):
        await self.type("to bob", "./paht", "./contacts", "/nosuch")
        self.assertEqual(self.sent(), [])
        self.mc.commands.run_cli_command.assert_not_awaited()

    async def test_moving(self):
        await self.type("to bob", "../to F4ABC/P")
        self.assertEqual(self.here.peer, "F4ABC/P")
        await self.type("../to ..")
        self.assertEqual((self.here.conn, self.here.peer), ("cx", None))
        await self.type("to /cx/bob")
        self.assertEqual(self.here.peer, "bob")
        await self.type("/to /cx")
        self.assertIsNone(self.here.peer)

    async def test_to_from_a_chat(self):
        self.sess.add_connection(companion(), "cy")
        for name in ("bob", "rpt"):                    # connections named like contacts of cx
            self.sess.add_connection(companion(), name)
        for line, where in (("/to #test", ("cx", "#test")), ("/to /cy/#test", ("cy", "#test")), ("/to /cx", ("cx", None)),
                            ("to bob", ("cx", "bob")), ("/to /bob", ("bob", None)), ("to /cx", ("cx", None)),
                            ("to /cx", ("cx", None))):
            await self.type(line)
            self.assertEqual((self.here.conn, self.here.peer), where, line)

    async def test_slash_is_needed_on_a_connection(self):
        for name in ("cy", "rpt"):
            self.sess.add_connection(companion(), name)
        for line in ("to cy", "to rpt"):
            await self.type(line)
            self.assertEqual(self.here.conn, "cx", line)
        await self.type("to /", "to cy")
        self.assertEqual(self.here.conn, "cy")

    async def test_to_is_not_a_command_of_a_connection(self):
        self.sess.add_connection(companion(), "cy")
        await self.type("/cy/to #test")
        self.assertEqual((self.here.conn, self.here.peer), ("cx", None))

    async def test_no_chat_with_a_repeater(self):
        await self.type("to rpt")
        self.assertIsNone(self.here.peer)

    async def test_completion_of_a_path(self):
        self.sess.add_connection(companion(), "cy")
        def texts(text):
            return [insert for _, _, insert in candidates(self.here, text)]
        await self.type("to /cx")
        self.assertNotIn("/cy/bob", texts("to "))
        self.assertIn("/cy/bob", texts("to /cy/"))
        self.assertEqual(texts("to /cy/#"), ["'/cy/#test'"])
        self.assertNotIn("/cy/rpt", texts("to /cy/"))
        await self.type("to bob")
        self.assertIn("/cy/bob", texts("to /cy/b"))
        self.assertIn("/cy/bob", texts("/to /cy/b"))

    async def test_completion(self):
        def texts(text):
            return [insert for _, _, insert in candidates(self.here, text)]
        await self.type("to bob")
        self.assertEqual(texts("hel"), [])
        self.assertIn("./path", texts("./pa"))
        self.assertNotIn("./contacts", texts("./"))
        self.assertIn("contacts", texts("../conta"))
        self.assertIsNotNone(self.here.peer)

    async def test_relative_paths(self):
        self.sess.add_connection(companion(), "cy")
        for line, where in (("to ../cy", "cy"), ("./to ../cx", "cx"), ("../to ..", None), ("to cy", "cy"), ("to ..", None)):
            await self.type(line)
            self.assertEqual(self.here.conn, where, line)
        await self.type("to cx", "./paht", "../nosuch")
        self.mc.commands.run_cli_command.assert_not_awaited()
        for prefix in ("/", "./", "../"):   # the same in a chat
            await self.type("to bob", f"{prefix}to ..")
            self.assertEqual((self.here.conn, self.here.peer), ("cx", None), prefix)
        for line in ("to ../", "./to ../", "../to ../"):
            self.assertIn("../cy", [i for _, _, i in candidates(self.here, line)], line)