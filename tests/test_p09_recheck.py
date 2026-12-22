# SPDX-License-Identifier: MulanPSL-2.0
"""Tests for P09 / U17 / W03 On-Demand Independent Recheck Component."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

UBBOT_ROOT = Path(__file__).resolve().parents[1]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.code_review import review_change
from engines.recheck_component import compute_patch_digest, run_isolated_recheck_process, run_recheck


class TestP09OnDemandRecheck(unittest.TestCase):
    def setUp(self) -> None:
        self.fix = UBBOT_ROOT / "evals" / "fixtures" / "w02_cli_column_rename"
        self.breaking = (self.fix / "breaking.patch").read_text(encoding="utf-8")
        self.compatible = (self.fix / "compatible.patch").read_text(encoding="utf-8")
        self.sha1 = "a" * 40
        self.sha2 = "b" * 40

    def _make_receipt(self, *, change_id: str, commit: str, patch: str, reviewer: str, rechecker: str) -> dict:
        digest = compute_patch_digest(patch)
        return {
            "recheck_session_id": rechecker,
            "bound_change_id": change_id,
            "excluded_reviewer_session_id": reviewer,
            "source_commit": commit,
            "patch_sha256": digest,
            "read_materials_sha256": {"candidate.patch": digest},
        }

    def test_w02_invokes_w03_on_demand_with_three_verdicts_and_independent_session(self) -> None:
        findings = [
            {"id": "F-SUP", "file": "cli_tool.py", "line": 4, "category": "public_interface_compatibility", "evidence": "removed duration_ms"},
            {"id": "F-REJ", "file": "nonexistent.py", "line": 1, "category": "bug", "evidence": "fabricated"},
            {"id": "F-INS", "file": "cli_tool.py", "line": 3, "category": "perf", "evidence": "needs trace"},
        ]
        rep = review_change(
            change_id="p09-recheck-01",
            source_commit=self.sha1,
            patch_text=self.breaking,
            recheck_requested=True,
            recheck_runner=run_isolated_recheck_process,
            existing_findings=findings,
            reviewer_session_id="sess-reviewer-A",
            recheck_session_id="sess-rechecker-B",
        )
        rc = rep["metadata"]["recheck_result"]
        self.assertIsNotNone(rc)
        self.assertTrue(rc["independent_session"])
        self.assertTrue(rc["session_receipt_verified"])
        self.assertEqual(rc["execution_mode"], "independent_recheck")
        self.assertFalse(rc["standalone_entrypoint"])
        self.assertNotEqual(rc["session_receipt"]["worker_pid"], os.getpid())

        vmap = {v["finding_id"]: v for v in rc["verdicts"]}
        self.assertEqual(vmap["F-SUP"]["verdict"], "support")
        self.assertEqual(vmap["F-REJ"]["verdict"], "reject")
        self.assertEqual(vmap["F-INS"]["verdict"], "insufficient")
        self.assertTrue(all(v["evidence_complete"] for v in rc["verdicts"]))

    def test_missing_receipt_or_invalid_session_downgrades_to_self_check(self) -> None:
        findings = [{"id": "F-1", "file": "cli_tool.py", "line": 4, "category": "public_interface_compatibility", "evidence": "removed duration_ms"}]
        rc_same = run_recheck(
            change_id="p09-same",
            source_commit=self.sha1,
            patch_text=self.breaking,
            findings=findings,
            reviewer_session_id="sess-A",
            recheck_session_id="sess-A",
        )
        self.assertFalse(rc_same["independent_session"])
        self.assertEqual(rc_same["execution_mode"], "self_check")

        rc_none = run_recheck(
            change_id="p09-none",
            source_commit=self.sha1,
            patch_text=self.breaking,
            findings=findings,
            reviewer_session_id="sess-A",
            recheck_session_id=None,
        )
        self.assertEqual(rc_none["execution_mode"], "self_check")

        # Empty reviewer_session_id must downgrade
        rc_empty_rev = run_recheck(
            change_id="p09-empty-rev",
            source_commit=self.sha1,
            patch_text=self.breaking,
            findings=findings,
            reviewer_session_id="",
            recheck_session_id="sess-B",
            session_receipt=self._make_receipt(
                change_id="p09-empty-rev", commit=self.sha1, patch=self.breaking, reviewer="", rechecker="sess-B"
            ),
        )
        self.assertFalse(rc_empty_rev["independent_session"])
        self.assertFalse(rc_empty_rev["session_receipt_verified"])
        self.assertEqual(rc_empty_rev["execution_mode"], "self_check")

        # Missing session_receipt must downgrade
        rc_no_rcpt = run_recheck(
            change_id="p09-no-rcpt",
            source_commit=self.sha1,
            patch_text=self.breaking,
            findings=findings,
            reviewer_session_id="sess-A",
            recheck_session_id="sess-B",
        )
        self.assertFalse(rc_no_rcpt["independent_session"])
        self.assertFalse(rc_no_rcpt["session_receipt_verified"])
        self.assertEqual(rc_no_rcpt["execution_mode"], "self_check")

        # Receipt missing current patch SHA in read_materials_sha256 must fail
        bad_rcpt = self._make_receipt(
            change_id="p09-missing-patch-mat", commit=self.sha1, patch=self.breaking, reviewer="sess-A", rechecker="sess-B"
        )
        bad_rcpt["read_materials_sha256"] = {"unrelated.txt": "0" * 64}
        rc_bad_mat = run_recheck(
            change_id="p09-missing-patch-mat",
            source_commit=self.sha1,
            patch_text=self.breaking,
            findings=findings,
            reviewer_session_id="sess-A",
            recheck_session_id="sess-B",
            session_receipt=bad_rcpt,
        )
        self.assertFalse(rc_bad_mat["session_receipt_verified"])
        self.assertEqual(rc_bad_mat["execution_mode"], "self_check")

    def test_p1_04_adjudication_counterexamples(self) -> None:
        # 1. Unrelated breaking change ('task' removed, 'duration_ms' preserved) must REJECT claim about 'duration_ms'
        unrelated_patch = (
            "diff --git a/cli_tool.py b/cli_tool.py\n"
            "--- a/cli_tool.py\n"
            "+++ b/cli_tool.py\n"
            "@@ -3,2 +3,2 @@\n"
            " def format_csv_row(name: str, duration_ms: int) -> dict:\n"
            '-    return {"task": name, "duration_ms": duration_ms}\n'
            '+    return {"duration_ms": duration_ms}\n'
        )
        finding_dur = [{"id": "F-DUR", "file": "cli_tool.py", "line": 4, "category": "public_interface_compatibility", "evidence": "removed duration_ms"}]
        rc_unrel = run_recheck(
            change_id="p09-unrel", source_commit=self.sha1, patch_text=unrelated_patch,
            findings=finding_dur, reviewer_session_id="sess-A", recheck_session_id="sess-B",
            session_receipt=self._make_receipt(change_id="p09-unrel", commit=self.sha1, patch=unrelated_patch, reviewer="sess-A", rechecker="sess-B"),
        )
        self.assertEqual(rc_unrel["verdicts"][0]["verdict"], "reject")

        # 2. Empty patch -> insufficient, evidence_complete=False
        rc_empty = run_recheck(
            change_id="p09-empty", source_commit=self.sha1, patch_text="",
            findings=finding_dur, reviewer_session_id="sess-A", recheck_session_id="sess-B",
            session_receipt=self._make_receipt(change_id="p09-empty", commit=self.sha1, patch="", reviewer="sess-A", rechecker="sess-B"),
        )
        self.assertEqual(rc_empty["verdicts"][0]["verdict"], "insufficient")
        self.assertFalse(rc_empty["verdicts"][0]["evidence_complete"])

        # 3. Truncated patch -> insufficient, evidence_complete=False
        truncated = "\n".join(self.breaking.splitlines()[:-1]) + "\n"
        rc_trunc = run_recheck(
            change_id="p09-trunc", source_commit=self.sha1, patch_text=truncated,
            findings=finding_dur, reviewer_session_id="sess-A", recheck_session_id="sess-B",
            session_receipt=self._make_receipt(change_id="p09-trunc", commit=self.sha1, patch=truncated, reviewer="sess-A", rechecker="sess-B"),
        )
        self.assertEqual(rc_trunc["verdicts"][0]["verdict"], "insufficient")
        self.assertFalse(rc_trunc["verdicts"][0]["evidence_complete"])

        # 4. Contradictory material (missing_materials + decisive support) -> insufficient, evidence_complete=False
        rc_contra = run_recheck(
            change_id="p09-contra", source_commit=self.sha1, patch_text=self.breaking,
            findings=finding_dur, reviewer_session_id="sess-A", recheck_session_id="sess-B",
            evidence_materials={"F-DUR": {"decisive_verdict": "support", "rationale": "claimed ok", "missing_materials": ["caller_trace"]}},
            session_receipt=self._make_receipt(change_id="p09-contra", commit=self.sha1, patch=self.breaking, reviewer="sess-A", rechecker="sess-B"),
        )
        self.assertEqual(rc_contra["verdicts"][0]["verdict"], "insufficient")
        self.assertFalse(rc_contra["verdicts"][0]["evidence_complete"])

        # 5. Multi-file standard unified diff without `diff --git` headers
        multi_no_git = (
            "--- a/first.py\n"
            "+++ b/first.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def helper():\n"
            "-    return 1\n"
            "+    return 2\n"
            "--- a/cli_tool.py\n"
            "+++ b/cli_tool.py\n"
            "@@ -3,2 +3,2 @@\n"
            " def format_csv_row(name: str, duration_ms: int) -> dict:\n"
            '-    return {"task": name, "duration_ms": duration_ms}\n'
            '+    return {"task": name, "duration": duration_ms}\n'
        )
        rc_multi = run_recheck(
            change_id="p09-multi", source_commit=self.sha1, patch_text=multi_no_git,
            findings=finding_dur, reviewer_session_id="sess-A", recheck_session_id="sess-B",
            session_receipt=self._make_receipt(change_id="p09-multi", commit=self.sha1, patch=multi_no_git, reviewer="sess-A", rechecker="sess-B"),
        )
        self.assertEqual(rc_multi["verdicts"][0]["verdict"], "support")
        self.assertTrue(rc_multi["verdicts"][0]["evidence_complete"])

    def test_stale_verdict_detected_when_patch_or_commit_changes(self) -> None:
        findings = [{"id": "F-1", "file": "cli_tool.py", "line": 4, "category": "public_interface_compatibility", "evidence": "removed duration_ms"}]
        rc1 = run_recheck(
            change_id="p09-stale",
            source_commit=self.sha1,
            patch_text=self.breaking,
            findings=findings,
            reviewer_session_id="sess-A",
            recheck_session_id="sess-B",
            session_receipt=self._make_receipt(change_id="p09-stale", commit=self.sha1, patch=self.breaking, reviewer="sess-A", rechecker="sess-B"),
        )
        self.assertFalse(rc1["prior_conclusions_invalidated"])
        self.assertEqual(rc1["verdicts"][0]["verdict"], "support")

        rc2 = run_recheck(
            change_id="p09-stale",
            source_commit=self.sha2,
            patch_text=self.compatible,
            findings=findings,
            reviewer_session_id="sess-A",
            recheck_session_id="sess-C",
            prior_recheck=rc1,
            session_receipt=self._make_receipt(change_id="p09-stale", commit=self.sha2, patch=self.compatible, reviewer="sess-A", rechecker="sess-C"),
        )
        self.assertTrue(rc2["prior_conclusions_invalidated"])
        self.assertEqual(rc2["stale_prior_verdicts"], ["F-1"])
        self.assertEqual(rc2["verdicts"][0]["verdict"], "reject")

    def test_p1_01_round4_isolated_subprocess_counterexamples(self) -> None:
        finding_dur = [
            {
                "id": "F-DUR",
                "file": "cli_tool.py",
                "line": 4,
                "category": "public_interface_compatibility",
                "evidence": "removed duration_ms",
            }
        ]
        support_mat = {
            "F-DUR": {
                "decisive_verdict": "support",
                "rationale": "claimed breaking removal of duration_ms",
            }
        }

        # 1. Empty patch + supporting material -> patch_valid=False, insufficient, evidence_complete=False
        rc_empty = run_isolated_recheck_process(
            change_id="r4-empty-mat",
            source_commit=self.sha1,
            patch_text="",
            findings=finding_dur,
            reviewer_session_id="sess-A",
            recheck_session_id="sess-B",
            evidence_materials=support_mat,
        )
        self.assertFalse(rc_empty["patch_valid"])
        self.assertEqual(rc_empty["verdicts"][0]["verdict"], "insufficient")
        self.assertFalse(rc_empty["verdicts"][0]["evidence_complete"])

        # 2. Truncated patch + supporting material -> patch_valid=False, insufficient, evidence_complete=False
        truncated = "\n".join(self.breaking.splitlines()[:-1]) + "\n"
        rc_trunc = run_isolated_recheck_process(
            change_id="r4-trunc-mat",
            source_commit=self.sha1,
            patch_text=truncated,
            findings=finding_dur,
            reviewer_session_id="sess-A",
            recheck_session_id="sess-B",
            evidence_materials=support_mat,
        )
        self.assertFalse(rc_trunc["patch_valid"])
        self.assertEqual(rc_trunc["verdicts"][0]["verdict"], "insufficient")
        self.assertFalse(rc_trunc["verdicts"][0]["evidence_complete"])

        # 3. Compatible patch preserving field + material claiming support -> conflict => insufficient
        rc_conflict = run_isolated_recheck_process(
            change_id="r4-conflict-mat",
            source_commit=self.sha1,
            patch_text=self.compatible,
            findings=finding_dur,
            reviewer_session_id="sess-A",
            recheck_session_id="sess-B",
            evidence_materials=support_mat,
        )
        self.assertTrue(rc_conflict["patch_valid"])
        self.assertEqual(rc_conflict["verdicts"][0]["verdict"], "insufficient")
        self.assertFalse(rc_conflict["verdicts"][0]["evidence_complete"])
        self.assertIn("reconciled_patch_and_material_conflict", rc_conflict["verdicts"][0]["missing_materials"])

        # 4. Explicit target_symbol='duration_ms', patch only deletes 'task', summary mentions 'task' -> reject
        unrelated_patch = (
            "diff --git a/cli_tool.py b/cli_tool.py\n"
            "--- a/cli_tool.py\n"
            "+++ b/cli_tool.py\n"
            "@@ -3,2 +3,2 @@\n"
            " def format_csv_row(name: str, duration_ms: int) -> dict:\n"
            '-    return {"task": name, "duration_ms": duration_ms}\n'
            '+    return {"duration_ms": duration_ms}\n'
        )
        finding_explicit = [
            {
                "id": "F-TARGET",
                "file": "cli_tool.py",
                "line": 4,
                "category": "public_interface_compatibility",
                "target_symbol": "duration_ms",
                "summary": "Check duration_ms output column next to task field",
                "evidence": "duration_ms column check",
            }
        ]
        rc_target = run_isolated_recheck_process(
            change_id="r4-explicit-target",
            source_commit=self.sha1,
            patch_text=unrelated_patch,
            findings=finding_explicit,
            reviewer_session_id="sess-A",
            recheck_session_id="sess-B",
        )
        self.assertEqual(rc_target["verdicts"][0]["verdict"], "reject")
        self.assertTrue(rc_target["verdicts"][0]["evidence_complete"])

        # 5. Python optional param changed to required param -> support, evidence_complete=True
        py_opt_to_req = (
            "diff --git a/api.py b/api.py\n"
            "--- a/api.py\n"
            "+++ b/api.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def fetch_data(url: str, timeout: int = 30) -> bytes:\n"
            "+def fetch_data(url: str, timeout: int) -> bytes:\n"
            "     return b''\n"
        )
        finding_py = [
            {
                "id": "F-PY-OPT",
                "file": "api.py",
                "line": 1,
                "category": "public_interface_compatibility",
                "target_symbol": "timeout",
                "evidence": "timeout parameter changed from optional default to required",
            }
        ]
        rc_py = run_isolated_recheck_process(
            change_id="r4-py-opt-req",
            source_commit=self.sha1,
            patch_text=py_opt_to_req,
            findings=finding_py,
            reviewer_session_id="sess-A",
            recheck_session_id="sess-B",
        )
        self.assertEqual(rc_py["verdicts"][0]["verdict"], "support")
        self.assertTrue(rc_py["verdicts"][0]["evidence_complete"])

    def test_p1_03_round5_isolated_subprocess_counterexamples(self) -> None:
        def _run_iso(change_id: str, patch_text: str, findings: list[dict]) -> dict:
            rep = run_isolated_recheck_process(
                change_id=change_id,
                source_commit=self.sha1,
                patch_text=patch_text,
                findings=findings,
                reviewer_session_id="sess-reviewer-r5",
            )
            self.assertEqual(rep["execution_mode"], "independent_recheck", msg=change_id)
            self.assertTrue(rep["independent_session"], msg=change_id)
            self.assertTrue(rep["session_receipt_verified"], msg=change_id)
            self.assertNotEqual(rep["session_receipt"]["worker_pid"], os.getpid(), msg=change_id)
            return rep

        # 1a. Pure local variable rename while public output fields (task, duration_ms) stay unchanged -> reject
        local_rename_patch = (
            "diff --git a/cli_tool.py b/cli_tool.py\n"
            "--- a/cli_tool.py\n"
            "+++ b/cli_tool.py\n"
            "@@ -3,3 +3,3 @@\n"
            " def format_csv_row(name: str, duration_ms: int) -> dict:\n"
            "-    raw_duration = int(duration_ms)\n"
            '-    return {"task": name, "duration_ms": raw_duration}\n'
            "+    elapsed_ms = int(duration_ms)\n"
            '+    return {"task": name, "duration_ms": elapsed_ms}\n'
        )
        rc_local = _run_iso(
            "r5-local-rename",
            local_rename_patch,
            [
                {
                    "id": "F-R5-LOCAL-OUT",
                    "file": "cli_tool.py",
                    "line": 5,
                    "category": "public_interface_compatibility",
                    "target_symbol": "duration_ms",
                    "evidence": "removed duration_ms output field",
                },
                {
                    "id": "F-R5-LOCAL-VAR",
                    "file": "cli_tool.py",
                    "line": 4,
                    "category": "public_interface_compatibility",
                    "target_symbol": "raw_duration",
                    "evidence": "renamed local variable raw_duration to elapsed_ms",
                },
            ],
        )
        vmap_local = {v["finding_id"]: v for v in rc_local["verdicts"]}
        for fid in ("F-R5-LOCAL-OUT", "F-R5-LOCAL-VAR"):
            self.assertEqual(vmap_local[fid]["verdict"], "reject", msg=vmap_local[fid])
            self.assertTrue(vmap_local[fid]["evidence_complete"], msg=vmap_local[fid])

        # 1b. Negative probe: inline value expression change (duration_ms // 1000) -> insufficient
        inline_val_change_patch = (
            "diff --git a/cli_tool.py b/cli_tool.py\n"
            "--- a/cli_tool.py\n"
            "+++ b/cli_tool.py\n"
            "@@ -3,2 +3,2 @@\n"
            " def format_csv_row(name: str, duration_ms: int) -> dict:\n"
            '-    return {"task": name, "duration_ms": duration_ms}\n'
            '+    return {"task": name, "duration_ms": duration_ms // 1000}\n'
        )
        rc_val = _run_iso(
            "r5-inline-val-change",
            inline_val_change_patch,
            [
                {
                    "id": "F-R5-VAL-DUR",
                    "file": "cli_tool.py",
                    "line": 4,
                    "category": "public_interface_compatibility",
                    "target_symbol": "duration_ms",
                    "evidence": "changed duration_ms to duration_ms // 1000",
                }
            ],
        )
        self.assertEqual(rc_val["verdicts"][0]["verdict"], "insufficient", msg=rc_val["verdicts"][0])
        self.assertTrue(rc_val["verdicts"][0]["evidence_complete"], msg=rc_val["verdicts"][0])

        # 2a. Output field construction moved to helper in another hunk of same file called by entry -> reject
        same_file_helper_patch = (
            "diff --git a/cli_tool.py b/cli_tool.py\n"
            "--- a/cli_tool.py\n"
            "+++ b/cli_tool.py\n"
            "@@ -3,2 +3,2 @@\n"
            " def format_csv_row(name: str, duration_ms: int) -> dict:\n"
            '-    return {"task": name, "duration_ms": duration_ms}\n'
            "+    return _build_row(name, duration_ms)\n"
            "@@ -40,0 +40,2 @@\n"
            "+def _build_row(name: str, duration_ms: int) -> dict:\n"
            '+    return {"task": name, "duration_ms": duration_ms}\n'
        )
        rc_helper = _run_iso(
            "r5-same-file-helper",
            same_file_helper_patch,
            [
                {
                    "id": "F-R5-HELPER",
                    "file": "cli_tool.py",
                    "line": 4,
                    "category": "public_interface_compatibility",
                    "target_symbol": "duration_ms",
                    "evidence": "removed duration_ms from format_csv_row",
                }
            ],
        )
        self.assertEqual(rc_helper["verdicts"][0]["verdict"], "reject", msg=rc_helper["verdicts"][0])
        self.assertTrue(rc_helper["verdicts"][0]["evidence_complete"], msg=rc_helper["verdicts"][0])

        # 2b. Unlinked cross-hunk move without call -> insufficient
        unlinked_move_patch = (
            "diff --git a/cli_tool.py b/cli_tool.py\n"
            "--- a/cli_tool.py\n"
            "+++ b/cli_tool.py\n"
            "@@ -3,2 +3,2 @@\n"
            " def format_csv_row(name: str, duration_ms: int) -> dict:\n"
            '-    return {"task": name, "duration_ms": duration_ms}\n'
            '+    return {"task": name}\n'
            "@@ -40,0 +40,2 @@\n"
            "+def format_extra_metrics(duration_ms: int) -> dict:\n"
            '+    return {"duration_ms": duration_ms}\n'
        )
        rc_unlinked = _run_iso(
            "r5-unlinked-move",
            unlinked_move_patch,
            [
                {
                    "id": "F-R5-UNLINKED",
                    "file": "cli_tool.py",
                    "line": 4,
                    "category": "public_interface_compatibility",
                    "target_symbol": "duration_ms",
                    "evidence": "removed duration_ms from format_csv_row",
                }
            ],
        )
        self.assertEqual(rc_unlinked["verdicts"][0]["verdict"], "insufficient", msg=rc_unlinked["verdicts"][0])
        self.assertTrue(rc_unlinked["verdicts"][0]["evidence_complete"], msg=rc_unlinked["verdicts"][0])

        # 3. Python positional-only (/) parameter renamed (payload -> data) -> reject
        posonly_rename_patch = (
            "diff --git a/compute_api.py b/compute_api.py\n"
            "--- a/compute_api.py\n"
            "+++ b/compute_api.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def compute(payload: bytes, /) -> int:\n"
            "-    return len(payload)\n"
            "+def compute(data: bytes, /) -> int:\n"
            "+    return len(data)\n"
        )
        rc_posonly = _run_iso(
            "r5-posonly-rename",
            posonly_rename_patch,
            [
                {
                    "id": "F-R5-POSONLY-PARAM",
                    "file": "compute_api.py",
                    "line": 1,
                    "category": "public_interface_compatibility",
                    "target_symbol": "payload",
                    "evidence": "renamed positional-only param payload to data",
                },
                {
                    "id": "F-R5-POSONLY-FN",
                    "file": "compute_api.py",
                    "line": 1,
                    "category": "public_interface_compatibility",
                    "target_symbol": "compute",
                    "evidence": "changed compute signature",
                },
            ],
        )
        vmap_po = {v["finding_id"]: v for v in rc_posonly["verdicts"]}
        for fid in ("F-R5-POSONLY-PARAM", "F-R5-POSONLY-FN"):
            self.assertEqual(vmap_po[fid]["verdict"], "reject", msg=vmap_po[fid])
            self.assertTrue(vmap_po[fid]["evidence_complete"], msg=vmap_po[fid])

        # 4a. Python optional parameter added BEFORE *args (timeout: int = 5 before *args) -> support
        before_varpos_patch = (
            "diff --git a/sender.py b/sender.py\n"
            "--- a/sender.py\n"
            "+++ b/sender.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def send(target: str, *args) -> tuple:\n"
            "-    return (target, args)\n"
            "+def send(target: str, timeout: int = 5, *args) -> tuple:\n"
            "+    return (target, timeout, args)\n"
        )
        rc_before = _run_iso(
            "r5-opt-before-varpos",
            before_varpos_patch,
            [
                {
                    "id": "F-R5-BEFORE-VARPOS-PARAM",
                    "file": "sender.py",
                    "line": 1,
                    "category": "public_interface_compatibility",
                    "target_symbol": "timeout",
                    "evidence": "inserted optional param timeout before *args",
                },
                {
                    "id": "F-R5-BEFORE-VARPOS-FN",
                    "file": "sender.py",
                    "line": 1,
                    "category": "public_interface_compatibility",
                    "target_symbol": "send",
                    "evidence": "changed send positional binding",
                },
            ],
        )
        vmap_bv = {v["finding_id"]: v for v in rc_before["verdicts"]}
        for fid in ("F-R5-BEFORE-VARPOS-PARAM", "F-R5-BEFORE-VARPOS-FN"):
            self.assertEqual(vmap_bv[fid]["verdict"], "support", msg=vmap_bv[fid])
            self.assertTrue(vmap_bv[fid]["evidence_complete"], msg=vmap_bv[fid])

        # 4b. Optional kwonly parameter added AFTER *args -> reject
        after_varpos_patch = (
            "diff --git a/sender.py b/sender.py\n"
            "--- a/sender.py\n"
            "+++ b/sender.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def send(target: str, *args) -> tuple:\n"
            "-    return (target, args)\n"
            "+def send(target: str, *args, timeout: int = 5) -> tuple:\n"
            "+    return (target, timeout, args)\n"
        )
        rc_after = _run_iso(
            "r5-kwonly-after-varpos",
            after_varpos_patch,
            [
                {
                    "id": "F-R5-AFTER-VARPOS-PARAM",
                    "file": "sender.py",
                    "line": 1,
                    "category": "public_interface_compatibility",
                    "target_symbol": "timeout",
                    "evidence": "added optional kwonly timeout after *args",
                },
                {
                    "id": "F-R5-AFTER-VARPOS-FN",
                    "file": "sender.py",
                    "line": 1,
                    "category": "public_interface_compatibility",
                    "target_symbol": "send",
                    "evidence": "added optional kwonly timeout after *args",
                },
            ],
        )
        vmap_av = {v["finding_id"]: v for v in rc_after["verdicts"]}
        for fid in ("F-R5-AFTER-VARPOS-PARAM", "F-R5-AFTER-VARPOS-FN"):
            self.assertEqual(vmap_av[fid]["verdict"], "reject", msg=vmap_av[fid])
            self.assertTrue(vmap_av[fid]["evidence_complete"], msg=vmap_av[fid])

    def test_p1_03_round6_helper_value_and_return_ownership_counterexamples(self) -> None:
        def _run_iso(change_id: str, patch_text: str, findings: list[dict]) -> dict:
            rep = run_isolated_recheck_process(
                change_id=change_id,
                source_commit=self.sha1,
                patch_text=patch_text,
                findings=findings,
                reviewer_session_id="sess-reviewer-r6",
            )
            self.assertEqual(rep["execution_mode"], "independent_recheck", msg=change_id)
            self.assertTrue(rep["independent_session"], msg=change_id)
            self.assertTrue(rep["session_receipt_verified"], msg=change_id)
            self.assertNotEqual(rep["session_receipt"]["worker_pid"], os.getpid(), msg=change_id)
            return rep

        def _dur_finding(fid: str) -> list[dict]:
            return [
                {
                    "id": fid,
                    "file": "metrics.py",
                    "line": 2,
                    "category": "public_interface_compatibility",
                    "target_symbol": "duration_ms",
                    "evidence": "removed or altered duration_ms output field",
                }
            ]

        # 0. Control: pure direct delegation to helper preserving exact value -> reject
        direct_delegation_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    return emit(value)\n"
            "@@ -20,0 +20,2 @@\n"
            "+def emit(value: int) -> dict:\n"
            '+    return {"duration_ms": value}\n'
        )
        # 1 (CE1). Helper transforms value (`value // 1000`) -> insufficient
        ce1_helper_div1000_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    return emit(value)\n"
            "@@ -20,0 +20,2 @@\n"
            "+def emit(value: int) -> dict:\n"
            '+    return {"duration_ms": value // 1000}\n'
        )
        # 2 (CE2). Caller transforms argument (`emit(value // 1000)`) -> insufficient
        ce2_caller_div1000_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    return emit(value // 1000)\n"
            "@@ -20,0 +20,2 @@\n"
            "+def emit(value: int) -> dict:\n"
            '+    return {"duration_ms": value}\n'
        )
        # 3 (CE3). Caller discards `emit(value)` return value -> insufficient
        ce3_discarded_return_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,3 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    emit(value)\n"
            '+    return {"seconds": value // 1000}\n'
            "@@ -20,0 +21,2 @@\n"
            "+def emit(value: int) -> dict:\n"
            '+    return {"duration_ms": value}\n'
        )
        # 4 (CE4). Helper stores field only in non-returned temp dict -> insufficient
        ce4_temp_dict_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    return emit(value)\n"
            "@@ -20,0 +20,3 @@\n"
            "+def emit(value: int) -> dict:\n"
            '+    tmp = {"duration_ms": value}\n'
            '+    return {"seconds": value}\n'
        )
        # 5 (V1). Helper mutates/reassigns parameter (`value = value // 1000`) -> insufficient
        v1_param_mutation_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    return emit(value)\n"
            "@@ -20,0 +20,3 @@\n"
            "+def emit(value: int) -> dict:\n"
            "+    value = value // 1000\n"
            '+    return {"duration_ms": value}\n'
        )
        # 6 (V2). Helper has conditional missing-key return branch -> insufficient
        v2_cond_missing_key_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    return emit(value)\n"
            "@@ -20,0 +20,5 @@\n"
            "+def emit(value: int) -> dict:\n"
            "+    if value > 0:\n"
            '+        return {"duration_ms": value}\n'
            "+    else:\n"
            '+        return {"seconds": value}\n'
        )
        # 7 (V3). Caller overwrites returned dict key via unpack `{**emit(v), "duration_ms": v // 1000}` -> insufficient
        v3_caller_overwrite_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def row(v: int) -> dict:\n"
            '-    return {"duration_ms": v}\n'
            '+    return {**emit(v), "duration_ms": v // 1000}\n'
            "@@ -20,0 +20,2 @@\n"
            "+def emit(v: int) -> dict:\n"
            '+    return {"duration_ms": v}\n'
        )
        # 8 (V4). Caller mutates alias `d = emit(v); d["duration_ms"] = 0; return d` -> insufficient
        v4_caller_mutate_alias_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,4 @@\n"
            " def row(v: int) -> dict:\n"
            '-    return {"duration_ms": v}\n'
            "+    d = emit(v)\n"
            '+    d["duration_ms"] = 0\n'
            "+    return d\n"
            "@@ -20,0 +22,2 @@\n"
            "+def emit(v: int) -> dict:\n"
            '+    return {"duration_ms": v}\n'
        )

        cases = [
            ("r6-direct-delegation", direct_delegation_patch, "F-R6-DIRECT", "reject"),
            ("r6-ce1-helper-div1000", ce1_helper_div1000_patch, "F-R6-CE1", "insufficient"),
            ("r6-ce2-caller-div1000", ce2_caller_div1000_patch, "F-R6-CE2", "insufficient"),
            ("r6-ce3-discarded-return", ce3_discarded_return_patch, "F-R6-CE3", "insufficient"),
            ("r6-ce4-temp-dict", ce4_temp_dict_patch, "F-R6-CE4", "insufficient"),
            ("r6-v1-param-mutation", v1_param_mutation_patch, "F-R6-V1", "insufficient"),
            ("r6-v2-cond-missing-key", v2_cond_missing_key_patch, "F-R6-V2", "insufficient"),
            ("r6-v3-caller-overwrite", v3_caller_overwrite_patch, "F-R6-V3", "insufficient"),
            ("r6-v4-caller-mutate-alias", v4_caller_mutate_alias_patch, "F-R6-V4", "insufficient"),
        ]
        for change_id, patch_text, fid, expected_verdict in cases:
            rep = _run_iso(change_id, patch_text, _dur_finding(fid))
            verdict = rep["verdicts"][0]
            self.assertEqual(verdict["verdict"], expected_verdict, msg=f"{change_id}: {verdict}")
            self.assertTrue(verdict["evidence_complete"], msg=f"{change_id}: {verdict}")

    def test_p1_04_round7_and_round8_conservative_adjudication_counterexamples(self) -> None:
        """Verify Round-7 & Round-8 P1-04 counterexamples + self-audit checks at live Python runtime and in isolated subprocesses."""

        def _run_iso(change_id: str, patch_text: str, findings: list[dict]) -> dict:
            rep = run_isolated_recheck_process(
                change_id=change_id,
                source_commit=self.sha1,
                patch_text=patch_text,
                findings=findings,
                reviewer_session_id="sess-reviewer-r8",
            )
            self.assertEqual(rep["execution_mode"], "independent_recheck", msg=change_id)
            self.assertTrue(rep["independent_session"], msg=change_id)
            self.assertTrue(rep["session_receipt_verified"], msg=change_id)
            self.assertNotEqual(rep["session_receipt"]["worker_pid"], os.getpid(), msg=change_id)
            self.assertTrue(rep["patch_valid"], msg=f"{change_id}: {rep['patch_errors']}")
            return rep

        def _exec_runtime(
            files: dict[str, str],
            import_name: str,
            call_expr: str = "mod.row(2500)",
        ) -> dict:
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as rtd:
                root = Path(rtd)
                for rel_path, content in files.items():
                    fp = root / rel_path
                    fp.parent.mkdir(parents=True, exist_ok=True)
                    fp.write_text(content, encoding="utf-8", newline="\n")
                code = (
                    "import asyncio, importlib, inspect, json; "
                    f"mod = importlib.import_module({import_name!r}); "
                    f"res = {call_expr}; "
                    "is_coro = inspect.iscoroutine(res); "
                    "val = asyncio.run(res) if is_coro else res; "
                    'print(json.dumps({"is_coro": is_coro, "value": val}))'
                )
                proc = subprocess.run(
                    [sys.executable, "-B", "-c", code],
                    cwd=str(root),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, msg=f"{import_name}: {proc.stderr}")
                return json.loads(proc.stdout.strip())

        def _finding(
            fid: str,
            target_symbol: str = "duration_ms",
            file_path: str = "metrics.py",
            line: int = 2,
            evidence: str = "duration_ms output contract changed or removed",
        ) -> dict:
            return {
                "id": fid,
                "file": file_path,
                "line": line,
                "category": "public_interface_compatibility",
                "target_symbol": target_symbol,
                "evidence": evidence,
            }

        # ------------------------------------------------------------------
        # Round-7: wrong-module import (CE1), local/nested/lambda/param shadow
        # (CE2), try/return/finally pop (CE3), and positive controls
        # ------------------------------------------------------------------
        base_sync = {"metrics.py": 'def row(value: int) -> dict:\n    return {"duration_ms": value}\n'}
        self.assertEqual(
            _exec_runtime(base_sync, "metrics"),
            {"is_coro": False, "value": {"duration_ms": 2500}},
        )

        # R7 CE1: wrong-module import (`other_mod.as_dict` vs added `b.py:as_dict`)
        r7_ce1_after = {
            "other_mod.py": 'def as_dict(value: int) -> dict:\n    return {"duration_s": value // 1000}\n',
            "b.py": 'def as_dict(value: int) -> dict:\n    return {"duration_ms": value}\n',
            "metrics.py": (
                "from other_mod import as_dict\n"
                "def row(value: int) -> dict:\n"
                "    return as_dict(value)\n"
            ),
        }
        self.assertEqual(_exec_runtime(r7_ce1_after, "metrics")["value"], {"duration_s": 2})
        r7_ce1_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,3 @@\n"
            "+from other_mod import as_dict\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    return as_dict(value)\n"
            "diff --git a/b.py b/b.py\n"
            "--- /dev/null\n"
            "+++ b/b.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+def as_dict(value: int) -> dict:\n"
            '+    return {"duration_ms": value}\n'
        )

        # R7 positive control: matching relative import (`pkg_a/cli.py` -> `pkg_a/helpers.py`)
        r7_pos_rel_after = {
            "pkg_a/__init__.py": "",
            "pkg_a/helpers.py": 'def as_dict(value: int) -> dict:\n    return {"duration_ms": value}\n',
            "pkg_a/cli.py": (
                "from .helpers import as_dict\n"
                "def row(value: int) -> dict:\n"
                "    return as_dict(value)\n"
            ),
        }
        self.assertEqual(_exec_runtime(r7_pos_rel_after, "pkg_a.cli")["value"], {"duration_ms": 2500})
        r7_pos_rel_patch = (
            "diff --git a/pkg_a/cli.py b/pkg_a/cli.py\n"
            "--- a/pkg_a/cli.py\n"
            "+++ b/pkg_a/cli.py\n"
            "@@ -1,2 +1,3 @@\n"
            "+from .helpers import as_dict\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    return as_dict(value)\n"
            "diff --git a/pkg_a/helpers.py b/pkg_a/helpers.py\n"
            "--- /dev/null\n"
            "+++ b/pkg_a/helpers.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+def as_dict(value: int) -> dict:\n"
            '+    return {"duration_ms": value}\n'
        )

        # R7 CE2: nested def, local lambda, and parameter shadow
        r7_ce2_nested_after = {
            "metrics.py": (
                "def row(value: int) -> dict:\n"
                "    def as_dict(v: int) -> dict:\n"
                '        return {"seconds": v // 1000}\n'
                "    return as_dict(value)\n"
                "def as_dict(value: int) -> dict:\n"
                '    return {"duration_ms": value}\n'
            )
        }
        self.assertEqual(_exec_runtime(r7_ce2_nested_after, "metrics")["value"], {"seconds": 2})
        r7_ce2_nested_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,4 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    def as_dict(v: int) -> dict:\n"
            '+        return {"seconds": v // 1000}\n'
            "+    return as_dict(value)\n"
            "@@ -20,0 +22,2 @@\n"
            "+def as_dict(value: int) -> dict:\n"
            '+    return {"duration_ms": value}\n'
        )

        r7_ce2_lambda_after = {
            "metrics.py": (
                "def row(value: int) -> dict:\n"
                '    as_dict = lambda v: {"seconds": v // 1000}\n'
                "    return as_dict(value)\n"
                "def as_dict(value: int) -> dict:\n"
                '    return {"duration_ms": value}\n'
            )
        }
        self.assertEqual(_exec_runtime(r7_ce2_lambda_after, "metrics")["value"], {"seconds": 2})
        r7_ce2_lambda_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,3 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            '+    as_dict = lambda v: {"seconds": v // 1000}\n'
            "+    return as_dict(value)\n"
            "@@ -20,0 +21,2 @@\n"
            "+def as_dict(value: int) -> dict:\n"
            '+    return {"duration_ms": value}\n'
        )

        r7_ce2_param_after = {
            "metrics.py": (
                "def _shadow(v: int) -> dict:\n"
                '    return {"seconds": v // 1000}\n'
                "def row(value: int, as_dict=_shadow) -> dict:\n"
                "    return as_dict(value)\n"
                "def as_dict(value: int) -> dict:\n"
                '    return {"duration_ms": value}\n'
            )
        }
        self.assertEqual(_exec_runtime(r7_ce2_param_after, "metrics")["value"], {"seconds": 2})
        r7_ce2_param_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -3,2 +3,2 @@\n"
            " def row(value: int, as_dict=_shadow) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    return as_dict(value)\n"
            "@@ -20,0 +20,2 @@\n"
            "+def as_dict(value: int) -> dict:\n"
            '+    return {"duration_ms": value}\n'
        )

        # R7 CE3: try/return/finally pop in caller, helper, and single function
        r7_ce3_caller_after = {
            "metrics.py": (
                "def row(value: int) -> dict:\n"
                "    out = as_dict(value)\n"
                "    try:\n"
                "        return out\n"
                "    finally:\n"
                '        out.pop("duration_ms")\n'
                "def as_dict(value: int) -> dict:\n"
                '    return {"duration_ms": value}\n'
            )
        }
        self.assertEqual(_exec_runtime(r7_ce3_caller_after, "metrics")["value"], {})
        r7_ce3_caller_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,6 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    out = as_dict(value)\n"
            "+    try:\n"
            "+        return out\n"
            "+    finally:\n"
            '+        out.pop("duration_ms")\n'
            "@@ -20,0 +24,2 @@\n"
            "+def as_dict(value: int) -> dict:\n"
            '+    return {"duration_ms": value}\n'
        )
        r7_ce3_helper_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    return as_dict(value)\n"
            "@@ -20,0 +20,6 @@\n"
            "+def as_dict(value: int) -> dict:\n"
            '+    out = {"duration_ms": value}\n'
            "+    try:\n"
            "+        return out\n"
            "+    finally:\n"
            '+        out.pop("duration_ms")\n'
        )
        r7_ce3_single_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,6 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            '+    out = {"duration_ms": value}\n'
            "+    try:\n"
            "+        return out\n"
            "+    finally:\n"
            '+        out.pop("duration_ms")\n'
        )

        # R7 positive control: valid same-module pure helper delegation
        r7_pos_same_mod_after = {
            "metrics.py": (
                "def row(value: int) -> dict:\n"
                "    ms = int(value)\n"
                "    return emit(ms)\n"
                "def emit(val: int) -> dict:\n"
                '    return {"duration_ms": val}\n'
            )
        }
        self.assertEqual(_exec_runtime(r7_pos_same_mod_after, "metrics")["value"], {"duration_ms": 2500})
        r7_pos_same_mod_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def row(value: int) -> dict:\n"
            "-    raw_ms = int(value)\n"
            '-    return {"duration_ms": raw_ms}\n'
            "+    ms = int(value)\n"
            "+    return emit(ms)\n"
            "@@ -20,0 +20,2 @@\n"
            "+def emit(val: int) -> dict:\n"
            '+    return {"duration_ms": val}\n'
        )

        # ------------------------------------------------------------------
        # Round-8 CE1: branch condition threshold `if value < 1000` -> `3000`
        # (touched return, untouched context return, partial hunk without def)
        # ------------------------------------------------------------------
        r8_branch_before = {
            "metrics.py": (
                "def row(value: int) -> dict:\n"
                "    if value < 1000:\n"
                '        return {"duration_ms": 0}\n'
                '    return {"duration_ms": value}\n'
            )
        }
        r8_branch_after = {
            "metrics.py": (
                "def row(value: int) -> dict:\n"
                "    if value < 3000:\n"
                '        return {"duration_ms": 0}\n'
                '    return {"duration_ms": value}\n'
            )
        }
        self.assertEqual(_exec_runtime(r8_branch_before, "metrics")["value"], {"duration_ms": 2500})
        self.assertEqual(_exec_runtime(r8_branch_after, "metrics")["value"], {"duration_ms": 0})
        r8_ce1_ctx_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def row(value: int) -> dict:\n"
            "-    if value < 1000:\n"
            "+    if value < 3000:\n"
            '         return {"duration_ms": 0}\n'
            '     return {"duration_ms": value}\n'
        )
        r8_ce1_partial_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -10,3 +10,3 @@\n"
            "-    if value < 1000:\n"
            "+    if value < 3000:\n"
            '         return {"duration_ms": 0}\n'
            '     return {"duration_ms": value}\n'
        )

        # ------------------------------------------------------------------
        # Round-8 CE2/CE3: sync -> async same-fn & delegating `return await emit`
        # + valid async -> async control
        # ------------------------------------------------------------------
        async_same_mod = {"metrics.py": 'async def row(value: int) -> dict:\n    return {"duration_ms": value}\n'}
        async_deleg_mod = {
            "metrics.py": (
                "async def row(value: int) -> dict:\n"
                "    return await emit(value)\n"
                "async def emit(value: int) -> dict:\n"
                '    return {"duration_ms": value}\n'
            )
        }
        self.assertEqual(
            _exec_runtime(async_same_mod, "metrics"),
            {"is_coro": True, "value": {"duration_ms": 2500}},
        )
        self.assertEqual(
            _exec_runtime(async_deleg_mod, "metrics"),
            {"is_coro": True, "value": {"duration_ms": 2500}},
        )
        r8_ce2_sync_to_async_same_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def row(value: int) -> dict:\n"
            "+async def row(value: int) -> dict:\n"
            '     return {"duration_ms": value}\n'
        )
        r8_ce3_sync_to_async_deleg_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+async def row(value: int) -> dict:\n"
            "+    return await emit(value)\n"
            "@@ -20,0 +20,2 @@\n"
            "+async def emit(value: int) -> dict:\n"
            '+    return {"duration_ms": value}\n'
        )
        r8_ce3_async_missing_await_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " async def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    return emit(value)\n"
            "@@ -20,0 +20,2 @@\n"
            "+async def emit(value: int) -> dict:\n"
            '+    return {"duration_ms": value}\n'
        )
        r8_ce3_pos_async_to_async_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " async def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+    return await emit(value)\n"
            "@@ -20,0 +20,2 @@\n"
            "+async def emit(value: int) -> dict:\n"
            '+    return {"duration_ms": value}\n'
        )

        # ------------------------------------------------------------------
        # Round-8 CE4: callee `to_val` unit change in same hunk, other hunk,
        # other file, and out-of-hunk line-25 caller
        # ------------------------------------------------------------------
        callee_before = {
            "conv.py": "def to_val(x: int) -> int:\n    return x\n",
            "metrics.py": (
                "from conv import to_val\n"
                "def row(value: int) -> dict:\n"
                '    return {"duration_ms": to_val(value)}\n'
            ),
        }
        callee_after = {
            "conv.py": "def to_val(x: int) -> int:\n    return x // 1000\n",
            "metrics.py": (
                "from conv import to_val\n"
                "def row(value: int) -> dict:\n"
                '    return {"duration_ms": to_val(value), "extra": 1}\n'
            ),
        }
        self.assertEqual(_exec_runtime(callee_before, "metrics")["value"], {"duration_ms": 2500})
        self.assertEqual(_exec_runtime(callee_after, "metrics")["value"], {"duration_ms": 2, "extra": 1})

        r8_ce4_same_hunk_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def to_val(x: int) -> int:\n"
            "-    return x\n"
            "+    return x // 1000\n"
            " def row(value: int) -> dict:\n"
            '     return {"duration_ms": to_val(value)}\n'
        )
        r8_ce4_other_hunk_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def to_val(x: int) -> int:\n"
            "-    return x\n"
            "+    return x // 1000\n"
            "@@ -20,2 +20,2 @@\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": to_val(value)}\n'
            '+    return {"duration_ms": to_val(value), "extra": 1}\n'
        )
        r8_ce4_other_file_patch = (
            "diff --git a/conv.py b/conv.py\n"
            "--- a/conv.py\n"
            "+++ b/conv.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def to_val(x: int) -> int:\n"
            "-    return x\n"
            "+    return x // 1000\n"
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,3 +1,3 @@\n"
            " from conv import to_val\n"
            " def row(value: int) -> dict:\n"
            '-    return {"duration_ms": to_val(value)}\n'
            '+    return {"duration_ms": to_val(value), "extra": 1}\n'
        )
        r8_ce4_ooh_line25_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def to_val(x: int) -> int:\n"
            "-    return x\n"
            "+    return x // 1000\n"
        )

        # ------------------------------------------------------------------
        # Round-8 self-audit checks: default param `scale=1->1000`,
        # `@property` getter `m.ms`, C `if` & value change, cross-file fallback,
        # def-less partial hunk unknown free var, touched fn body drift
        # ------------------------------------------------------------------
        def_before = {
            "metrics.py": (
                "def row(value: int, scale: int = 1) -> dict:\n"
                '    return {"duration_ms": value // scale}\n'
            )
        }
        def_after = {
            "metrics.py": (
                "def row(value: int, scale: int = 1000) -> dict:\n"
                '    return {"duration_ms": value // scale}\n'
            )
        }
        self.assertEqual(_exec_runtime(def_before, "metrics")["value"], {"duration_ms": 2500})
        self.assertEqual(_exec_runtime(def_after, "metrics")["value"], {"duration_ms": 2})
        r8_sa_default_param_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def row(value: int, scale: int = 1) -> dict:\n"
            "+def row(value: int, scale: int = 1000) -> dict:\n"
            '     return {"duration_ms": value // scale}\n'
        )
        r8_sa_default_helper_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def row(value: int, scale: int = 1) -> dict:\n"
            '-    return {"duration_ms": value // scale}\n'
            "+def row(value: int, scale: int = 1000) -> dict:\n"
            "+    return emit(value, scale)\n"
            "@@ -20,0 +20,2 @@\n"
            "+def emit(v: int, s: int) -> dict:\n"
            '+    return {"duration_ms": v // s}\n'
        )

        prop_before = {
            "metrics.py": (
                "class Metric:\n"
                "    def __init__(self, v: int):\n"
                "        self._v = v\n"
                "    @property\n"
                "    def ms(self) -> int:\n"
                "        return self._v\n"
                "def row(m: Metric) -> dict:\n"
                '    return {"duration_ms": m.ms}\n'
            )
        }
        prop_after = {
            "metrics.py": (
                "class Metric:\n"
                "    def __init__(self, v: int):\n"
                "        self._v = v\n"
                "    @property\n"
                "    def ms(self) -> int:\n"
                "        return self._v // 1000\n"
                "def row(m: Metric) -> dict:\n"
                '    return {"duration_ms": m.ms}\n'
            )
        }
        self.assertEqual(
            _exec_runtime(prop_before, "metrics", "mod.row(mod.Metric(2500))")["value"],
            {"duration_ms": 2500},
        )
        self.assertEqual(
            _exec_runtime(prop_after, "metrics", "mod.row(mod.Metric(2500))")["value"],
            {"duration_ms": 2},
        )
        r8_sa_property_getter_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -4,5 +4,5 @@\n"
            "     @property\n"
            "     def ms(self) -> int:\n"
            "-        return self._v\n"
            "+        return self._v // 1000\n"
            " def row(m: Metric) -> dict:\n"
            '     return {"duration_ms": m.ms}\n'
        )

        r8_sa_c_if_patch = (
            "diff --git a/metrics.c b/metrics.c\n"
            "--- a/metrics.c\n"
            "+++ b/metrics.c\n"
            "@@ -1,5 +1,5 @@\n"
            " void write_row(int value) {\n"
            "-    if (value < 1000)\n"
            "+    if (value < 3000)\n"
            '         printf("{\\"duration_ms\\": 0}");\n'
            '     printf("{\\"duration_ms\\": %d}", value);\n'
            " }\n"
        )
        r8_sa_c_val_change_patch = (
            "diff --git a/metrics.c b/metrics.c\n"
            "--- a/metrics.c\n"
            "+++ b/metrics.c\n"
            "@@ -1,3 +1,3 @@\n"
            " void write_row(int value) {\n"
            '-    printf("{\\"duration_ms\\": %d}", value);\n'
            '+    printf("{\\"duration_ms\\": %d}", value / 1000);\n'
            " }\n"
        )
        r8_sa_c_guard_add_patch = (
            "diff --git a/metrics.c b/metrics.c\n"
            "--- a/metrics.c\n"
            "+++ b/metrics.c\n"
            "@@ -1,3 +1,4 @@\n"
            " int write_row(int value) {\n"
            "+    if (value < 3000) return 0;\n"
            "     return value;\n"
            " }\n"
        )
        r8_sa_cross_file_safe_fallback_patch = (
            "diff --git a/conv.py b/conv.py\n"
            "--- a/conv.py\n"
            "+++ b/conv.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def to_val(x: int) -> int:\n"
            "-    return x\n"
            "+    return x // 1000\n"
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -10,2 +10,2 @@\n"
            " def other() -> dict:\n"
            '-    return {"a": 1}\n'
            '+    return {"a": 1, "b": 2}\n'
        )
        r8_sa_defless_partial_free_var_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def to_val(x: int) -> int:\n"
            "-    return x\n"
            "+    return x // 1000\n"
            "@@ -25,1 +25,1 @@\n"
            '-    return {"duration_ms": ms}\n'
            '+    return {"duration_ms": ms, "extra": 1}\n'
        )
        r8_sa_opt_param_body_drift_patch = (
            "diff --git a/metrics.py b/metrics.py\n"
            "--- a/metrics.py\n"
            "+++ b/metrics.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def row(value: int) -> dict:\n"
            '-    return {"duration_ms": value}\n'
            "+def row(value: int, extra: int = 0) -> dict:\n"
            '+    return {"duration_ms": value // 1000}\n'
        )

        cases = [
            # Round-7 CE1, CE2, CE3 + positive controls
            ("r7-ce1-wrong-module", r7_ce1_patch, _finding("F-R7-CE1", line=3), "insufficient"),
            ("r7-pos-rel-import", r7_pos_rel_patch, _finding("F-R7-POS1", file_path="pkg_a/cli.py", line=3), "reject"),
            ("r7-ce2-nested-shadow", r7_ce2_nested_patch, _finding("F-R7-CE2A", line=4), "insufficient"),
            ("r7-ce2-lambda-shadow", r7_ce2_lambda_patch, _finding("F-R7-CE2B", line=3), "insufficient"),
            ("r7-ce2-param-shadow", r7_ce2_param_patch, _finding("F-R7-CE2C", line=4), "insufficient"),
            ("r7-ce3-finally-caller", r7_ce3_caller_patch, _finding("F-R7-CE3A", line=2), "insufficient"),
            ("r7-ce3-finally-helper", r7_ce3_helper_patch, _finding("F-R7-CE3B", line=2), "insufficient"),
            ("r7-ce3-finally-single", r7_ce3_single_patch, _finding("F-R7-CE3C", line=2), "insufficient"),
            ("r7-pos-same-mod-helper", r7_pos_same_mod_patch, _finding("F-R7-POS2", line=3), "reject"),
            # Round-8 CE1: branch condition threshold (context return + partial hunk)
            ("r8-ce1-branch-ctx", r8_ce1_ctx_patch, _finding("F-R8-CE1A", line=2), "insufficient"),
            ("r8-ce1-branch-partial", r8_ce1_partial_patch, _finding("F-R8-CE1B", line=10), "insufficient"),
            # Round-8 CE2/CE3: sync -> async same-fn & delegating + valid async->async control
            ("r8-ce2-sync-async-same-dur", r8_ce2_sync_to_async_same_patch, _finding("F-R8-CE2A", line=2), "insufficient"),
            ("r8-ce2-sync-async-same-fn", r8_ce2_sync_to_async_same_patch, _finding("F-R8-CE2B", target_symbol="row", line=1, evidence="row changed to async def"), "support"),
            ("r8-ce3-sync-async-deleg-dur", r8_ce3_sync_to_async_deleg_patch, _finding("F-R8-CE3A", line=2), "insufficient"),
            ("r8-ce3-sync-async-deleg-fn", r8_ce3_sync_to_async_deleg_patch, _finding("F-R8-CE3B", target_symbol="row", line=1, evidence="row changed to async def"), "support"),
            ("r8-ce3-async-missing-await", r8_ce3_async_missing_await_patch, _finding("F-R8-CE3C", line=2), "insufficient"),
            ("r8-ce3-pos-async-to-async", r8_ce3_pos_async_to_async_patch, _finding("F-R8-CE3-POS", line=2), "reject"),
            # Round-8 CE4: callee unit change (same hunk / other hunk / other file / out-of-hunk line 25)
            ("r8-ce4-same-hunk", r8_ce4_same_hunk_patch, _finding("F-R8-CE4A", line=4), "insufficient"),
            ("r8-ce4-other-hunk", r8_ce4_other_hunk_patch, _finding("F-R8-CE4B", line=21), "insufficient"),
            ("r8-ce4-other-file", r8_ce4_other_file_patch, _finding("F-R8-CE4C", line=3), "insufficient"),
            ("r8-ce4-ooh-line25", r8_ce4_ooh_line25_patch, _finding("F-R8-CE4D", line=25), "insufficient"),
            # Round-8 self-audit checks
            ("r8-sa-default-param-dur", r8_sa_default_param_patch, _finding("F-R8-SA1A", line=2), "insufficient"),
            ("r8-sa-default-param-fn", r8_sa_default_param_patch, _finding("F-R8-SA1B", target_symbol="row", line=1, evidence="changed default scale on row"), "insufficient"),
            ("r8-sa-default-helper", r8_sa_default_helper_patch, _finding("F-R8-SA1C", line=2), "insufficient"),
            ("r8-sa-property-getter", r8_sa_property_getter_patch, _finding("F-R8-SA2", line=8), "insufficient"),
            ("r8-sa-c-if-branch", r8_sa_c_if_patch, _finding("F-R8-SA3A", file_path="metrics.c", line=2), "insufficient"),
            ("r8-sa-c-val-change", r8_sa_c_val_change_patch, _finding("F-R8-SA3B", file_path="metrics.c", line=2), "insufficient"),
            ("r8-sa-c-guard-add", r8_sa_c_guard_add_patch, _finding("F-R8-SA3C", target_symbol="write_row", file_path="metrics.c", line=1, evidence="write_row added guard"), "insufficient"),
            ("r8-sa-cross-file-fallback", r8_sa_cross_file_safe_fallback_patch, _finding("F-R8-SA4", line=25), "insufficient"),
            ("r8-sa-defless-partial-var", r8_sa_defless_partial_free_var_patch, _finding("F-R8-SA5", line=25), "insufficient"),
            ("r8-sa-opt-param-body-drift", r8_sa_opt_param_body_drift_patch, _finding("F-R8-SA6", target_symbol="row", line=1, evidence="row body semantics changed"), "insufficient"),
        ]
        for change_id, patch_text, finding, expected_verdict in cases:
            rep = _run_iso(change_id, patch_text, [finding])
            verdict = rep["verdicts"][0]
            self.assertEqual(verdict["verdict"], expected_verdict, msg=f"{change_id}: {verdict}")
            self.assertTrue(verdict["evidence_complete"], msg=f"{change_id}: {verdict}")

    def test_p1_03_round9_param_binding_shifts_and_truncated_hunks(self) -> None:
        """Round-9 P1-03: verify param call-binding shifts and truncated -U3 hunks in isolated subprocesses."""
        def _run_iso(change_id: str, patch_text: str, findings: list[dict]) -> dict:
            rep = run_isolated_recheck_process(
                change_id=change_id,
                source_commit=self.sha1,
                patch_text=patch_text,
                findings=findings,
                reviewer_session_id="sess-reviewer-r9",
            )
            self.assertEqual(rep["execution_mode"], "independent_recheck", msg=change_id)
            self.assertTrue(rep["independent_session"], msg=change_id)
            self.assertTrue(rep["session_receipt_verified"], msg=change_id)
            self.assertNotEqual(rep["session_receipt"]["worker_pid"], os.getpid(), msg=change_id)
            return rep

        def _finding(
            fid: str,
            *,
            target_symbol: str = "duration_ms",
            file_path: str = "metrics.py",
            line: int = 2,
            evidence: str = "duration_ms output semantics changed",
        ) -> dict:
            return {
                "id": fid,
                "file": file_path,
                "line": line,
                "category": "public_interface_compatibility",
                "target_symbol": target_symbol,
                "evidence": evidence,
            }

        cases = [
            (
                "r9-prepend-param",
                (
                    "diff --git a/metrics.py b/metrics.py\n"
                    "--- a/metrics.py\n"
                    "+++ b/metrics.py\n"
                    "@@ -1,2 +1,2 @@\n"
                    "-def row(value):\n"
                    "+def row(prefix, value=0):\n"
                    '     return {"duration_ms": value}\n'
                ),
                _finding("F-R9-PREPEND"),
                "insufficient",
            ),
            (
                "r9-swap-pos-params",
                (
                    "diff --git a/metrics.py b/metrics.py\n"
                    "--- a/metrics.py\n"
                    "+++ b/metrics.py\n"
                    "@@ -1,2 +1,2 @@\n"
                    "-def row(value, scale):\n"
                    "+def row(scale, value):\n"
                    '     return {"duration_ms": value}\n'
                ),
                _finding("F-R9-SWAP"),
                "insufficient",
            ),
            (
                "r9-insert-before-varargs",
                (
                    "diff --git a/metrics.py b/metrics.py\n"
                    "--- a/metrics.py\n"
                    "+++ b/metrics.py\n"
                    "@@ -1,2 +1,2 @@\n"
                    "-def row(first, *args):\n"
                    "+def row(first, extra=0, *args):\n"
                    '     return {"duration_ms": args[0] if args else first}\n'
                ),
                _finding("F-R9-VARARGS"),
                "insufficient",
            ),
            (
                "r9-pos-to-kwonly",
                (
                    "diff --git a/metrics.py b/metrics.py\n"
                    "--- a/metrics.py\n"
                    "+++ b/metrics.py\n"
                    "@@ -1,2 +1,2 @@\n"
                    "-def row(value):\n"
                    "+def row(*, value):\n"
                    '     return {"duration_ms": value}\n'
                ),
                _finding("F-R9-KWONLY"),
                "insufficient",
            ),
            (
                "r9-u3-truncated-kw-steal",
                (
                    "diff --git a/metrics.py b/metrics.py\n"
                    "--- a/metrics.py\n"
                    "+++ b/metrics.py\n"
                    "@@ -1,4 +1,4 @@\n"
                    "-def row(value, **kw):\n"
                    "+def row(value, tag=1, **kw):\n"
                    "     return dict(\n"
                    "         a=value,\n"
                    "         b=kw,\n"
                ),
                _finding("F-R9-U3-KW", target_symbol="row", line=1, evidence="row steals tag from **kw"),
                "insufficient",
            ),
            (
                "r9-append-optional-control",
                (
                    "diff --git a/metrics.py b/metrics.py\n"
                    "--- a/metrics.py\n"
                    "+++ b/metrics.py\n"
                    "@@ -1,2 +1,2 @@\n"
                    "-def row(value):\n"
                    '+def row(value, tag="ok"):\n'
                    '     return {"duration_ms": value}\n'
                ),
                _finding("F-R9-APPEND-OK"),
                "reject",
            ),
        ]
        for change_id, patch_text, finding, expected_verdict in cases:
            rep = _run_iso(change_id, patch_text, [finding])
            verdict = rep["verdicts"][0]
            self.assertEqual(verdict["verdict"], expected_verdict, msg=f"{change_id}: {verdict}")
            self.assertTrue(verdict["evidence_complete"], msg=f"{change_id}: {verdict}")

    def test_recheck_component_manifest_present_and_zero_private_deps(self) -> None:
        m = json.loads((UBBOT_ROOT / "catalog" / "recheck-component-manifest.json").read_text(encoding="utf-8"))
        self.assertFalse(m["requires_private_repo"])
        self.assertEqual(m["license"], "MulanPSL-2.0")


if __name__ == "__main__":
    unittest.main()
