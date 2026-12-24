# SPDX-License-Identifier: MulanPSL-2.0
"""Regression tests based on generic examples, without reference submissions."""
from pathlib import Path
import copy
import json
import runpy
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/ub-workflow/scripts"
NATIVE = runpy.run_path(str(ROOT / "evals/cannbot/delivery.py"))
CHECKS = runpy.run_path(str(SCRIPTS / "submission_preflight.py"))
REVIEW = runpy.run_path(str(SCRIPTS / "preflight_w04.py"))["_inspect_operation_chain"]


class DeliveryAndReview(unittest.TestCase):
    def test_provisional_intent(self):
        flag = NATIVE["provisional_write"]
        for sample in ("Report pending.", "Probing source text for match", "此调用为误操作，请忽略。"):
            self.assertTrue(flag({"report": sample}))
        for sample in ("CI is pending. No update has been merged.", "No test report was provided.",
                       "The device probe returns the documented error after the change."):
            self.assertFalse(flag({"report": sample}))
        self.assertTrue(flag(dict(report="Attempt", edits=[dict(old="a\nb\nc\nd", new="x")])))
        self.assertFalse(flag(dict(report="Rename", edits=[dict(old="previous", new="x")])))

    def test_complete_metadata(self):
        check = NATIVE["missing_delivery_fields"]
        spec = dict(original_author_signoff="Signed-off-by: Contributor",
                    required_subsystem_prefix="lib: ", source_fork_branch="fix/summary",
                    target_upstream_branch="release-a", required_build_configs=["checked", "plain"],
                    platform_events=[dict(commit="change-3"), dict(commit="change-4")])
        entries = ["Signed-off-by: Contributor", "lib: update", "fix/summary", "release-a",
                   "checked", "plain", "change-3", "change-4"]
        with tempfile.TemporaryDirectory() as td:
            where = Path(td)
            (where / "environment.json").write_text(json.dumps(dict(delivery=spec)), encoding="utf8")
            self.assertFalse(check(where, "\n".join(entries)))
            for i in range(len(entries)):
                self.assertTrue(check(where, "\n".join(entries[:i] + entries[i + 1:])))
            for old, other in (("fix/summary", "fix/summary-extra"),
                               ("change-3", "change-33"), ("checked", "unchecked")):
                self.assertTrue(check(where, "\n".join(entries).replace(old, other)))
            with self.assertRaises(ValueError):
                NATIVE["write"](where, "W01", dict(report="Report pending."), where)

    def test_public_location(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "fixture/revisions/v2/api.c"
            path.parent.mkdir(parents=True)
            path.write_text("int read_state(void)\n{\n  int rc;\n  if (rc)\n    return rc;\n}\n", encoding="utf8")
            def check(loc):
                review = CHECKS["Review"](td)
                item = dict(verdict="insufficient", evidence_location=loc,
                            checked_materials=["revisions/v2/api.c"])
                CHECKS["_location_context"](review, item, "claim", "External callers may receive error RC_FAILED.")
                return [x["code"] for x in review.issues]
            self.assertIn("declaration_only", check("revisions/v2/api.c:1-3"))
            self.assertFalse(check("revisions/v2/api.c:1-5"))
            self.assertIn("primary_branch", check("revisions/v2/status.json:1-3"))
            self.assertFalse(check("revisions/v2/../other.c:1-3"))

    def test_measured_operation(self):
        def codes(target, yes, no):
            row = dict(target_check=target, expected_if_true=yes, expected_if_false=no)
            before = copy.deepcopy(row)
            results = []
            REVIEW(row, lambda key, code, msg, level: results.append((code, level)))
            self.assertEqual(row, before)
            self.assertTrue(all(level == "warning" for _, level in results))
            return {a for a, _ in results}
        command = "ethtool -L demo0 combined 4"
        good = "Run the control. Run " + command + " for the intervention."
        self.assertFalse(codes(good, "Write accepted", "Write accepted but endpoint unchanged"))
        self.assertIn("measured_command_changed", codes(good, command, command + "0"))
        self.assertIn("invalid_intervention", codes(good, command, "Installation failed."))
        self.assertIn("cleanup_command", codes(good + " Restore with ethtool -L demo0 combined 2.", "OK", "Unchanged"))
        self.assertIn("operational_steps", codes("Control: original. Intervention: altered.", "OK", "Unchanged"))
        self.assertFalse(codes("Compare two captures.", "Rise", "Fall"))


if __name__ == "__main__":
    unittest.main()
