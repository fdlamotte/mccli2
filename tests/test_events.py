"""Events: one path to the frontend, tagged with their source; messages fetched only when asked.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import contextlib
import io
import re
import unittest
from unittest.mock import AsyncMock

from meshcore import MeshCore
from meshcore.events import Event, EventType, EventDispatcher
from meshcore.meshcore_parser import MeshcorePacketParser

from mccli2 import kernel, backend_companion
from mccli2.backend_mesh import MeshLink
from mccli2.helpers.json_tools import event_to_dict
from mccli2.interactive import formatter
from mccli2.commands.events import attach_event, detach_event
from mccli2.commands.companion import auto_fetch

class Radio:
    """A companion with its message queue, as far as events go."""
    def __init__(self):
        self.dispatcher, self.queued, self.contacts = EventDispatcher(), [], {}
        self.commands = AsyncMock()
        self.commands.get_msg.side_effect = self.get_msg

    start_auto_message_fetching = MeshCore.start_auto_message_fetching   # the real ones
    stop_auto_message_fetching = MeshCore.stop_auto_message_fetching

    def unsubscribe(self, subscription):
        subscription.unsubscribe()

    def subscribe(self, *args):
        return self.dispatcher.subscribe(*args)

    def wait_for_event(self, *args, **kwargs):
        return self.dispatcher.wait_for_event(*args, **kwargs)

    def get_contact_by_key_prefix(self, prefix):
        return None

    async def get_msg(self):
        if not self.queued:
            return Event(EventType.NO_MORE_MSGS, {})
        ev = self.queued.pop(0)
        await self.dispatcher.dispatch(ev)
        return ev

def message(text, txt_type=0):
    payload = {"pubkey_prefix": "aabbccddeeff", "txt_type": txt_type, "text": text}
    return Event(EventType.CONTACT_MSG_RECV, payload, dict(payload))

class Events(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sess, self.shown = kernel.MeshSession(), []
        self.sess.display = self.shown.append

    async def asyncSetUp(self):
        self.mc = Radio()
        await self.mc.dispatcher.start()
        self.sess.add_connection(self.mc, "cx")
        self.mc.receive = backend_companion.receiver(self.mc, lambda ev: self.sess.emit(ev, "cx"))

    async def settle(self):
        await asyncio.sleep(0.3)

    async def test_source(self):
        self.sess.emit({"n": 1}, "a")
        self.sess.emit({"n": 2})
        self.assertEqual([(e["n"], e["source"]) for e in self.shown], [(1, "a"), (2, "-")])

    async def test_a_slow_name_does_not_change_the_order(self):
        async def get_channel(idx):
            await asyncio.sleep(0.05)
            return Event(EventType.ERROR, {})
        self.mc.commands.get_channel.side_effect = get_channel
        for type in backend_companion.MESSAGES:
            self.mc.subscribe(type, self.mc.receive)
        await self.mc.dispatcher.dispatch(Event(EventType.CHANNEL_MSG_RECV, {"channel_idx": 0, "text": "first"}))
        await self.mc.dispatcher.dispatch(message("second"))
        await self.mc.dispatcher.stop()   # as disconnect does: nothing is left behind
        self.assertEqual([e["text"] for e in self.shown], ["first", "second"])

    async def test_attach_once_then_detach(self):
        advert = Event(EventType.ADVERTISEMENT, {"public_key": "aa"})
        for _ in range(2):
            await attach_event(self.mc, self.sess, "advert")
        self.assertEqual(await attach_event(self.mc, self.sess), {"attached": ["advert"]})
        await self.mc.dispatcher.dispatch(advert)
        await self.settle()
        await detach_event(self.mc, self.sess, "advert")
        self.assertEqual(await attach_event(self.mc, self.sess), {"attached": []})
        await self.mc.dispatcher.dispatch(advert)
        await self.settle()
        self.assertEqual([e["source"] for e in self.shown], ["cx"])
        with self.assertRaises(kernel.CmdError):
            await detach_event(self.mc, self.sess, "advert")

    async def test_start_and_stop_fetching(self):
        self.mc.subscribe(EventType.CONTACT_MSG_RECV, self.mc.receive)
        async def arrives(text):
            self.mc.queued.append(message(text))
            await self.mc.dispatcher.dispatch(Event(EventType.MESSAGES_WAITING, {}))
            await self.settle()
        self.mc.queued.append(message("stored"))
        self.assertEqual(await auto_fetch(self.mc), {"auto_fetch": "off"})
        self.assertEqual(await auto_fetch(self.mc, "on"), {"auto_fetch": "on"})
        await auto_fetch(self.mc, "on")   # twice does no harm
        self.assertEqual(await auto_fetch(self.mc), {"auto_fetch": "on"})
        await arrives("live")
        self.assertEqual(await auto_fetch(self.mc, "off"), {"auto_fetch": "off"})
        with self.assertRaises(kernel.CmdError):
            await auto_fetch(self.mc, "maybe")
        await arrives("later")
        self.assertEqual([e["text"] for e in self.shown], ["stored", "live"])
        self.assertEqual(len(self.mc.queued), 1)

    async def test_cli_reply_leaves_fetching_as_it_was(self):
        self.mc.subscribe(EventType.CONTACT_MSG_RECV, self.mc.receive)

        async def send_cmd(contact, text):
            self.mc.queued += [message("hello"), message("v1.0", txt_type=1)]
            await self.mc.dispatcher.dispatch(Event(EventType.MESSAGES_WAITING, {}))
            return Event(EventType.MSG_SENT, {})
        self.mc.commands.send_cmd.side_effect = send_cmd

        link = MeshLink(self.mc, {"public_key": "aabbccddeeff" + "0" * 52, "adv_name": "rpt"}, "cx")
        self.assertEqual(await link.cmd("ver"), "v1.0")
        self.assertFalse(backend_companion.is_auto_fetching(self.mc))
        await self.settle()
        self.assertEqual([e["text"] for e in self.shown], ["hello"])   # not lost

class RxLog(unittest.IsolatedAsyncioTestCase):
    def shown(self, ev):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            formatter.display_formatted({**event_to_dict(ev), "source": "cx"})
        return re.sub("\x1b\\[[0-9;]*m", "", out.getvalue()).strip()

    async def test_advert(self):
        key = bytes(range(32))
        packet = bytes([0x11, 0x01, 0xab]) + key + bytes(4) + bytes(64) + bytes([0x12])   # repeater with a position
        packet += (45500000).to_bytes(4, "little") + (-73500000).to_bytes(4, "little", signed=True)
        log = await MeshcorePacketParser().parsePacketPayload(packet, {"snr": 6.5, "rssi": -80})
        ev = Event(EventType.RX_LOG_DATA, log)
        mc = Radio()
        self.assertIn("Advert for 000102030405/REP", self.shown(backend_companion.name_advert(mc, ev)))
        mc.get_contact_by_key_prefix = lambda prefix: {"adv_name": "hill"}
        line = self.shown(backend_companion.name_advert(mc, ev))
        for part in ("[cx] Advert for hill/REP at ", "coords: 45.5,-73.5", "path: [ab] snr: 6.5dB rssi: -80"):
            self.assertIn(part, line)

    def test_channel_message_and_other_packets(self):
        payload = {"payload_typename": "GRP_TXT", "chan_name": "#test", "message": "bob: hi", "path": "abcd", "snr": 6.5, "rssi": -80}
        self.assertEqual(self.shown(Event(EventType.RX_LOG_DATA, payload)), "[cx] #test bob: hi [abcd] snr: 6.5dB rssi: -80")
        self.assertEqual(self.shown(Event(EventType.RX_LOG_DATA, {"payload_typename": "ACK"})), "")

if __name__ == "__main__":
    unittest.main()
