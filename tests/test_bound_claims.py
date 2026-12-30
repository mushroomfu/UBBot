# SPDX-License-Identifier: MulanPSL-2.0
"""Draft diagnostics must point at evidence gaps without offering replacement values."""
import copy
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("checks", ROOT/"engines/verified/review_feedback.py")
checks = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checks)


class BoundClaims(unittest.TestCase):
    def observed(self, phase, draft, files=None):
        start = copy.deepcopy(draft)
        with patch.object(checks._PublicFiles, "read", side_effect=(files or {}).get):
            hints = checks.inspect(ROOT, phase, draft)
        self.assertEqual(draft, start)
        for hint in hints:
            self.assertEqual(set(hint), {"code", "path", "message"})
            self.assertNotRegex(hint["message"], r"post_job|submit_task|drop_task|:L?\d|2048|1024")
        return {h["code"]: h["path"] for h in hints}

    def initial(self, reason):
        return self.observed('W02', {"findings": [{"rationale": reason}]})

    def test_bytes(self):
        self.assertFalse(self.initial("2 KiB - 512 bytes = 1536 bytes."))
        self.assertIn("arithmetic_chain", self.initial("2 KiB - 512 bytes = 1537 bytes."))

    def test_word_operations(self):
        self.assertFalse(self.initial("17 bytes minus 1 byte, or 16 bytes."))
        self.assertIn("arithmetic_chain", self.initial("17 bytes minus 1 byte, or 18 bytes."))

    def test_products(self):
        self.assertFalse(self.initial("0x10 * 128 bytes = 2 KiB."))
        self.assertIn("arithmetic_chain", self.initial("0x10 * 128 bytes = 1 KiB."))

    def test_dimensions(self):
        self.assertIn("unit_chain", self.initial("2 pages plus 2 pages yields 4 bytes."))
        self.assertIn("unit_chain", self.initial("8 bits * 2 = 16 bytes."))

    def test_signed(self):
        self.assertFalse(self.initial("-3 - -4 = 1."))
        self.assertIn("arithmetic_chain", self.initial("-3 - -4 = -7."))

    def test_partial_equations(self):
        for text in ("If 7 - 2 = 3.", "Not 8 - 3 = 9.", "1 + 2 + 3 = 6.",
                     "x * 2 + 4 = 5.", "2.5 + 0.5 = 3.", "2 * 3 = 4 + 2.",
                     "msg->old - 8 = 42.", "2 pages * 4 KiB = 8 KiB."):
            with self.subTest(text=text):
                self.assertFalse(self.initial(text))

    def review(self, reason, span="1-6", old=True):
        def proc(callee):
            return ("int post_job(int code)\n{\n    if (code)\n        return -1;\n"
                    f"    {callee}(code);\n    return 0;\n}}\n")
        files = {"fixture/revisions/v2/src.c": proc("submit_task"),
                 "fixture/revisions/v1/src.c": proc("drop_task")}
        row = {"evidence_location": "revisions/v2/src.c:" + span, "rationale": reason}
        if old:
            row.update(v1_evidence_location="revisions/v1/src.c:1-7",
                       invalidated_by_version_change=True)
        return self.observed("W03", {"claim_verdicts": {"x": row}}, files)

    def test_scoped(self):
        self.assertFalse(self.review("v1 post_job() 调用 drop_task()。v2 post_job() 调用 submit_task()。"))

    def test_swapped(self):
        self.assertIn("version_action", self.review(
            "v1 post_job() 调用 submit_task()。v2 post_job() 调用 drop_task()。"))

    def test_wrong_side_only(self):
        self.assertIn("version_action", self.review(
            "v1 post_job() calls drop_task(). v2 post_job() calls drop_task()."))

    def test_missing_action(self):
        self.assertIn("action_outside", self.review("v2 post_job() calls submit_task().", "1-4", False))

    def test_negative_call(self):
        for text in ("v2 post_job() 不再调用 drop_task()。", "v2 post_job() never calls drop_task().",
                     "v2 post_job() does not call drop_task().", "v2 post_job() 尚未调用 drop_task()。"):
            with self.subTest(text=text):
                self.assertNotIn("version_action", self.review("v1 post_job() 调用 drop_task()。" + text))

    def test_paths_and_members_are_not_versioned_facts(self):
        for reason in ("revisions/v1/src.c:1-7", "result.v1.flag", "out->v1"):
            with self.subTest(reason=reason):
                self.assertIn("version_scope", self.review(reason + " v2 post_job() 调用 submit_task()。"))

    def test_other_function(self):
        self.assertNotIn("version_action", self.review(
            "v1 post_job() calls drop_task(). v2 wrapper() calls drop_task()."))

    def test_conditional_and_incomplete(self):
        self.assertNotIn("version_action", self.review(
            "v1 post_job() calls drop_task(). v2 post_job() would call drop_task()."))
        self.assertNotIn("version_action", self.review("v2 post_job() calls drop_task().", old=False))


if __name__ == "__main__":
    unittest.main()
