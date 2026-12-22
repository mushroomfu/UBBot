# SPDX-License-Identifier: MulanPSL-2.0
"""Check the W02 -> W03 prior-claim contract at both component entry points."""
import copy
import unittest

from engines.recheck_component import normalize_recheck_findings, run_isolated_recheck_process


class ClaimContractTests(unittest.TestCase):
    def setUp(self):
        self.claim = {"claim_id": "REV-11", "suspected_scope": "src/demo.c: sample()",
                      "statement": "The earlier change affected sample()."}

    def test_normalization_is_idempotent_and_does_not_invent_evidence(self):
        before = copy.deepcopy(self.claim)
        row, = normalize_recheck_findings([self.claim])
        self.assertEqual(self.claim, before)
        self.assertEqual(row["id"], "REV-11")
        self.assertEqual(row["file"], "src/demo.c")
        self.assertEqual(row["summary"], self.claim["statement"])
        self.assertNotIn("line", row)
        self.assertNotIn("evidence", row)
        self.assertEqual(normalize_recheck_findings([row]), [row])
        canonical = dict(id="A", file="lib/a.c", line=44, evidence="example")
        self.assertEqual(normalize_recheck_findings([canonical]), [canonical])

    def test_conflicting_or_malformed_claims_are_not_silently_rebound(self):
        for update in (dict(id="OTHER"), dict(file="else.c"), dict(claim_id=" "),
                       dict(suspected_scope="../demo.c: example"), dict(suspected_scope="/tmp/x.c"),
                       dict(suspected_scope="C:\\tmp\\file.c"), dict(suspected_scope=None)):
            with self.subTest(update=update), self.assertRaises(ValueError):
                normalize_recheck_findings([{**self.claim, **update}])
        with self.assertRaises(ValueError):
            normalize_recheck_findings([self.claim, self.claim])

    def test_worker_receipt_is_independent_of_the_verdict(self):
        report = run_isolated_recheck_process(
            change_id="X", source_commit="a" * 40, reviewer_session_id="author",
            patch_text="--- a/src/demo.c\n+++ b/src/demo.c\n@@ -1 +1 @@\n-old\n+new\n",
            findings=[self.claim],
        )
        self.assertTrue(report["session_receipt_verified"])
        row, = report["verdicts"]
        self.assertEqual(row["finding_id"], self.claim["claim_id"])
        self.assertEqual(row["evidence_location"], "src/demo.c:0")
        self.assertEqual(row["verdict"], "insufficient")
        self.assertNotIn("finding_file_anchor", row["missing_materials"])
        self.assertTrue(row["missing_materials"])
