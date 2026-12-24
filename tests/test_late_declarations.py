# SPDX-License-Identifier: MulanPSL-2.0
from pathlib import Path
import runpy
import unittest

review = runpy.run_path(str(Path(__file__).resolve().parents[1] / "evals/cannbot/delivery.py"))["late_declarations"]


class Dependencies(unittest.TestCase):
    def setUp(self):
        self.change = b"+++ b/handler.c\n+ struct action_msg request = {0};\n+ fill(&request, SEND_ACTION);\n"
        self.header = b"+++ b/wire.h\n+struct action_msg {\n+ int status;\n+};\n+ SEND_ACTION = 0x13,\n"
    def test_definition_first(self):
        self.assertEqual(list(review([self.change, self.header])), [(1, 2, "action_msg", "SEND_ACTION")])
        self.assertFalse(list(review([self.header, self.change])))
    def test_skip_ambiguous(self):
        for old,new in [(b"request =", b"*request ="), (b"fill(&request, SEND_ACTION)", b'log("SEND_ACTION")'),
                        (b"fill", b"// fill"), (b"SEND_ACTION", b"OTHER_ID"), (b"struct", b"#ifdef EXTRA\n+ struct")]:
            self.assertFalse(list(review([self.change.replace(old, new), self.header])))
        self.assertFalse(list(review([self.change, self.header + b"- SEND_ACTION = 12,\n"])))
        self.assertFalse(list(review([self.change.replace(b".c", b".txt"), self.header])))
