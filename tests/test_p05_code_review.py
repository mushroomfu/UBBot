# SPDX-License-Identifier: MulanPSL-2.0
"""Tests for P05 / U19 / W02 Generic Code Quality Review."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

UBBOT_ROOT = Path(__file__).resolve().parents[1]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.code_review import review_change
from engines.delivery_preview import compute_series_digest
from engines.recheck_component import compute_patch_digest
from engines.report_schema import validate_report


class TestP05CodeReview(unittest.TestCase):
    def setUp(self) -> None:
        self.fixture_dir = UBBOT_ROOT / "evals" / "fixtures" / "w02_cli_column_rename"
        self.sha = "b" * 40

    def test_ordinary_project_breaking_vs_compatible_control_readonly(self) -> None:
        breaking = (self.fixture_dir / "breaking.patch").read_text(encoding="utf-8")
        compatible = (self.fixture_dir / "compatible.patch").read_text(encoding="utf-8")

        # 1. Breaking patch: catches duration_ms removal + missing regression test, marks build/test not_run, read-only verified
        rep_bad = review_change(
            change_id="u19-breaking",
            source_commit=self.sha,
            patch_text=breaking,
            requirements={"preserve_fields": ["duration_ms"]},
            target_dir=self.fixture_dir,
        )
        self.assertEqual(validate_report(rep_bad), [])
        self.assertEqual(rep_bad["status"], "passed")  # review step executed cleanly; findings list records issues
        cats = {f["category"] for f in rep_bad["findings"]}
        self.assertIn("public_interface_compatibility", cats)
        self.assertIn("test_coverage", cats)
        for f in rep_bad["findings"]:
            for req_key in ("source_commit", "file", "line", "evidence", "impact"):
                self.assertTrue(f.get(req_key), f"finding missing {req_key}")
        self.assertTrue(any(u["status"] == "not_run" for u in rep_bad["unverified_items"]))

        # 2. Compatible control patch: 0 false positives!
        rep_ok = review_change(
            change_id="u19-compatible",
            source_commit=self.sha,
            patch_text=compatible,
            requirements={"preserve_fields": ["duration_ms"]},
            target_dir=self.fixture_dir,
        )
        self.assertEqual(validate_report(rep_ok), [])
        self.assertEqual(rep_ok["findings"], [])

    def test_w01_invocation_enforces_compile_and_test_receipts(self) -> None:
        compatible = (self.fixture_dir / "compatible.patch").read_text(encoding="utf-8")
        # Without W01 receipts -> blocked!
        rep_blocked = review_change(
            change_id="w01-missing-receipts",
            source_commit=self.sha,
            patch_text=compatible,
            invoked_by="W01",
        )
        self.assertEqual(rep_blocked["status"], "blocked")

        # With bound W01 provenance compile & test receipts -> passed
        tree_a = "a" * 40
        tree_b = "c" * 40
        patch_digest_a = compute_patch_digest(compatible)
        series_digest_a = compute_series_digest(self.sha, [compatible])
        other_patch = compatible + "\n# alternate patch\n"
        patch_digest_b = compute_patch_digest(other_patch)
        series_digest_b = compute_series_digest(self.sha, [other_patch])

        compile_a = {
            "receipt_kind": "compile_verification",
            "command": "make",
            "exit_code": 0,
            "base_commit": self.sha,
            "target_tree": tree_a,
            "patch_digest": patch_digest_a,
            "series_digest": series_digest_a,
            "env_summary": {},
        }
        test_a = {
            "receipt_kind": "ut_verification",
            "mode": "unit_test",
            "verification_kind": "project_ut_command_executed",
            "command": "ctest",
            "exit_code": 0,
            "base_commit": self.sha,
            "target_tree": tree_a,
            "patch_digest": patch_digest_a,
            "series_digest": series_digest_a,
            "project_ut_executed": True,
            "env_summary": {
                "cwd": ".",
                "tree_verified": True,
                "discovered_test_files": ["test_driver.py"],
                "collected_test_count": 1,
                "total_tests_run": 1,
                "non_skipped_tests_run": 1,
                "effective_passed_tests_run": 1,
                "deselected_tests": 0,
                "partial_coverage_detected": False,
                "planned_test_ids": ["test_driver.py::test_compat"],
                "executed_test_ids": ["test_driver.py::test_compat"],
            },
        }
        compile_b = {
            "receipt_kind": "compile_verification",
            "command": "make",
            "exit_code": 0,
            "base_commit": self.sha,
            "target_tree": tree_b,
            "patch_digest": patch_digest_b,
            "series_digest": series_digest_b,
            "env_summary": {},
        }
        test_b = {
            "receipt_kind": "ut_verification",
            "mode": "unit_test",
            "verification_kind": "project_ut_command_executed",
            "command": "ctest",
            "exit_code": 0,
            "base_commit": self.sha,
            "target_tree": tree_b,
            "patch_digest": patch_digest_b,
            "series_digest": series_digest_b,
            "project_ut_executed": True,
            "env_summary": {
                "cwd": ".",
                "tree_verified": True,
                "discovered_test_files": ["test_driver.py"],
                "collected_test_count": 1,
                "total_tests_run": 1,
                "non_skipped_tests_run": 1,
                "effective_passed_tests_run": 1,
                "deselected_tests": 0,
                "partial_coverage_detected": False,
                "planned_test_ids": ["test_driver.py::test_compat"],
                "executed_test_ids": ["test_driver.py::test_compat"],
            },
        }

        rep_ok = review_change(
            change_id="w01-with-receipts",
            source_commit=self.sha,
            patch_text=compatible,
            invoked_by="W01",
            test_receipts={"compile": compile_a, "test": test_a},
        )
        self.assertEqual(rep_ok["status"], "passed")

        # Bare, cross_tree, mixed, swapped, and duplicate_compile receipts MUST all be blocked
        bad_cases = {
            "bare": {
                "compile": {"command": "make", "exit_code": 0, "env_summary": {}},
                "test": {"command": "ctest", "exit_code": 0, "env_summary": {}},
            },
            "cross_tree": {"compile": compile_b, "test": test_b},
            "mixed": {"compile": compile_a, "test": test_b},
            "swapped": {"compile": test_a, "test": compile_a},
            "duplicate_compile": {"compile": compile_a, "test": compile_a},
        }
        for label, receipts in bad_cases.items():
            rep_bad = review_change(
                change_id=f"w01-bad-{label}",
                source_commit=self.sha,
                patch_text=compatible,
                invoked_by="W01",
                test_receipts=receipts,
            )
            self.assertEqual(rep_bad["status"], "blocked", f"{label} unexpectedly got {rep_bad['status']}")

    def test_missing_w03_recheck_component_does_not_block_w02_initial_review(self) -> None:
        breaking = (self.fixture_dir / "breaking.patch").read_text(encoding="utf-8")
        rep = review_change(
            change_id="u19-no-w03",
            source_commit=self.sha,
            patch_text=breaking,
            requirements={"preserve_fields": ["duration_ms"]},
            recheck_requested=True,
            recheck_runner=None,
        )
        self.assertEqual(rep["status"], "passed")
        self.assertTrue(len(rep["findings"]) >= 1)
        self.assertTrue(any(s["name"] == "code_review:on_demand_recheck" and s["status"] == "not_run" for s in rep["steps"]))


if __name__ == "__main__":
    unittest.main()
