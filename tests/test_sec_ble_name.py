"""Connecting by name over BLE must not take whichever matching device answers first.
Run: PYTHONPATH=src python -m unittest discover tests"""
import unittest
from unittest.mock import AsyncMock, patch

from mccli2 import backend_companion, kernel, commands
from mccli2.helpers.errors import CmdError

class Dev:
    def __init__(self, address):
        self.address = address

class Adv:
    def __init__(self, name):
        self.local_name = name

def radios(*found):
    async def discover(timeout=5.0, return_adv=True):
        return {address: (Dev(address), Adv(name)) for name, address in found}
    return patch("mccli2.backend_companion.BleakScanner.discover", discover)

EVIL, MINE = "66:66:66:66:66:66", "11:11:11:11:11:11"

class Ble(unittest.IsolatedAsyncioTestCase):
    async def connect(self, typed):
        with patch("mccli2.backend_companion.MeshCore.create_ble", AsyncMock(return_value=object())) as create:
            try:
                await backend_companion.connect_ble(typed)
            except CmdError as e:
                create.assert_not_awaited()
                return e
            return create.await_args.args[0]

    async def test_exact_name_wins_over_a_longer_one(self):
        with radios(("MeshCore-Bob2", EVIL), ("MeshCore-Bob", MINE)):
            self.assertEqual(await self.connect("MeshCore-Bob"), MINE)

    async def test_two_of_the_same_name(self):
        with radios(("MeshCore-Bob", EVIL), ("MeshCore-Bob", MINE)):
            res = await self.connect("MeshCore-Bob")
        self.assertIsInstance(res, CmdError)
        self.assertIn(EVIL, str(res))

    async def test_two_partial_matches(self):
        with radios(("MeshCore-Bob2", EVIL), ("MeshCore-Bob1", MINE)):
            self.assertIsInstance(await self.connect("Bob"), CmdError)

    async def test_one_partial_match(self):
        with radios(("MeshCore-Bob", MINE)):
            self.assertEqual(await self.connect("Bob"), MINE)

    async def test_address_is_not_scanned_for(self):
        with radios():
            self.assertEqual(await self.connect(MINE), MINE)

    async def test_scan_keeps_namesakes(self):
        with radios(("MeshCore-Bob", EVIL), ("MeshCore-Bob", MINE)):
            sess = kernel.MeshSession()
            await kernel.run(sess, {"cmd": "scan", "kind": "ble"})
        self.assertEqual(sorted(t.address for t in sess.scanned), [MINE, EVIL])
