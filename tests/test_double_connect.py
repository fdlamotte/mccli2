"""Two connects under way at once must not open the same thing twice.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import struct
import unittest
from unittest import mock

from meshcore import MeshCore

from mccli2 import kernel, commands, backend_companion
from mccli2.commands import connect as connect_cmd

def key(h):
    return bytes.fromhex(h).ljust(32, b"\x11")

class Radio:
    """A companion as a transport of the real library: frames in, frames out."""
    def __init__(self, delay=0, channels=("Public",), contacts=()):
        self.delay, self.channels, self.contacts = delay, list(channels), list(contacts)
        self.sent, self.queue, self.busy, self.closed, self.lost = [], [], False, False, None

    def set_reader(self, reader): self.reader = reader
    def set_disconnect_callback(self, callback): self.lost = callback
    async def connect(self): return "fake"
    async def disconnect(self): self.closed = True

    def push(self, frame):   # a frame from the radio
        asyncio.get_running_loop().call_later(self.delay, lambda: asyncio.ensure_future(self.reader.handle_rx(frame)))

    def message(self, text, frm="aa", txt_type=0):   # queued on the radio until it is fetched
        self.queue.append(bytes([16, 0, 0, 0]) + key(frm)[:6] + bytes([1, txt_type]) + struct.pack("<I", 7) + text.encode())

    async def send(self, data):
        self.sent.append(bytes(data))
        code = data[0]
        if code == 1:
            self.push(bytes([5, 1, 22, 22]) + bytes(32) + bytes(12) + struct.pack("<II", 869525, 250000) + bytes([11, 5]) + b"fake")
        elif code == 4 and self.busy:
            self.push(bytes([1, 4]))   # ERR_CODE_BAD_STATE: the contact iterator is busy
        elif code == 4:
            self.busy = True
            asyncio.ensure_future(self.stream_contacts())
        elif code == 31:
            i = data[1]
            self.push(bytes([18, i]) + self.channels[i].encode().ljust(32, b"\0") + bytes(16) if i < len(self.channels) else bytes([1, 2]))
        elif code == 10:
            self.push(self.queue.pop(0) if self.queue else bytes([10]))
        elif code in (2, 26, 39, 50):
            self.push(bytes([6, 0]) + b"tag1" + struct.pack("<I", 100))
        else:
            self.push(bytes([0]))

    async def stream_contacts(self):
        self.push(bytes([2]) + struct.pack("<I", len(self.contacts)))
        for pk, name, typ in self.contacts:
            await asyncio.sleep(0.01)
            self.push(bytes([3]) + key(pk) + bytes([typ, 0, 0xFF]) + bytes(64) + name.encode().ljust(32, b"\0") + struct.pack("<IiiI", 1, 0, 0, 100))
        await asyncio.sleep(0.01)
        self.push(bytes([4]) + struct.pack("<I", 100))
        self.busy = False

async def session(radio, name="cx", interactive=False):
    """A session with `radio` connected the way the connect command does it."""
    sess = kernel.MeshSession()
    sess.events = []
    sess.display = sess.events.append
    if interactive:
        sess.sync_on_connect = sess.preload_contacts = sess.auto_update_contacts = True
    mc = MeshCore(radio)
    assert await mc.connect()
    await connect_cmd.attach_companion(sess, mc, name)
    return sess, mc

class DoubleConnect(unittest.IsolatedAsyncioTestCase):
    async def run_par(self, *commands):
        self.radios = []
        async def connect_tcp(host, port=5000, timeout=10.0):
            self.radios.append(Radio())
            await asyncio.sleep(0.05)
            mc = MeshCore(self.radios[-1])
            await mc.connect()
            return mc
        sess = kernel.MeshSession()
        sess.display = lambda e: None
        with mock.patch.object(backend_companion, "connect_tcp", connect_tcp):
            res = await kernel.run(sess, {"par": list(commands)})
            again = await kernel.run(sess, {"cmd": "connect", "addr": "tcp:h2"})
        self.assertEqual(again.get("connected"), "h2", again)   # nothing stays reserved
        await sess.shutdown()
        return res

    async def test_same_target_twice(self):
        res = await self.run_par({"cmd": "connect", "addr": "tcp:h"}, {"cmd": "connect", "addr": "tcp:h"})
        self.assertCountEqual([r.get("connected") for r in res], ["h", None], res)   # either may win
        self.assertEqual(len(self.radios), 2)   # h once, then h2
        self.assertTrue(all(r.closed for r in self.radios))

    async def test_same_target_under_two_names(self):
        res = await self.run_par({"cmd": "connect", "addr": "tcp:h", "name": "a"}, {"cmd": "connect", "addr": "tcp:h", "name": "b"})
        self.assertEqual(sum(bool(r.get("connected")) for r in res), 1, res)
