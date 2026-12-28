import asyncio
import unittest
from unittest.mock import AsyncMock

from meshcore import MeshCore
from meshcore.events import Event, EventType

from mccli2 import commands, kernel
from mccli2.backend_mesh import MeshLink

RPT = {"public_key": "bb" * 32, "adv_name": "rpt", "type": 2, "out_path_len": 0}

def session(contacts=None):
    """A session with a companion "c" and a repeater "r" behind it; the radio is a mock."""
    mc = MeshCore.__new__(MeshCore)
    mc.commands = AsyncMock()
    mc._contacts, mc._contacts_dirty, mc._self_info, mc._lastmod = contacts or {}, False, {}, 0
    for name in ("send_chan_msg", "send_advert", "set_flood_scope", "set_time", "send_msg", "reset_path"):
        getattr(mc.commands, name).return_value = Event(EventType.OK, {})
    s = kernel.MeshSession()
    s.add_connection(mc, "c")
    s.add_connection(MeshLink(mc, RPT, "c"), "r")
    return s, mc

from mccli2.backend_serial import SerialLink

class OneCommand(unittest.IsolatedAsyncioTestCase):
    async def run_text(self, text):
        s, _ = session()
        link = SerialLink.__new__(SerialLink)
        link.cmd = AsyncMock(return_value="OK")
        s.add_connection(link, "s")
        return await kernel.run(s, {"cmd": "cmd", "conn": "s", "text": text}), link.cmd

    async def test_refused(self):
        for text in ("set name a\rreboot", "ver\n", "set name " + "x" * 150, "set name " + "\u017c" * 75):
            res, sent = await self.run_text(text)
            self.assertEqual(res.get("error_code"), 2, repr(text))
            sent.assert_not_called()

    async def test_longest_line(self):
        res, sent = await self.run_text("x" * 158)
        self.assertEqual(res.get("text"), "OK")
