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

class NoAnswer(unittest.IsolatedAsyncioTestCase):
    async def code(self, payload):
        s, mc = session()
        mc.commands.send_advert.return_value = Event(EventType.ERROR, payload)
        return (await kernel.run(s, {"cmd": "advert", "conn": "c"}))["error_code"]

    async def test_codes(self):
        self.assertEqual(await self.code({"reason": "timeout"}), 5)
        self.assertEqual(await self.code({"reason": "no_event_received"}), 5)
        self.assertEqual(await self.code({"error_code": 3, "code_string": "ERR_CODE_TABLE_FULL"}), 6)
