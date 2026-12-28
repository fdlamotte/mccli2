"""The mDNS fallback must not pick one of several answering companions.
Run: PYTHONPATH=src python -m unittest discover tests"""
import unittest
from unittest.mock import AsyncMock, patch

from mccli2 import commands
from mccli2.commands.connect import open_tcp
from mccli2.helpers.errors import CmdError, ERR_CONNECT
from mccli2.helpers.targets import Target

def service(name, address):
    return {"name": name, "host": None, "port": 5000, "addresses": [address], "firmware": None}

class Mdns(unittest.IsolatedAsyncioTestCase):
    async def open(self, typed, *services):
        async def connect(host, port=5000):
            if host == typed:
                raise CmdError("unreachable", ERR_CONNECT)
            return host
        with patch("mccli2.backend_companion.connect_tcp", connect), \
             patch("mccli2.backend_companion.mdns_discover", AsyncMock(return_value=list(services))):
            return await open_tcp(Target("tcp", typed, port=5000))

    async def test_two_partial_matches(self):
        with self.assertRaisesRegex(CmdError, "10.6.6.6"):
            await self.open("roof", service("aaa-roof-evil", "10.6.6.6"), service("roof-node", "10.0.0.2"))

    async def test_two_of_the_same_name(self):
        with self.assertRaisesRegex(CmdError, "10.6.6.6"):
            await self.open("roof", service("Roof", "10.6.6.6"), service("roof", "10.0.0.2"))

    async def test_exact_name_wins(self):
        self.assertEqual(await self.open("roof", service("roof-2", "10.6.6.6"), service("Roof", "10.0.0.2")), "10.0.0.2")

    async def test_nothing_found(self):
        with self.assertRaisesRegex(CmdError, "found with mDNS"):
            await self.open("roof")
