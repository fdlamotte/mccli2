"""A contact can be completed from the beginning of its public key, one byte at least.
Run: PYTHONPATH=src python -m unittest discover tests"""
import unittest

from mccli2.helpers.completion import candidates
from mccli2.interactive import Here, navigation
from mccli2.interactive.completer import candidates as at_prompt

from test_sec_contacts import contact, session

class KeyPrefix(unittest.TestCase):
    def setUp(self):
        self.sess, _ = session(contact("Alice", "a1"), contact("Bob", "b2"),
                               contact("Hill", "c3", 2), contact("", "d4"))

    def texts(self, line):
        return [c.text for c, _, _ in candidates(self.sess, line, "cx")]

    def test_from_one_byte(self):
        self.assertEqual(self.texts("msg a1"), ["a1" * 6])
        self.assertEqual(self.texts("msg A1A"), ["a1" * 6])
        self.assertEqual(self.texts("contact_info d4"), ["d4" * 6])   # no name

    def test_not_below_one_byte(self):
        self.assertNotIn("a1" * 6, self.texts("msg "))
        self.assertEqual(self.texts("msg c"), [])
        self.assertNotIn("d4" * 6, self.texts("msg "))

    def test_connect_only_to_connectables(self):
        self.assertEqual(self.texts("connect c3"), ["c3" * 6])
        self.assertEqual(self.texts("connect a1"), [])

    def test_to(self):
        here = navigation.here = Here(self.sess, "cx")
        self.addCleanup(setattr, navigation, "here", None)
        def inserts(line):
            return [insert for _, _, insert in at_prompt(here, line)]
        self.assertEqual(inserts("to b2"), ["b2" * 6])
        self.assertEqual(inserts("to /cx/b2"), ["/cx/" + "b2" * 6])
        self.assertEqual(inserts("to c3"), [])   # no chat with a repeater
        here.peer = "Alice"
        self.assertEqual(at_prompt(here, "/to ../b2")[0][2], "../" + "b2" * 6)

if __name__ == "__main__":
    unittest.main()
