import asyncio
import unittest

from mccli2 import commands, kernel
from mccli2.frontend_interactive import startup, Here


def spawned(sess):
    """Collects the commands that would be run."""
    got = []

    def spawn(coro):
        got.append(coro.cr_frame.f_locals["cmd"])
        coro.close()
    sess.spawn = spawn
    return got


class InputTest(unittest.TestCase):
    def test_device_given_at_startup_is_not_parsed(self):
        sess = kernel.MeshSession()
        sess.startup_scan = False
        got = spawned(sess)
        asyncio.run(startup(Here(sess), ["MeshCore-My Node;2"]))
        self.assertEqual(len(got), 1)
        cmd = got[0]["seq"][0]["par"][0]
        self.assertEqual((cmd["cmd"], cmd["addr"]), ("connect", "MeshCore-My Node;2"))

    def test_scan_refuses_mesh(self):
        res = asyncio.run(kernel.run(kernel.MeshSession(), {"cmd": "scan", "kind": "mesh"}))
        self.assertIn("kind is one of", res["error"])
