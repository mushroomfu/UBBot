# SPDX-License-Identifier: MulanPSL-2.0
from pathlib import Path
import runpy
import unittest

CHECK = Path(__file__).resolve().parents[1]/"skills/ub-workflow/scripts/native_edit_review.py"
review = runpy.run_path(str(CHECK))["inspect_changes"]


class NativeReview(unittest.TestCase):
    def test_declaration(self):
        original = {"dev.c": "return STATE_IDLE;"}
        proposed = {"dev.c": "return STATE_NEW;"}
        self.assertEqual(review(original, proposed, ["enum state { STATE_IDLE, STATE_NEW };"]), [])
        warn = review(original, proposed, ["// STATE_NEW\n#define STATE_IDLE 0"])
        self.assertEqual([q["code"] for q in warn], ["unseen_symbol"])
        self.assertEqual(proposed, {"dev.c": "return STATE_NEW;"})

    def test_new_declaration_and_comments(self):
        original = {"dev.c": "return 1;"}
        self.assertFalse(review(original, {"dev.c": "#define MY_BIT 2\nreturn MY_BIT;"}, []))
        self.assertFalse(review(original, {"dev.c": 'puts("MY_BIT"); /* NEW_FLAG */'}, []))

    def test_cursor(self):
        before = {"p.c": ""}
        loop = 'while ((item = strtok_r(cursor, ",", &save)) != NULL) { consume(item); }'
        self.assertEqual(review(before, {"p.c": loop}, [])[0]["code"], "tokenizer_restart")
        self.assertEqual(review(before, {"p.c": loop.replace("cursor", "NULL")}, []), [])
        self.assertEqual(review(before, {"p.c": loop.replace("consume", "cursor = NULL; consume")}, []), [])
        self.assertEqual(review({"p.c": loop}, {"p.c": loop + "\n"}, []), [])

    def test_state_transport(self):
        old = {"d.c": "send_state(dev, 0);"}
        updated = {"d.c": "send_state(dev, STATE_READY);"}
        self.assertEqual([i["code"] for i in review(old, updated, ["enum { STATE_READY };"])], ["status_contract"])
        for new in ("send_state(dev, 0); send_state(dev, STATE_READY);",
                    "send_state(other, STATE_READY);", "/* send_state(dev, STATE_READY); */",
                    "send_value(dev, STATE_READY);", "send_state(dev, 0);"):
            self.assertFalse(review(old, {"d.c": new}, ["enum { STATE_READY };"]))

    def test_path_mismatch(self):
        with self.assertRaises(ValueError):
            review({"other.c": ""}, {"p.c": "return 1;"}, [])
