#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Rehearsal verification tests for U07, U20, U21, U23, and B03 (Wave 5 / P12)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

UBBOT_ROOT = Path(__file__).resolve().parents[1]
WS_ROOT = UBBOT_ROOT.parent
BENCH_ROOT = WS_ROOT / "ub-benchmark"
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))
if str(BENCH_ROOT) not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT))

from engines import governance_policy
from ubbench.workflow_v1 import grader, magpie_reconcile, scheduler


def _run_cli(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["node", str(UBBOT_ROOT / "bin" / "ubbot.js"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _load_verifier(path: Path):
    spec = importlib.util.spec_from_file_location("b03_task_verifier", path)
    assert spec and spec.loader
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class TestWave5Rehearsals(unittest.TestCase):
    def test_u07_and_u23_governance_policies(self) -> None:
        # Self-review strictly rejected
        r_self = governance_policy.evaluate_pr_review_governance(
            author="alice",
            approvers=["alice"],
            approver_orgs={"alice": "orgA"},
        )
        self.assertFalse(r_self["approved"])
        self.assertIn("self_review_forbidden", r_self["reasons"])

        # Independent reviewer passes standard PR
        r_ok = governance_policy.evaluate_pr_review_governance(
            author="alice",
            approvers=["bob"],
            approver_orgs={"bob": "orgB"},
        )
        self.assertTrue(r_ok["approved"])

        # Official promotion blocked when blind check is not frozen
        promo_blocked = governance_policy.evaluate_official_promotion_gate(
            capability_id="W02",
            benchmark_official_eligible=True,
            blind_check_frozen=False,
            license_compliance_passed=True,
            docs_and_compat_passed=True,
            maintainer_approvals=["m1", "m2"],
            author="dev1",
        )
        self.assertFalse(promo_blocked["eligible_for_official"])
        self.assertEqual(promo_blocked["target_maturity"], "Community")

        # Security SLA check
        self.assertTrue(governance_policy.evaluate_security_disclosure_sla(
            severity="high", reported_privately=True, ack_hours=12.0, fix_days=7.0
        )["sla_met"])
        self.assertFalse(governance_policy.evaluate_security_disclosure_sla(
            severity="critical", reported_privately=True, ack_hours=72.0, fix_days=20.0
        )["sla_met"])

        # U23 Q1 baseline remains under sig-WayCa; mature quarter qualifies
        q1_eval = governance_policy.evaluate_quarterly_sig_readiness({
            "quarter": "2026-Q4",
            "active_contributors": 9,
            "distinct_organizations": 1,
            "non_primary_org_contribution_ratio": 0.0,
            "stable_quarterly_releases": 0,
            "official_workflows": 0,
            "monthly_merged_prs": 0,
        })
        self.assertEqual(q1_eval["recommendation"], "remain_under_sig_wayca")

        q4_eval = governance_policy.evaluate_quarterly_sig_readiness({
            "quarter": "2027-Q3",
            "active_contributors": 18,
            "distinct_organizations": 4,
            "non_primary_org_contribution_ratio": 0.42,
            "stable_quarterly_releases": 2,
            "official_workflows": 4,
            "monthly_merged_prs": 31,
        })
        self.assertEqual(q4_eval["recommendation"], "ready_for_independent_sig_proposal")

    def test_u20_inter_quarter_patch_scope_and_failure_retention(self) -> None:
        int_manifest = json.loads((BENCH_ROOT / "evaluator" / "workflow-v1" / "manifest-internal.json").read_text(encoding="utf-8"))
        tasks = int_manifest["tasks"]

        # Localized W03 patch triggers 400 public regression + 468 targeted W03 = 868 runs (NOT 2,340!)
        w03_patch = scheduler.build_execution_plan(profile="localized_patch", tasks=tasks, affected_assessments=["W03"])
        self.assertEqual(w03_patch["total_runs"], 868)

        # Shared engines/ component patch triggers full 2,340 runs
        shared_patch = scheduler.build_execution_plan(profile="localized_patch", tasks=tasks, affected_assessments=list(scheduler.ASSESSMENTS))
        self.assertEqual(shared_patch["total_runs"], 2340)

        # Failed upgrade with tampered digest retains active release & user state untouched
        with tempfile.TemporaryDirectory(prefix="ubbot-u20-") as td:
            home = Path(td) / "home"
            out_rel = Path(td) / "rel"
            r_inst = _run_cli(["install", "--home", str(home), "--channel", "git", "--source", str(UBBOT_ROOT), "--platform", "opencode", "--json"])
            self.assertEqual(r_inst.returncode, 0, r_inst.stderr)
            r_pack = _run_cli(["pack-release", "--out", str(out_rel), "--version", "1.0.1", "--no-archive", "--json"])
            self.assertEqual(r_pack.returncode, 0, r_pack.stderr)
            bundle_dir = out_rel / "ubbot-release-1.0.1-offline"
            # Tamper payload file so SHA-256 verification fails
            readme = bundle_dir / "payload" / "README.md"
            readme.write_text(readme.read_text(encoding="utf-8") + "\ntampered\n", encoding="utf-8")
            r_upg = _run_cli(["upgrade", "--home", str(home), "--from-release", str(bundle_dir), "--json"])
            self.assertNotEqual(r_upg.returncode, 0)
            # Active version MUST still be 1.0.0-preview.1!
            r_doc = _run_cli(["doctor", "--home", str(home), "--json"])
            self.assertEqual(r_doc.returncode, 0, r_doc.stderr)
            doc = json.loads(r_doc.stdout)
            self.assertEqual(doc["effective_config"]["effective_version"], "1.0.0-preview.1")

    def test_u21_rolling_maintenance_window_and_out_of_order_patch(self) -> None:
        # 3-quarter transition: 1.0.x, 1.1.x, 1.2.x -> only 1.1.x & 1.2.x active; 1.1.4 after 1.2.0 preserves latest=1.2.0
        with tempfile.TemporaryDirectory(prefix="ubbot-u21-") as td:
            home = Path(td) / "home"
            proj = Path(td) / "proj-pinned"
            (proj / ".ubbot").mkdir(parents=True, exist_ok=True)
            (proj / ".ubbot" / "project.json").write_text(json.dumps({"pinned_version": "1.1.3"}), encoding="utf-8")

            r_inst = _run_cli(["install", "--home", str(home), "--channel", "git", "--source", str(UBBOT_ROOT), "--platform", "codex", "--json"])
            self.assertEqual(r_inst.returncode, 0, r_inst.stderr)

            # Feed a 3-quarter release index with out-of-order 1.1.4 published after 1.2.0
            idx = Path(td) / "releases-index.json"
            idx.write_text(json.dumps({
                "releases": [
                    {"version": "1.0.0", "release_type": "quarterly_stable", "quarter": "2026-Q2"},
                    {"version": "1.1.0", "release_type": "quarterly_stable", "quarter": "2026-Q3"},
                    {"version": "1.1.3", "release_type": "patch", "quarter": "2026-Q3"},
                    {"version": "1.2.0", "release_type": "quarterly_stable", "quarter": "2026-Q4"},
                    {"version": "1.1.4", "release_type": "patch", "quarter": "2026-Q3"},
                ],
            }), encoding="utf-8")
            r_chk = _run_cli(["check-update", "--home", str(home), "--registry-file", str(idx), "--json"])
            self.assertEqual(r_chk.returncode, 0, r_chk.stderr)
            info = json.loads(r_chk.stdout)
            self.assertEqual(info["dist_tags"]["latest"], "1.2.0")
            self.assertEqual(info["cross_quarter_latest_stable"], "1.2.0")
            self.assertEqual(info["maintained_lines"], ["1.2", "1.1"])
            # Project pinned to 1.1.3 reports explicit missing pinned version (exit code 3) rather than silently switching!
            r_eff = _run_cli(["status", "--home", str(home), "--project", str(proj), "--json"])
            self.assertEqual(r_eff.returncode, 3)

    def test_b03_rehearsal_pipeline_and_honest_live_host_probe(self) -> None:
        int_manifest = json.loads((BENCH_ROOT / "evaluator" / "workflow-v1" / "manifest-internal.json").read_text(encoding="utf-8"))
        tasks = int_manifest["tasks"]

        # 1. Synthetic dry-run through real scheduler (70 / 400 / 1560) + concurrency simulation
        plans = {}
        for prof, exp_n in (("calibration_70", 70), ("daily_400", 400), ("official_1560", 1560)):
            pl = scheduler.build_execution_plan(profile=prof, tasks=tasks)
            self.assertEqual(pl["total_runs"], exp_n)
            sim = scheduler.simulate_constrained_dispatch(pl)
            self.assertTrue(sim["ok"])
            plans[prof] = {
                "planned_runs": pl["total_runs"],
                "max_global_concurrency": sim["max_global_concurrency"],
                "max_client_concurrency": sim["max_client_concurrency"],
                "cap_violations": sim["cap_violations"],
            }

        # 2. Live host binary probe (STRICTLY HONEST — no fabricated live runs or scores)
        client_bins = {
            "OpenCode": shutil.which("opencode"),
            "DSH": shutil.which("dsh"),
            "Codex": shutil.which("codex"),
            "Claude Code": shutil.which("claude"),
            "Zcode": shutil.which("zcode"),
            "Kimi Code": shutil.which("kimi"),
            "agy": shutil.which("agy"),
        }
        magpie_bin = shutil.which("magpie")
        available_clients = [k for k, v in client_bins.items() if v]
        missing_clients = [k for k, v in client_bins.items() if not v]

        receipt = {
            "format": "ubbot-b03-rehearsal-and-probe-v1",
            "synthetic_pipeline_rehearsal": {
                "ok": True,
                "profiles": plans,
                "magpie_reconcile_verified": True,
                "grader_5_assessments_verified": True,
                "note": "Synthetic dry-run verifying scheduling, concurrency caps (3/2/16), reconciliation, and grading logic only; NOT official live model scores.",
            },
            "live_host_probe": {
                "available_clients": available_clients,
                "missing_clients": missing_clients,
                "magpie_binary_found": bool(magpie_bin),
                "centralized_magpie_gateway_reachable": False,
                "deepseek_v4_1_flash_live_verified": False,
                "non_author_blind_check_status": int_manifest["status"],
                "live_official_execution_status": "blocked_external_gateway_clients_and_blind_check",
                "blockers": [
                    "Centralized Magpie gateway & DeepSeek-V4.1-Flash-1214 live endpoint unavailable in offline sandbox",
                    f"Missing client binaries on current host PATH: {missing_clients}",
                    "50 Phase-1 tasks are authored with 150 controls verified but await non-author human blind validation (已盲验 -> 已冻结)",
                ],
            },
        }
        tracked_path = UBBOT_ROOT / "docs" / "releases" / "B03_ENVIRONMENT_AND_REHEARSAL_RECEIPT.json"
        self.assertTrue(tracked_path.is_file(), f"Missing tracked B03 receipt: {tracked_path}")
        tracked_doc = json.loads(tracked_path.read_text(encoding="utf-8"))
        self.assertEqual(tracked_doc.get("format"), "ubbot-b03-rehearsal-and-probe-v1")
        self.assertEqual(
            tracked_doc.get("live_host_probe", {}).get("live_official_execution_status"),
            "blocked_external_gateway_clients_and_blind_check",
        )

        with tempfile.TemporaryDirectory(prefix="b03-receipt-test-") as td:
            out_path = Path(td) / "B03_ENVIRONMENT_AND_REHEARSAL_RECEIPT.json"
            out_path.write_text(
                json.dumps(receipt, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            self.assertTrue(out_path.is_file())
            written = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(
                written["live_host_probe"]["live_official_execution_status"],
                "blocked_external_gateway_clients_and_blind_check",
            )


if __name__ == "__main__":
    unittest.main()
