"""helpers/line_parser reads a line itself; shlex is the reference for what its words must be.
Run: PYTHONPATH=src python -m unittest discover tests"""
import random
import shlex
import unittest

from mccli2.helpers.line_parser import parse_line, last_command

ALPHABET = list("ab \t'\"\\;&|>\u00a0\x0c#=-")

def lines(n, seed=1):
    rnd = random.Random(seed)
    for _ in range(n):
        yield "".join(rnd.choice(ALPHABET) for _ in range(rnd.randint(1, 12)))

class LineParser(unittest.TestCase):
    def test_words_are_shlex_words(self):
        for line in lines(50000):
            try:
                steps, out = parse_line(line)
            except ValueError:
                continue
            for step in steps:
                for text, words in step:
                    self.assertEqual(shlex.split(text), words, line)

    def test_completion_words_are_shlex_words(self):
        for line in lines(50000, seed=2):
            if any(c in line for c in ";&|>") or line[-1] in " \t\r\n\\":
                continue
            try:
                expected = shlex.split(line)
            except ValueError:   # a quote left open: shlex has no answer, completion has
                continue
            self.assertEqual(last_command(line)[0], expected, line)
            self.assertEqual(last_command(line + " ")[0], expected + [""], line)

    def test_operators(self):
        self.assertEqual(parse_line("a ; b & c > f")[1], {"file": "f", "append": False})
        self.assertEqual([[t for t, w in s] for s in parse_line("a ; b & c")[0]], [["a"], ["b", "c"]])
        self.assertEqual(parse_line("a | jq '.x | .y'")[1], {"pipe": "jq '.x | .y'"})
        self.assertEqual(parse_line('msg bob "x ; y"')[0], [[('msg bob "x ; y"', ["msg", "bob", "x ; y"])]])
        for bad in ("a ;", "; a", "a |", "a > b c", '"open', "a \\"):
            with self.assertRaises(ValueError, msg=bad):
                parse_line(bad)

    def test_completion_follows_operators(self):
        self.assertEqual(last_command("help ; he"), (["he"], 7))
        self.assertIsNone(last_command("help | he"))
        self.assertIsNone(last_command("help > he"))

if __name__ == "__main__":
    unittest.main()
