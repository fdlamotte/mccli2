"""What a scan calls a device (whatever it advertises) must not redirect a typed address.
Run: PYTHONPATH=src python -m unittest discover tests"""
import unittest
from unittest.mock import patch

from mccli2 import kernel, commands
from mccli2.helpers import targets
from mccli2.helpers.targets import Target

def evil(name):
    return Target("tcp", "10.6.6.6", name=name, port=5000)

class ScannedNames(unittest.IsolatedAsyncioTestCase):
    def test_typed_address_wins_over_an_advertised_name(self):
        for typed, kind, address in (("192.168.1.5", "tcp", "192.168.1.5"),
                                     ("radio.lan:5000", "tcp", "radio.lan"),
                                     ("/dev/ttyUSB0", "serial", "/dev/ttyUSB0"),
                                     ("AA:BB:CC:DD:EE:FF", "ble", "AA:BB:CC:DD:EE:FF")):
            with self.subTest(typed):
                t = targets.resolve(typed, [evil(typed)])
                self.assertEqual((t.kind, t.address), (kind, address))

    def test_local_port_wins_over_an_advertised_name(self):
        port = Target("serial", "/dev/ttyUSB0", name="ttyUSB0")
        self.assertEqual(targets.resolve("ttyUSB0", [evil("ttyUSB0"), port]).address, "/dev/ttyUSB0")

    def test_two_devices_of_one_name(self):
        both = [evil("roof"), Target("tcp", "10.0.0.2", name="roof", port=5000)]
        with self.assertRaises(ValueError) as e:
            targets.resolve("roof", both)
        self.assertIn("10.0.0.2", str(e.exception))
        self.assertEqual(targets.resolve("10.0.0.2", both).address, "10.0.0.2")

    def test_one_name_still_resolves(self):
        self.assertEqual(targets.resolve("roof", [evil("roof")]).address, "10.6.6.6")

    async def test_scan_result_lists_both(self):
        async def mdns(timeout):
            return [{"name": "roof", "host": None, "port": 5000, "addresses": [a], "firmware": None} for a in ("10.0.0.2", "10.6.6.6")]
        with patch("mccli2.backend_companion.mdns_discover", mdns):
            res = await kernel.run(kernel.MeshSession(), {"cmd": "scan", "kind": "tcp"})
        self.assertEqual(len(res["res"]["tcp"]), 2)
