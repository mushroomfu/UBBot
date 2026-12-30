# SPDX-License-Identifier: MulanPSL-2.0
"""Test literal checks using synthetic named functions and comparison truth."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("proof_scope", ROOT/"engines/verified/review_feedback.py")
checks = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checks)


class Conditions(unittest.TestCase):
    def observed(self, row, source=""):
        flow="W03" if source else "W02"
        draft={"claim_verdicts": {"key": row}} if source else {"findings": [row]}
        base=deepcopy(draft)
        with patch.object(checks._PublicFiles,"read",return_value=source):
            notes=checks.inspect(ROOT,flow,draft)
        self.assertEqual(draft,base)
        for note in notes:
            self.assertEqual(set(note),{"code","path","message"})
            self.assertNotRegex(note["message"], r"copy_row|flush_batch|nrows|exit_batch|:\d")
        return {n["code"] for n in notes}

    def comparison(self,text):
        return "numeric_predicate" in self.observed(dict(impact=text))

    def test_claims(self):
        for a in (-7,0,1,19):
            for b in (0,1,19):
                for symbol,value in (("<",a<b),(">=",a>=b),(">",a>b),("<=",a<=b),("!=",a!=b),("==",a==b)):
                    with self.subTest(a=a,b=b,s=symbol):
                        self.assertFalse(self.comparison(f"The predicate ({a} {symbol} {b}) is {value}."))
                        self.assertTrue(self.comparison(f"Here {a} {symbol} {b} is {not value}."))

    def test_nondecimal(self):
        self.assertTrue(self.comparison("0x80 ≥ 0X80 为假。"))
        self.assertFalse(self.comparison("0x1f ≤ 32 为真。"))

    def test_one_bad_claim(self):
        self.assertTrue(self.comparison("6 < 7 is true. 6 >= 7 is true."))
        self.assertTrue(self.comparison("6 >= 7 is true. 6 < 7 is true."))

    def test_no_cast_or_alias_guess(self):
        for s in ("count < 9 is false.", "0.5 < 1 is false.", "If 2 < 4 is false.",
                  "!(2 < 4) is false.", "5 * 4 < 6 is false.", "2 + 6 < 7 is false."):
            self.assertFalse(self.comparison(s),s)

    SIMPLE = """static int flush_batch(int nrows)
{
    int ret;
    if (!nrows) {
        exit_batch();
        return -1;
    }
    copy_row(nrows);
    ret = 0;
    return 0;
}
"""

    def examine(self,claim,span,src=None):
        row={"rationale":claim,"evidence_location":"revisions/v2/io.c:"+span}
        return "earlier_exit" in self.observed(row,src or self.SIMPLE)

    def test_partial_path(self):
        self.assertTrue(self.examine("v2 flush_batch() calls copy_row(nrows).","8-10"))
        self.assertTrue(self.examine("v2 flush_batch() 返回 0。","8-10"))

    def test_path_constrained(self):
        for claim in ("v2 if nrows != 0, flush_batch() calls copy_row(nrows).",
                      "v2 flush_batch() 调用 copy_row(nrows) 时有输入条件。"):
            self.assertFalse(self.examine(claim,"8-10"))

    def test_complete_path(self):
        self.assertFalse(self.examine("v2 flush_batch() calls copy_row(nrows).","1-11"))

    def test_no_guard(self):
        self.assertFalse(self.examine("v2 flush_batch() calls copy_row(nrows).","8-10",
                                     self.SIMPLE.replace("return -1;", "ret = -1;")))

    def test_uncertain_or_quoted(self):
        for claim in ("v2 wrapper() calls copy_row(nrows).","v2 flush_batch() does not call copy_row(nrows).",
                      "v2 是否由 flush_batch() 调用 copy_row(nrows) 仍未知。"):
            self.assertFalse(self.examine(claim,"8-10"))


if __name__=="__main__":
    unittest.main()
