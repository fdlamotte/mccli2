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

class Pipe(unittest.IsolatedAsyncioTestCase):
    async def test_command_not_found(self):
        s, _ = session()
        res = await kernel.run(s, {"cmd": "connections", "out": {"pipe": "no_such_command_mccli2"}})
        self.assertIsNotNone(res)
        self.assertEqual(res["error_code"], 1)

    async def test_the_status_of_a_command_that_ran_is_its_own(self):
        s, _ = session()
        for command in ("cat > /dev/null", "grep -q nothing-like-this"):
            self.assertIsNone(await kernel.run(s, {"cmd": "connections", "out": {"pipe": command}}))
