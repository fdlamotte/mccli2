"""add_channel and remove_channel, over the real library and a fake companion.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from meshcore import MeshCore

from mccli2 import kernel, commands
from mccli2.backend_companion import is_muted, set_muted
from mccli2.helpers.errors import ERR_DEVICE, ERR_USAGE
from mccli2.interactive import process_line, Here, navigation, config, commands as interactive_commands

class Radio:
    """A companion with 3 channel slots, as a transport of the library: frames in, frames out."""
    def __init__(self):
        self.slots = [("Public", b"p" * 16), ("", bytes(16)), ("", bytes(16))]
        self.written, self.sent, self.refuse = [], [], False

    def set_reader(self, reader): self.reader = reader
    def set_disconnect_callback(self, callback): pass
    async def connect(self): return "fake"
    async def disconnect(self): pass

    async def send(self, data):
        if data[0] == 1:
            frame = bytes([5, 1, 22, 22]) + bytes(56) + b"fake"
        elif data[0] == 31 and data[1] < len(self.slots):   # get
            name, key = self.slots[data[1]]
            frame = bytes([18, data[1]]) + name.encode().ljust(32, b"\0") + key
        elif data[0] == 3:   # send on a channel
            self.sent.append((data[2], bytes(data[7:]).decode()))
            frame = bytes([0])
        elif data[0] == 32 and not self.refuse:   # set
            self.written.append(data[1])
            self.slots[data[1]] = (data[2:34].rstrip(b"\0").decode(), bytes(data[34:]))
            frame = bytes([0])
        else:
            frame = bytes([1, 2])   # not found
        asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(self.reader.handle_rx(frame)))

class AddRemove(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.radio = Radio()
        self.mc = MeshCore(self.radio)
        await self.mc.connect()
        self.addAsyncCleanup(self.mc.disconnect)
        self.sess = kernel.MeshSession()
        self.sess.add_connection(self.mc, "cx")

    async def run_cmd(self, cmd, **params):
        return await kernel.run(self.sess, {"cmd": cmd, "conn": "cx", **params})

    async def test_add_takes_the_preset_scope(self):
        self.mc.preset_scopes = {"#test": "de"}
        res = await self.run_cmd("add_channel", name="#test")
        self.assertEqual(res.get("scope"), "de", res)
        self.assertEqual(self.mc.channels[1]["scope"], "de")

    async def test_a_slot_written_again_is_not_muted(self):
        await self.run_cmd("add_channel", name="#test")
        set_muted(self.mc, "ch1", True)
        await self.run_cmd("remove_channel", chan="#test")
        await self.run_cmd("add_channel", name="#other")
        self.assertFalse(is_muted(self.mc, "ch1"))

    async def test_add_takes_the_first_free_slot(self):
        res = await self.run_cmd("add_channel", name="#test")
        self.assertEqual((res.get("channel_idx"), res.get("channel_name")), (1, "#test"), res)
        self.assertEqual(self.radio.slots[1], ("#test", sha256(b"#test").digest()[:16]))
        await self.run_cmd("add_channel", name="friends", channel_key="00112233445566778899aabbccddeeff")
        self.assertEqual(self.radio.slots[2], ("friends", bytes.fromhex("00112233445566778899aabbccddeeff")))
        names = [c["channel_name"] for c in (await self.run_cmd("channels"))["result"]]
        self.assertEqual(names, ["Public", "#test", "friends"])   # the list kept follows

    async def test_no_free_slot(self):
        await self.run_cmd("add_channel", name="#a")
        await self.run_cmd("add_channel", name="#b")
        res = await self.run_cmd("add_channel", name="#c")
        self.assertIn("no free channel", res.get("error", ""), res)
        self.assertEqual(self.radio.written, [1, 2])

    async def test_refused_without_writing(self):
        for params in ({"name": ""}, {"name": 5}, {"name": "x", "channel_key": "abcd"}, {"name": "x", "channel_key": "zz" * 16},
                       {"name": "x", "channel_key": 5}, {"name": "#x", "channel_key": "00" * 16}):
            res = await self.run_cmd("add_channel", **params)
            self.assertEqual(res.get("error_code"), ERR_USAGE, (params, res))
        self.assertEqual(self.radio.written, [])

    async def test_remove_by_name_and_number(self):
        await self.run_cmd("add_channel", name="#a")
        await self.run_cmd("remove_channel", chan="#a")
        self.assertEqual(self.radio.slots[1], ("", bytes(16)))
        await self.run_cmd("remove_channel", chan=0)
        self.assertEqual(self.radio.slots[0], ("", bytes(16)))
        res = await self.run_cmd("add_channel", name="#b")
        self.assertEqual(res.get("channel_idx"), 0, res)

    async def test_remove_what_is_not_there(self):
        for chan in ("#nope", "7", ""):
            res = await self.run_cmd("remove_channel", chan=chan)
            self.assertIn("error", res, chan)
        self.assertEqual(self.radio.written, [])

    async def test_a_key_is_random_unless_the_name_starts_with_a_hash(self):
        await self.run_cmd("add_channel", name="friends")
        res = await self.run_cmd("add_channel", name="family")
        keys = [self.radio.slots[1][1], self.radio.slots[2][1]]
        for name, key in zip(("friends", "family"), keys):
            self.assertEqual(len(key), 16)
            self.assertNotIn(key, (sha256(name.encode()).digest()[:16], bytes(16)))
        self.assertNotEqual(*keys)
        self.assertEqual(res.get("channel_secret"), keys[1].hex())   # the only way to know it, to share it

    async def test_channel_key_is_in_a_result_only_as_the_channel_secret(self):
        key = "00112233445566778899aabbccddeeff"
        for params in ({"name": "friends", "channel_key": key}, {"args": ["family", key]}):
            res = await self.run_cmd("add_channel", tag=1, **params)
            self.assertEqual(res.pop("channel_secret"), key, res)   # shown to be shared, as `channels` does
            self.assertNotIn(key, str(res), params)

    async def test_channel_key_is_in_no_error(self):
        key = "00112233445566778899aabbccddeeff"
        async def failed(cmd):
            res = await kernel.run(self.sess, cmd)
            self.assertIn("error", res, cmd)
            self.assertNotIn(key[:16], str(res), cmd)
            self.assertNotIn(key[16:], str(res), cmd)
        add = {"cmd": "add_channel", "conn": "cx"}
        for params in ({"args": ["family", key, key]}, {"name": "family", "args": [key]}, {"args": key},
                       {"name": "family", "chanel_key": key}, {"args": ["family", key[:16], key[16:]]},
                       {"args": ["#family", key]}):
            await failed(add | params)
        for conn in ({}, {"conn": "nope"}):
            await failed({"cmd": "add_channel", "args": ["family", key], **conn})
        self.radio.refuse = True
        await failed(add | {"name": "family", "channel_key": key})

    async def test_channel_key_is_not_kept_in_the_history(self):
        key = "00112233445566778899aabbccddeeff"
        with tempfile.TemporaryDirectory() as tmp:
            history = config.open_history(Path(tmp))
            for line in (f"add_channel friends {key}", f"add_channel friends --channel_key={key}",
                         f"/cx/add_channel friends {key}", f"./add_channel friends {key}", f"cmd add_channel friends {key}",
                         "chan 0 hello"):
                history.store_string(line)
            kept = (Path(tmp) / "history").read_text()
        self.assertNotIn(key, kept)
        self.assertIn("chan 0 hello", kept)

    async def chat(self, *lines):
        with patch("builtins.print"):
            for line in lines:
                task = process_line(self.here, line)
                if task:
                    await task

    async def test_a_chat_does_not_follow_the_slot_to_another_channel(self):
        shown = []
        self.sess.display_result = shown.append
        self.here = navigation.here = Here(self.sess, "cx")
        await self.run_cmd("add_channel", name="#a")
        await self.chat("to #a", "for a")
        await self.run_cmd("remove_channel", chan="#a")
        await self.chat("still for a")
        self.assertIn("error", shown[-1], shown)
        await self.run_cmd("add_channel", name="#b")   # in the slot #a had
        await self.chat("also for a")
        self.assertIn("error", shown[-1], shown)
        self.assertEqual(self.radio.sent, [(1, "for a")])
        self.assertNotIn(self.radio.slots[1][1].hex(), str(shown[-1]))
        await self.chat("to #b", "for b")
        self.assertEqual(self.radio.sent, [(1, "for a"), (1, "for b")])

    async def test_nothing_is_sent_on_an_empty_slot(self):
        await self.run_cmd("channels")
        for chan in ("2", "#nope"):
            res = await self.run_cmd("chan", chan=chan, text="hi")
            self.assertIn("error", res, chan)
        self.assertEqual(self.radio.sent, [])
        await self.run_cmd("chan", chan="0", text="hi")
        self.assertEqual(self.radio.sent, [(0, "hi")])

    async def test_a_slot_that_cannot_be_read_back_is_read_again(self):
        await self.run_cmd("channels")
        send, lost = self.radio.send, []
        async def lose_read_back(data):
            if self.radio.written and data[:2] == b"\x1f\x01" and not lost:
                lost.append(data)
            else:
                await send(data)
        self.radio.send = lose_read_back
        self.mc.commands.default_timeout = 0.1
        await self.run_cmd("add_channel", name="#a")
        self.assertFalse(hasattr(self.mc, "channels"))

    async def test_a_read_back_about_another_slot_is_a_failure(self):
        await self.run_cmd("channels")
        send = self.radio.send
        async def answer_for_another_slot(data):
            await send(b"\x1f\x00" if self.radio.written and data[:2] == b"\x1f\x01" else data)
        self.radio.send = answer_for_another_slot
        res = await self.run_cmd("add_channel", name="#a")
        self.assertEqual(res.get("error_code"), ERR_DEVICE, res)
        self.assertFalse(hasattr(self.mc, "channels"))

    async def test_a_send_by_number_does_not_read_the_channels(self):
        res = await self.run_cmd("chan", chan="0", text="hi")
        self.assertNotIn("error", res)
        self.assertFalse(hasattr(self.mc, "channels"))

    async def test_a_lost_read_does_not_block_a_channel(self):
        send, lost = self.radio.send, []
        async def lose_first(data):
            if data[:2] == b"\x1f\x00" and not lost:
                lost.append(data)
            else:
                await send(data)
        self.radio.send = lose_first
        self.mc.commands.default_timeout = 0.1
        await self.run_cmd("channels")   # comes out empty, and is kept
        res = await self.run_cmd("chan", chan="0", text="hi")
        self.assertNotIn("error", res, res)
        self.assertEqual(self.radio.sent, [(0, "hi")])

    async def test_refused_by_the_companion(self):
        self.radio.refuse = True
        res = await self.run_cmd("add_channel", name="#a")
        self.assertEqual(res.get("error_code"), ERR_DEVICE, res)
