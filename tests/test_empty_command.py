import asyncio
import contextlib
import io
import json
import unittest
from unittest.mock import AsyncMock, patch

from mccli2 import __main__, interactive

class Empty(unittest.TestCase):
    def test_empty_command(self):
        out = io.StringIO()
        with patch.object(interactive, "begin", AsyncMock()) as ui, contextlib.redirect_stdout(out):
            code = asyncio.run(__main__.main(["-c", ""]))
        ui.assert_not_called()
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out.getvalue().splitlines()[-1])["error_code"], 2)
