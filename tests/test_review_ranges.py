# SPDX-License-Identifier: MulanPSL-2.0
"""Synthetic evidence ranges for versioned source reviews."""
import copy
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def _load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


feedback = _load("next_feedback", "engines/verified/review_feedback.py")
CODE = """static int send_item(int count)
{
    int token;
    if (!count) {
        trace();
        return DENIED;
    }
    submit(count);
    return DONE;
}

int noise(void)
{
    return IDLE;
}
"""
PLAIN = """int dispatch(int amount)
{
    int code;
    code = apply(amount);
    return code;
}
"""


class ProofWindows(unittest.TestCase):
    def review(self, code, span, reason, old=None):
        files = {"fixture/revisions/v2/a.c": code}
        row = dict(evidence_location="revisions/v2/a.c:" + span, rationale=reason)
        if old:
            files["fixture/revisions/v1/a.c"] = old[0]
            row.update(v1_evidence_location="revisions/v1/a.c:" + old[1],
                       invalidated_by_version_change=True)
        draft = {"claim_verdicts": {"check": row}}
        saved = copy.deepcopy(draft)
        with patch.object(feedback._PublicFiles, "read", side_effect=files.get):
            hints = feedback.inspect(ROOT, "W03", draft)
        self.assertEqual(saved, draft)
        for hint in hints:
            self.assertEqual(set(hint), {"code", "path", "message"})
            self.assertNotRegex(hint["message"], r"DENIED|DONE|IDLE|send_item|dispatch|第\s*\d+\s*行|:\d+")
        return {hint["code"]: hint["path"] for hint in hints}

    def test_absence_needs_the_entrance(self):
        reason = "v2 dispatch 调用 apply(amount)，未检查 amount。"
        self.assertIn("proof_entry", self.review(PLAIN, "3-5", reason))
        self.assertFalse(self.review(PLAIN, "1-4", reason))
        self.assertFalse(self.review(PLAIN, "4-5", "v2 dispatch forwards the result from apply(amount)."))

    def test_early_exit_vs_scoped_action(self):
        for note in ("v2 send_item always calls submit(count).",
                     "v2 send_item 无条件调用 submit(count)。"):
            self.assertIn("proof_guard", self.review(CODE, "8-9", note))
        self.assertFalse(self.review(CODE, "8-9", "v2 send_item 在检查成功后直接调用 submit(count)。"))
        self.assertFalse(self.review(CODE, "4-6", "v2 send_item returns DENIED if (!count)."))

    def test_missing_decisive_condition_with_intervening_statement(self):
        self.assertIn("proof_guard", self.review(CODE, "5-6", "v2 send_item returns DENIED if (!count)."))
        self.assertIn("proof_guard", self.review(CODE, "6", "v2 send_item returns DENIED if (!count)."))
        self.assertIn("proof_guard", self.review(CODE, "8-9", "v2 send_item returns DONE if (!count) is false."))
        self.assertFalse(self.review(CODE, "4-6", "v2 send_item returns DENIED if (!count)."))

    def test_post_call_status_is_not_a_precondition(self):
        reason = "v2 dispatch always calls apply(amount), then if (code) it logs a warning."
        self.assertIn("proof_entry", self.review(PLAIN, "4-5", reason))
        self.assertFalse(self.review(PLAIN, "4-5", "v2 dispatch always calls apply when amount is positive."))

    def test_negative_proof_may_need_later_branches(self):
        self.assertIn("proof_tail", self.review(CODE, "1-6", "v2 send_item never calls submit."))
        self.assertFalse(self.review(CODE, "1-9", "v2 send_item never calls cancel."))

    def test_scopes_do_not_cross_revisions(self):
        hints = self.review(PLAIN, "4-5", "v1 dispatch directly calls apply(amount) unconditionally. "
                            "v2 dispatch returns the result of apply(amount).", (PLAIN, "3-5"))
        self.assertEqual(hints, {"proof_entry": "claim_verdicts.check.v1_evidence_location"})
        self.assertFalse(self.review(PLAIN, "4-5", "v1 dispatch never calls cancel. "
                                     "v2 dispatch returns a code.", (PLAIN, "1-5")))

    def test_declarations_and_actions(self):
        reason = "v2 send_item checks count before calling submit."
        for code, span in ((CODE, "1-3"), ("extern int send_item(int count);", "1")):
            self.assertIn("declaration_only", self.review(code, span, reason))
        self.assertFalse(self.review("int send_item(int count);", "1", "v2 exposes the prototype."))
        self.assertFalse(self.review(PLAIN, "4", "v2 dispatch calls apply(amount)."))
        self.assertFalse(self.review("  .notify = send_item,", "1", "v2 registers the callback."))

    def test_two_functions_with_and_without_a_link(self):
        reason = "v2 send_item calls submit(count) and returns DONE."
        self.assertIn("side_function", self.review(CODE, "8-14", reason))
        self.assertFalse(self.review(CODE, "8-14", reason + " v2 noise returns IDLE."))
        linked = CODE.replace("return IDLE;", "return send_item(1);")
        self.assertFalse(self.review(linked, "8-14", reason))

    def test_separate_unrelated_function(self):
        reason = "v2 send_item() returns DONE."
        self.assertIn("side_function", self.review(CODE, "12-14", reason))
        self.assertFalse(self.review(CODE, "12-14", "v2 noise() returns IDLE."))
        linked = CODE.replace("submit(count);", "noise();")
        self.assertFalse(self.review(linked, "12-14", reason))

    def test_concrete_outcomes(self):
        self.assertIn("concrete_result", self.review(CODE, "4-6", "v2 send_item returns an error."))
        self.assertIn("concrete_result", self.review(CODE, "4-6", "v2 send_item 返回错误。"))
        self.assertFalse(self.review(CODE, "4-6", "v2 send_item returns DENIED if (!count)."))
        self.assertIn("return_outside", self.review(CODE, "4-5", "v2 send_item returns DENIED if (!count)."))

    def test_long_function_uses_local_proof(self):
        long = PLAIN.replace("    int code;", "    int code;\n" + "    trace();\n" * 31)
        reason = "v2 dispatch calls apply(amount) without checking amount."
        self.assertEqual(set(self.review(long, "L35-L36", reason)), {"proof_span"})
        self.assertFalse(self.review(long, "35-36", "v2 dispatch calls apply(amount)."))
        self.assertEqual(set(self.review(long, "1-36", reason)), {"citation_span"})

    def test_non_claims_and_quoted_lookalikes(self):
        for reason in ("v2 dispatch does not prove that other users always call it.",
                       "The claim that v2 dispatch always calls apply is disputed.",
                       "v2 dispatch 的运行时间没有记录，未提供硬件证据。"):
            self.assertFalse(self.review(PLAIN, "4-5", reason))
        text = PLAIN.replace("int code;", "int code; /* if (skip) return DENIED; */ char c = '}';")
        self.assertEqual(set(self.review(text, "4-5", "v2 dispatch always calls apply(amount).")),
                         {"proof_entry"})

    def test_definition_and_inactive_scope(self):
        code = "int test(int key)\n{\n    return key;\n}\n"
        self.assertFalse(self.review(code, "3", "v2 test returns key. A different worker never calls cancel."))
        self.assertFalse(self.review(code, "3", "v2 test returns key if present."))
        self.assertFalse(self.review(code, "3", "v2 无法判断其他调用者是否无条件调用 test。"))


if __name__ == "__main__":
    unittest.main()
