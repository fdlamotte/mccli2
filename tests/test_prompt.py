"""The prompt: a jq script, chosen with set_prompt.
Run: PYTHONPATH=src python -m unittest discover tests"""
import unittest

from prompt_toolkit.formatted_text import ANSI, to_plain_text

from mccli2.backend_mesh import MeshLink
from mccli2.interactive import Here, commands, navigation, prompt
from mccli2.interactive.process import process_line

from test_sec_contacts import contact, plain, session

class Prompt(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sess, self.mc = session(contact("Alice", "a1"))
        self.mc._self_info = {"name": "Node"}
        self.mc.channels = []
        self.here = navigation.here = Here(self.sess, "cx")
        self.results = []
        self.sess.display_result = self.results.append

    async def type(self, line):
        task = process_line(self.here, line)
        if task:
            await task

    async def test_typed_and_reset(self):
        await self.type(r"""set_prompt '"\(.device | green) \(.peer // "-")$ "'""")
        self.assertEqual(to_plain_text(ANSI(prompt.render(self.here))), "Node -$ ")
        await self.type("to Alice")
        await self.type("/set_prompt")
        self.assertIn(".device", self.results[-1]["prompt"])
        await self.type("/set_prompt -d")
        self.assertEqual(plain(prompt.render(self.here)), "cx/Alice|0> ")

    async def test_bad_script_is_refused(self):
        for script in ("(", ".conn + 1"):
            await self.type(f"set_prompt '{script}'")
            self.assertIn("error", self.results[-1], script)
        self.assertIsNone(self.sess.prompt)

    async def test_failing_later_falls_back(self):
        await self.type("""set_prompt 'if .peer then error("x") else "ok " end'""")
        self.assertEqual(plain(prompt.render(self.here)), "ok ")
        await self.type("to Alice")
        self.assertEqual(plain(prompt.render(self.here)), "cx/Alice|0> ")

    async def test_names_bring_no_escape_or_line(self):
        self.sess.prompt = ("", prompt.compiled(".peer"))   # no colors of its own
        self.assertEqual(prompt.render(Here(self.sess, "cx", "a\nb\x1b[31m")), "a b [31m")

    async def test_kind_contact_and_helpers(self):
        self.mc.channels = [{"channel_idx": 0, "channel_name": "#test", "channel_secret": "s3cret"}]
        self.mc.contacts["b2" * 32] = contact("Rpt\nroom", "b2", type=3)
        classic = ('if .conn == null then "/>" | bgray else (.companion + waiting | bgray) + if .target then '
                   '("/" | bgray) + colored(.target + route + scoped + ">") else ">" | bgray end end + " "')
        fn = prompt.compiled(classic)
        def shown(here):
            return fn(prompt.one_line(prompt.data(here)))
        room = Here(self.sess, "cx", "Rpt\nroom", {"cmd": "msg", "node": "b2" * 32})
        self.assertIn("\x1b[36mRpt room|0>", shown(room))
        self.assertEqual(prompt.data(room)["contact"]["type"], 3)
        channel = prompt.data(Here(self.sess, "cx", "#test", {"cmd": "chan", "chan": "0"}))
        self.assertEqual((channel["kind"], channel["channel"]), ("channel", {"channel_idx": 0, "channel_name": "#test"}))
        self.sess.add_connection(MeshLink(self.mc, contact("rep", "c3", type=2), "cx"), "rep")
        link = Here(self.sess, "rep")
        self.assertEqual(to_plain_text(ANSI(shown(link))), "cx/rep|0> ")
        self.assertIn("\x1b[35mrep", shown(link))
        self.assertEqual(to_plain_text(ANSI(shown(Here(self.sess)))), "/> ")

if __name__ == "__main__":
    unittest.main()
