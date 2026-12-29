"""On a link to a node, contact_name can be typed name.
Run: PYTHONPATH=src python -m unittest discover tests"""
import unittest

from mccli2 import commands, kernel
from mccli2.backend_mesh import MeshLink

class ShortNames(unittest.TestCase):
    def test_same_command(self):
        for name in ("info", "trace"):
            self.assertIs(kernel.COMMANDS[(MeshLink, name)], kernel.COMMANDS[(MeshLink, "contact_" + name)])

if __name__ == "__main__":
    unittest.main()
