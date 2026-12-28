"""Disconnecting, on request or when the link drops.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import unittest

from meshcore.events import Event, EventType, EventDispatcher

from mccli2 import kernel
from mccli2.commands.connect import attach_companion, disconnect, watch_serial
from mccli2.interactive import process_line, Here

class Companion:
    def __init__(self):
        self.dispatcher, self.closed = EventDispatcher(), False

    def subscribe(self, *args):
        return self.dispatcher.subscribe(*args)

    async def disconnect(self):
        await self.dispatcher.stop()   # as meshcore does: it waits for the running handlers
        self.closed = True

class Link:
    def __init__(self, gateway=None):
        self.gateway = gateway

    async def disconnect(self):
        pass

class Disconnect(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sess, self.events, self.left = kernel.MeshSession(), [], []
        self.sess.display, self.sess.on_disconnected = self.events.append, self.left.extend
        self.mc = Companion()
        await self.mc.dispatcher.start()
        await attach_companion(self.sess, self.mc, "cx")
        self.sess.add_connection(Link("cx"), "rpt")
        self.sess.add_connection(Link(), "other")

    async def test_on_request(self):
        self.assertEqual(await disconnect(self.sess, "cx"), {"disconnected": ["cx", "rpt"]})
        self.assertEqual(list(self.sess.connections), ["other"])
        self.assertEqual(self.left, ["cx", "rpt"])
        self.assertTrue(self.mc.closed)
        self.assertEqual(self.events, [])
        with self.assertRaises(kernel.CmdError):
            await disconnect(self.sess, "cx")

    async def test_dropped_link(self):
        await self.mc.dispatcher.dispatch(Event(EventType.DISCONNECTED, {"reason": "tcp_disconnect"}))
        await asyncio.sleep(0.1)
        self.assertTrue(self.mc.closed)
        self.assertEqual(list(self.sess.connections), ["other"])
        self.assertEqual(self.events, [{"event": "disconnected", "reason": "tcp_disconnect", "closed": ["cx", "rpt"], "source": "cx"}])

    async def test_serial_line_lost(self):
        link = Link()
        link.task = asyncio.create_task(asyncio.sleep(0))
        self.sess.add_connection(link, "tty")
        await watch_serial(self.sess, link, "tty")
        self.assertNotIn("tty", self.sess.connections)

    async def test_typed_on_the_connection(self):
        shown = []
        self.sess.display_result = shown.append
        process_line(Here(self.sess, "other"), "disconnect")
        await asyncio.sleep(0.05)
        self.assertEqual(shown[0]["disconnected"], ["other"])

if __name__ == "__main__":
    unittest.main()
