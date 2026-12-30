"""trace waits as long as the companion suggests, and no answer is an error.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import unittest
from unittest.mock import AsyncMock, Mock

from meshcore import MeshCore
from meshcore.events import Event, EventType

from mccli2 import kernel, commands
from mccli2.helpers.errors import ERR_NO_REPLY

class TraceWait(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mc = MeshCore(Mock(), default_timeout=0.05)   # shorter than what the trace takes
        await self.mc.dispatcher.start()
        self.addAsyncCleanup(self.mc.dispatcher.stop)
        self.mc.commands = AsyncMock()
        self.sess = kernel.MeshSession()
        self.sess.add_connection(self.mc, "cx")

    async def trace(self, suggested_timeout, answers_after=None):
        async def send_trace(tag, **kwargs):
            if answers_after is not None:
                answer = Event(EventType.TRACE_DATA, {"tag": tag, "path": []}, {"tag": tag})
                asyncio.get_running_loop().call_later(answers_after, lambda: asyncio.ensure_future(self.mc.dispatcher.dispatch(answer)))
            return Event(EventType.MSG_SENT, {"suggested_timeout": suggested_timeout})
        self.mc.commands.send_trace.side_effect = send_trace
        return await kernel.run(self.sess, {"cmd": "trace", "conn": "cx", "path": "6a"})

    async def test_answer_later_than_the_default_wait(self):
        res = await self.trace(1000, answers_after=0.2)
        self.assertEqual(res.get("mc_event_name"), "TRACE_DATA", res)

    async def test_listening_given_up_before_the_suggested_time(self):   # past 10 minutes
        self.mc.wait_for_event = AsyncMock(return_value=None)
        res = await self.trace(900_000)
        self.assertEqual(res.get("error_code"), ERR_NO_REPLY, res)

    async def test_no_answer(self):
        res = await self.trace(200)
        self.assertEqual(res.get("error_code"), ERR_NO_REPLY, res)
