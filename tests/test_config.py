"""The configuration directory: history without secrets, init script.
Run: PYTHONPATH=src python -m unittest discover tests"""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mccli2.interactive import config, frontend

class Config(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "mccli2"

    def test_history_keeps_no_secret_on_disk(self):
        history = config.open_history(self.dir)
        secrets = ["login hunter2", "./login -a -phunter2", "connect rpt name hunter2",
                   "cmd password hunter2", "ver ; login hunter2", "set guest.password hunter2"]
        for line in [*secrets, "login", "contacts"]:
            history.append_string(line)
        self.assertNotIn("hunter2", (self.dir / "history").read_text())
        self.assertEqual(sorted(config.open_history(self.dir).load_history_strings()), ["contacts", "login"])
        self.assertIn("login hunter2", history.get_strings())   # still there for this session

    def test_script_asked_for(self):
        self.dir.mkdir()
        (self.dir / "other").write_text("/scan\n")
        (self.dir / "init").write_text("/help\n")
        self.assertEqual(config.init_lines(self.dir, str(self.dir / "other")), ["/scan"])
        with self.assertRaises(ValueError):
            config.init_lines(self.dir, str(self.dir / "missing"))

    def test_init_lines(self):
        self.assertEqual(config.init_lines(self.dir), [])
        self.dir.mkdir()
        (self.dir / "init").write_text("# comment\n\n/scan\n  # other\n/connect x\n")
        self.assertEqual(config.init_lines(self.dir), ["/scan", "/connect x"])

class Script(unittest.IsolatedAsyncioTestCase):
    async def test_one_line_after_the_other(self):
        done = []
        async def work(line):
            await asyncio.sleep(0.02 if line == "a" else 0)
            done.append(line)
        with patch.object(frontend, "process_line", lambda here, line: asyncio.create_task(work(line))):
            await frontend.run_script(None, ["a", "b"])
        self.assertEqual(done, ["a", "b"])

if __name__ == "__main__":
    unittest.main()
