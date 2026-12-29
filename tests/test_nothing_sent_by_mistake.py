"""Nothing goes on the air by mistake: an empty channel message, a "false" taken for true, a misspelled flag.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from meshcore.events import Event, EventType

from mccli2 import kernel, commands
from mccli2.helpers.errors import ERR_USAGE
from mccli2.interactive import process_line, navigation, Here
from test_chat import companion

class Json(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mc = companion()
        self.mc.subscribe = Mock()
        for name in ("send_advert", "set_time", "set_flood_scope", "send_node_discover_req"):
            getattr(self.mc.commands, name).return_value = Event(EventType.ERROR, {})
        self.sess = kernel.MeshSession()
        self.sess.add_connection(self.mc, "cx")

    async def run_cmd(self, cmd, **params):
        return await kernel.run(self.sess, {"cmd": cmd, "conn": "cx", **params})

    async def refused(self, cmd, **params):
        res = await self.run_cmd(cmd, **params)
        self.assertEqual(res.get("error_code"), ERR_USAGE, (params, res))
        self.assertEqual(self.mc.commands.mock_calls, [], params)   # nothing went to the radio

    async def test_chan_without_a_text(self):
        for params in ({}, {"text": ""}, {"chan": "1"}):
            await self.refused("chan", **params)

    async def test_channel_number_as_a_number(self):
        await self.run_cmd("chan", chan=1, text="hi")
        self.mc.commands.send_chan_msg.assert_awaited_once_with(1, "hi")

    async def test_channel_number_out_of_range(self):
        for chan in ("256", 300):
            await self.refused("chan", chan=chan, text="hi")

    async def test_a_string_is_not_a_flag(self):
        await self.refused("advert", flood="false")
        await self.refused("advert", args=["false"])
        await self.refused("clock", sync="false")
        await self.refused("scope", force_unscoped="false")

    async def test_flags(self):
        for flood in (True, False, 1, 0, None):
            await self.run_cmd("advert", flood=flood)
        self.assertEqual(self.mc.commands.send_advert.await_count, 5)

    async def test_bad_discover_timeout(self):
        for timeout in (-1, float("nan"), float("inf"), "1", None):
            await self.refused("node_discover", timeout=timeout)

class Typed(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mc, self.sess = companion(), kernel.MeshSession()
        self.mc.commands.send_advert.return_value = Event(EventType.OK, {})
        self.sess.add_connection(self.mc, "cx")
        self.sess.display_result = lambda res: None
        self.here = navigation.here = Here(self.sess, "cx")

    async def type(self, *lines):
        with patch("builtins.print"):
            for line in lines:
                process_line(self.here, line)
                await asyncio.sleep(0.02)

    async def test_a_flag_given_another_word(self):
        await self.type("advert flood", "advert -flood", "advert --flood=ture")
        self.mc.commands.send_advert.assert_not_awaited()

    async def test_a_flag_given_yes_or_no(self):
        await self.type("advert true", "advert --flood=no", "advert -f", "advert")
        self.assertEqual([c.args[0] for c in self.mc.commands.send_advert.await_args_list], [True, False, True, False])
