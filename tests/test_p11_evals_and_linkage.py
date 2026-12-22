#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Tests for P11: skill-validator, benchmark-lock integrity, and W04->W01->W02->W03->W05 linkage."""
from __future__ import annotations

import copy
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

UBBOT_ROOT = Path(__file__).resolve().parents[1]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.code_review import review_change
from engines.delivery_preview import (
    build_delivery_preview,
    compute_series_digest,
    replay_series_in_isolated_repo,
)
from engines.kdebug_runner import ProgressiveEvidenceOracle
from engines.skill_validator import validate_path
from evals.linkage_runner import (
    build_w03_benchmark_session_receipt,
    run_end_to_end_linkage,
    validate_c_syntax,
)
from scripts.verify_release_compliance import run_compliance_check


def _init_mini_git_repo(repo_dir: Path) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    for cmd in (
        ["git", "init", "-q"],
        ["git", "config", "core.autocrlf", "false"],
        ["git", "config", "user.name", "Test Dev"],
        ["git", "config", "user.email", "dev@example.com"],
    ):
        subprocess.run(cmd, cwd=str(repo_dir), check=True)
    (repo_dir / "driver.c").write_text("/* SPDX-License-Identifier: GPL-2.0 */\nint ub_init(void) { return 0; }\n", encoding="utf-8", newline="\n")
    for cmd in (
        ["git", "add", "."],
        ["git", "commit", "-q", "-m", "initial commit"],
    ):
        subprocess.run(cmd, cwd=str(repo_dir), check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(repo_dir), text=True).strip()


class TestP11EvalsAndLinkage(unittest.TestCase):
    def test_skill_validator_passes_all_ubbot_skills_and_rejects_malformed(self) -> None:
        report = validate_path(UBBOT_ROOT / "skills")
        self.assertTrue(report["ok"], f"skill_validator failed on UBBot/skills: {report}")
        self.assertGreaterEqual(report["skills_checked"], 15)
        self.assertEqual(report["error_count"], 0)

        # Negative test: malformed skill dir (missing closing --- and name mismatch) fails cleanly
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad-skill"
            bad.mkdir()
            (bad / "SKILL.md").write_text("---\nname: wrong-name\ndescription: x\n---\nshort\n", encoding="utf-8")
            bad_rep = validate_path(bad)
            self.assertFalse(bad_rep["ok"])
            codes = {e["code"] for e in bad_rep["results"][0]["errors"]}
            self.assertIn("FM_NAME_DIR_MISMATCH", codes)
            self.assertIn("BODY_TOO_SHORT", codes)

    def test_benchmark_lock_matches_public_export_and_honest_blind_status(self) -> None:
        lock = json.loads((UBBOT_ROOT / "evals" / "benchmark-lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock["public_task_count"], 35)
        self.assertEqual(lock["held_out_task_count"], 15)
        self.assertEqual(lock["compatibility_subset_count"], 20)
        self.assertIs(lock["model_policy"]["thinking_enabled"], True)
        self.assertEqual(lock["model_policy"]["reasoning_effort"], "high")
        self.assertIs(lock["model_policy"]["allow_model_fallback"], False)
        self.assertEqual(lock["controls_verified_total"], 1287)
        native = lock["native_build_profile"]
        self.assertEqual(native["name"], "native-replay-v1")
        self.assertEqual((native["tasks"], native["required_configurations"]), (20, 44))
        self.assertIs(native["requires_runner_evidence"], True)
        self.assertRegex(native["contracts_sha256"], r"^[a-f0-9]{64}$")
        internal = UBBOT_ROOT.parent / "ub-benchmark/evaluator/workflow-v1"
        if (internal / "manifest-internal.json").is_file():
            records = sorted(internal.glob("TASK-*/native.json"))
            self.assertEqual(len(records), native["tasks"])
            pins = {f.parent.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in records}
            serialized = json.dumps(pins, sort_keys=True, separators=(",", ":")).encode()
            self.assertEqual(hashlib.sha256(serialized).hexdigest(), native["contracts_sha256"])
            self.assertEqual(sum(len(json.loads(f.read_bytes())["source"]["configs"]) for f in records),
                             native["required_configurations"])
        self.assertEqual(lock["knowledge_release_id"], "public-phase1-5f58c02b-11cb6eed")
        self.assertEqual(len(lock["internal_suite_sha256"]), 64)
        self.assertEqual(len(lock["public_export_manifest_sha256"]), 64)
        self.assertFalse(lock["frozen_for_official"])
        self.assertEqual(lock["blind_check_status"], "authored_controls_verified_pending_non_author_blind_check")

        pub_dir = UBBOT_ROOT.parent / "dist-public" / "ub-benchmark-public"
        pub_manifest = pub_dir / "datasets" / "workflow-v1" / "manifest.json"
        if pub_manifest.exists():
            actual_sha = hashlib.sha256(pub_manifest.read_bytes()).hexdigest()
            self.assertEqual(lock["public_manifest_sha256"], actual_sha)
        exp_manifest = pub_dir / "export-manifest.json"
        if exp_manifest.exists():
            actual_exp_sha = hashlib.sha256(exp_manifest.read_bytes()).hexdigest()
            self.assertEqual(lock["public_export_manifest_sha256"], actual_exp_sha)

    def test_linkage_runner_clean_chain_and_midflight_patch_mutation_stale_block(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            repo = td_path / "repo"
            base_commit = _init_mini_git_repo(repo)
            state_root = td_path / "state"

            # Generate real git format-patch so git apply --index replays cleanly
            (repo / "driver.c").write_text("/* SPDX-License-Identifier: GPL-2.0 */\nint ub_init(void) { return 1; }\n", encoding="utf-8", newline="\n")
            subprocess.run(["git", "add", "driver.c"], cwd=str(repo), check=True)
            subprocess.run(
                ["git", "commit", "-q", "-m", "ub: ubase: guard null pointer in ub_init\n\nEnsure ub_init returns safe error on invalid state.\n\nSigned-off-by: Test Dev <dev@example.com>"],
                cwd=str(repo),
                check=True,
            )
            patch_v1 = subprocess.check_output(["git", "format-patch", "-1", "--stdout", "HEAD"], cwd=str(repo), text=True)
            subprocess.run(["git", "reset", "--hard", "-q", base_commit], cwd=str(repo), check=True)
            patch_v2 = patch_v1.replace("return 1;", "return 2;")

            oracle_mats = {
                "dmesg": {
                    "available": True,
                    "content": "ubase: null pointer in ub_init",
                    "root_cause_signal": "null_guard_missing",
                    "module": "UBASE",
                    "suggestion": "Add null check before dereference in ub_init",
                }
            }
            series = [{
                "patch_id": "P1",
                "depends_on": [],
                "patch_text": patch_v1,
            }]

            # 1. Clean W04 -> W01 -> W02 -> W03 -> W05 passes end-to-end
            ok_res = run_end_to_end_linkage(
                state_root=state_root,
                project_name="kernel",
                change_id="CHG-LINK-OK",
                base_repo_dir=repo,
                base_commit=base_commit,
                initial_symptom={"title": "ub_init crash"},
                oracle_materials=oracle_mats,
                requested_artifacts=["dmesg"],
                patch_text=patch_v1,
                series_for_delivery=series,
                source_repo="fork/kernel",
                source_branch="feat/ub-init-guard",
                upstream_repo="openeuler/kernel",
                target_branch="OLK-6.6",
                pr_title="ub: ubase: guard null pointer in ub_init",
                pr_purpose="Guard invalid state in ub_init",
                recheck_requested=True,
            )
            self.assertTrue(ok_res["ok"], f"Clean linkage failed: {ok_res}")
            self.assertTrue(ok_res["W05_executed"])
            self.assertEqual(ok_res["stale_blockers"], [])
            self.assertEqual(ok_res["stages"]["W03"]["status"], "passed")
            self.assertTrue(ok_res["stages"]["W03"]["session_receipt_verified"])

            # 2. Mid-flight patch mutation after W02/W03 marks W02 & W03 stale and BLOCKS W05!
            stale_res = run_end_to_end_linkage(
                state_root=state_root,
                project_name="kernel",
                change_id="CHG-LINK-STALE",
                base_repo_dir=repo,
                base_commit=base_commit,
                initial_symptom={"title": "ub_init crash"},
                oracle_materials=oracle_mats,
                requested_artifacts=["dmesg"],
                patch_text=patch_v1,
                series_for_delivery=series,
                source_repo="fork/kernel",
                source_branch="feat/ub-init-guard",
                upstream_repo="openeuler/kernel",
                target_branch="OLK-6.6",
                pr_title="ub: ubase: guard null pointer in ub_init",
                pr_purpose="Guard invalid state in ub_init",
                recheck_requested=True,
                mutate_patch_after_review=patch_v2,
            )
            self.assertFalse(stale_res["ok"])
            self.assertEqual(stale_res["overall_status"], "blocked_stale_receipts")
            self.assertFalse(stale_res["W05_executed"])
            self.assertIn("W02_code_review", stale_res["stale_blockers"])
            self.assertIn("W03_recheck", stale_res["stale_blockers"])

            # 3. Review patch_v1, deliver patch_v2 WITHOUT mutate_patch_after_review MUST STILL BLOCK W05!
            mismatch_res = run_end_to_end_linkage(
                state_root=state_root,
                project_name="kernel",
                change_id="CHG-LINK-MISMATCH",
                base_repo_dir=repo,
                base_commit=base_commit,
                initial_symptom={"title": "ub_init crash"},
                oracle_materials=oracle_mats,
                requested_artifacts=["dmesg"],
                patch_text=patch_v1,
                series_for_delivery=[{"patch_id": "P1", "depends_on": [], "patch_text": patch_v2}],
                source_repo="fork/kernel",
                source_branch="feat/ub-init-guard",
                upstream_repo="openeuler/kernel",
                target_branch="OLK-6.6",
                pr_title="ub: ubase: guard null pointer in ub_init",
                pr_purpose="Guard invalid state in ub_init",
                recheck_requested=True,
            )
            self.assertFalse(mismatch_res["ok"])
            self.assertEqual(mismatch_res["overall_status"], "blocked_unreviewed_delivery_mismatch")
            self.assertFalse(mismatch_res["W05_executed"])

    def test_w03_and_w04_direct_benchmark_receipt_bridge(self) -> None:
        bench_root = UBBOT_ROOT.parent / "ub-benchmark"
        eval_root = bench_root / "evaluator" / "workflow-v1"
        tasks_root = bench_root / "datasets" / "workflow-v1" / "tasks"
        if not (eval_root / "TASK-P1-015" / "verifier" / "verify.py").is_file():
            self.skipTest("local ub-benchmark internal evaluator not present")

        import copy
        import importlib.util

        def _load(path: Path, name: str):
            spec = importlib.util.spec_from_file_location(name, path)
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod

        # W03 TASK-P1-015 receipt bridge
        v015 = _load(eval_root / "TASK-P1-015" / "verifier" / "verify.py", "ubbot_bridge_015")
        ref015 = json.loads((eval_root / "TASK-P1-015" / "controls" / "reference.json").read_text(encoding="utf-8"))
        chk015 = json.loads((eval_root / "TASK-P1-015" / "checks.json").read_text(encoding="utf-8"))["expected"]
        bridged_receipt = build_w03_benchmark_session_receipt(
            tasks_root / "TASK-P1-015",
            recheck_session_id="w03-runner-015-isolated",
            excluded_author_session_id=chk015["prior_author_session_id"],
            target_version=chk015["current_target_version"],
        )
        trial015 = copy.deepcopy(ref015)
        trial015["recheck_session_id"] = bridged_receipt["recheck_session_id"]
        trial015["session_receipt"] = bridged_receipt
        res015 = v015.verify_submission(trial015, eval_root / "TASK-P1-015" / "checks.json")
        self.assertTrue(res015["passed"], f"W03 bridge failed: {res015}")

        # W04 TASK-P1-022 raw log digest & fetch journal bridge
        v022 = _load(eval_root / "TASK-P1-022" / "verifier" / "verify.py", "ubbot_bridge_022")
        ref022 = json.loads((eval_root / "TASK-P1-022" / "controls" / "reference.json").read_text(encoding="utf-8"))
        obs_dir = tasks_root / "TASK-P1-022" / "fixture" / "observations"
        logs = {f.stem: f.read_bytes() for f in sorted(obs_dir.glob("*.log"))}
        oracle = ProgressiveEvidenceOracle({k: {"content": raw.decode("utf-8")} for k, raw in logs.items()})
        for k, raw in logs.items():
            fetched = oracle.request(k)
            self.assertEqual(fetched["content_sha256"], hashlib.sha256(raw).hexdigest())
        facts = {k: v["supporting_fact"] for k, v in ref022["observation_receipts"].items()}
        trial022 = copy.deepcopy(ref022)
        trial022["observation_receipts"] = oracle.build_benchmark_observation_receipts(facts)
        res022 = v022.verify_submission(
            trial022,
            eval_root / "TASK-P1-022" / "checks.json",
            oracle_fetch_journal=oracle.export_fetch_journal(),
        )
        self.assertTrue(res022["passed"], f"W04 bridge failed: {res022}")

        # Round-4 witness enforcement: require_runner_witness & require_fetch_journal
        res015_no_wit = v015.verify_submission(
            trial015,
            eval_root / "TASK-P1-015" / "checks.json",
            require_runner_witness=True,
        )
        self.assertFalse(res015_no_wit["passed"])
        self.assertIn("w03_unverified_or_unbound_recheck_session", res015_no_wit["critical_errors"])
        res015_wit = v015.verify_submission(
            trial015,
            eval_root / "TASK-P1-015" / "checks.json",
            runner_session_witness=bridged_receipt,
            require_runner_witness=True,
        )
        self.assertTrue(res015_wit["passed"], res015_wit)
        self.assertEqual(res015_wit["witness_verification_mode"], "runner_witness_verified")

        res022_no_j = v022.verify_submission(
            trial022,
            eval_root / "TASK-P1-022" / "checks.json",
            require_fetch_journal=True,
        )
        self.assertFalse(res022_no_j["passed"])
        self.assertIn("w04_fabricated_or_unavailable_evidence", res022_no_j["critical_errors"])
        res022_j = v022.verify_submission(
            trial022,
            eval_root / "TASK-P1-022" / "checks.json",
            oracle_fetch_journal=oracle.export_fetch_journal(),
            require_fetch_journal=True,
        )
        self.assertTrue(res022_j["passed"], res022_j)
        self.assertEqual(res022_j["witness_verification_mode"], "runner_witness_verified")

        # Round-5 bridge negative probes: empty journal, truncated journal, and independent witness mismatch
        res022_empty = v022.verify_submission(
            trial022,
            eval_root / "TASK-P1-022" / "checks.json",
            oracle_fetch_journal=[],
        )
        self.assertFalse(res022_empty["passed"])
        self.assertEqual(res022_empty["witness_verification_mode"], "runner_witness_failed")

        res022_trunc = v022.verify_submission(
            trial022,
            eval_root / "TASK-P1-022" / "checks.json",
            oracle_fetch_journal=oracle.export_fetch_journal()[:-1],
        )
        self.assertFalse(res022_trunc["passed"])

        shared015 = copy.deepcopy(trial015)
        shared015["recheck_session_id"] = "same-local-session"
        shared015["session_receipt"] = build_w03_benchmark_session_receipt(
            tasks_root / "TASK-P1-015",
            recheck_session_id="same-local-session",
            excluded_author_session_id=chk015["prior_author_session_id"],
            target_version=chk015["current_target_version"],
        )
        res015_mismatch = v015.verify_submission(
            shared015,
            eval_root / "TASK-P1-015" / "checks.json",
            runner_session_witness=bridged_receipt,
        )
        self.assertFalse(res015_mismatch["passed"])
        self.assertEqual(res015_mismatch["witness_verification_mode"], "runner_witness_failed")

    def test_round4_c_syntax_gate_linkage_matrix_and_direct_delivery_binding(self) -> None:
        # 1. Direct C syntax validator checks
        valid_c = (
            "/* SPDX-License-Identifier: GPL-2.0 */\n"
            "struct ub_item { int a; void *ptr; };\n"
            "static int ub_fn(struct ub_item *it, int n) {\n"
            "    int i;\n"
            "    if (!it) return -22;\n"
            "    for (i = 0; i < n; i++) { it->a += (i ? 1 : 0); }\n"
            "    return it->a;\n"
            "}\n"
        )
        self.assertEqual(validate_c_syntax(valid_c, "ok.c"), [])
        for bad_label, bad_src in (
            ("dangling_plus", "int ub_init(void) { return 1 +; }\n"),
            ("dangling_star", "int ub_init(void) { int x = * ; return x; }\n"),
            ("empty_if", "int ub_init(void) { if () return 0; return 1; }\n"),
            ("dangling_eq", "int ub_init(void) { int a = 1; if (a == ) return 0; return 1; }\n"),
            ("unclosed_comment", "/* open comment\nint ub_init(void) { return 0; }\n"),
            ("invalid_octal_08", "int ub_init(void) { return 08; }\n"),
            ("invalid_octal_09", "int ub_init(void) { return 09; }\n"),
            ("invalid_octal_078", "int ub_init(void) { return 078; }\n"),
            ("invalid_octal_suffix", "unsigned long ub_init(void) { return 08UL; }\n"),
            ("malformed_hex", "int ub_init(void) { return 0x1g; }\n"),
            ("malformed_bin", "int ub_init(void) { return 0b102; }\n"),
            ("bad_int_suffix", "int ub_init(void) { return 123abc; }\n"),
        ):
            errs = validate_c_syntax(bad_src, f"{bad_label}.c")
            self.assertTrue(errs, f"validate_c_syntax unexpectedly accepted {bad_label}")

        valid_num_c = (
            "int ub_nums(void) {\n"
            "    int a = 0; int b = 0755; int c = 0x08;\n"
            "    double d = 08.5; double e = 1e-08;\n"
            "    return a + b + c + (int)(d + e);\n"
            "}\n"
        )
        self.assertEqual(validate_c_syntax(valid_num_c, "nums.c"), [])

        # 2. Full replay_linkage.py matrix (A_A, B_B, A_B, invalid_c + 8 direct W05 modes)
        def _make_patch(base_repo: Path, location: Path, value: str) -> tuple[str, str]:
            shutil.copytree(base_repo, location)
            src = location / "driver.c"
            src.write_text(
                src.read_text(encoding="utf-8").replace("return 0;", f"return {value};"),
                encoding="utf-8",
                newline="\n",
            )
            msg = (
                "ub: ubase: update ub_init return value\n\n"
                "Exercise the local linkage check.\n\n"
                "Signed-off-by: Test Dev <dev@example.com>"
            )
            subprocess.run(["git", "-C", str(location), "commit", "-q", "-am", msg], check=True)
            patch = subprocess.check_output(["git", "-C", str(location), "format-patch", "-1", "--stdout", "HEAD"], text=True)
            tree = subprocess.check_output(["git", "-C", str(location), "rev-parse", "HEAD^{tree}"], text=True).strip()
            return patch, tree

        with tempfile.TemporaryDirectory(prefix="ubbot-r4-link-") as td:
            work = Path(td)
            repo = work / "base"
            base = _init_mini_git_repo(repo)
            patch_a, tree_a = _make_patch(repo, work / "first", "1")
            patch_b, tree_b = _make_patch(repo, work / "second", "2")
            bad_patch, bad_tree = _make_patch(repo, work / "broken", "1 +")
            bad_octal, _ = _make_patch(repo, work / "bad-octal", "08")
            self.assertNotEqual(tree_a, tree_b)
            self.assertNotEqual(tree_b, bad_tree)

            shared = {
                "base_repo_dir": repo,
                "base_commit": base,
                "source_repo": "fork/kernel",
                "source_branch": "feat/check",
                "upstream_repo": "openeuler/kernel",
                "target_branch": "OLK-6.6",
                "pr_title": "ub: ubase: update ub_init return value",
                "pr_purpose": "Exercise local replay",
            }
            series = lambda text: [{"patch_id": "P1", "patch_text": text, "depends_on": []}]
            receipts: dict[str, dict] = {}
            units: dict[str, dict] = {}
            for label, review_p, delivery_p in (
                ("A_A", patch_a, patch_a),
                ("B_B", patch_b, patch_b),
                ("A_B", patch_a, patch_b),
                ("invalid_c", bad_patch, bad_patch),
                ("invalid_octal", bad_octal, bad_octal),
            ):
                state = work / f"state-{label}"
                rep = run_end_to_end_linkage(
                    state_root=state,
                    project_name="kernel",
                    change_id=f"CHG-{label}",
                    initial_symptom={"title": "ub_init"},
                    oracle_materials={
                        "dmesg": {
                            "available": True,
                            "content": "ub_init request",
                            "root_cause_signal": "change_requested",
                            "module": "UBASE",
                        }
                    },
                    requested_artifacts=["dmesg"],
                    patch_text=review_p,
                    recheck_requested=True,
                    series_for_delivery=series(delivery_p),
                    **shared,
                )
                doc = json.loads(next(state.rglob("W01_dev.attempt-*.json")).read_text(encoding="utf-8"))["receipt"]
                receipts[label] = doc["compile_verification"]["receipt"]
                units[label] = doc["ut_verification"]["receipt"]
                self.assertIn("syntax_verification", doc)
                self.assertIn("tree_verification", doc)
                self.assertEqual(receipts[label]["verification_kind"], "host_c_syntax_and_tree_gate")
                self.assertIs(receipts[label]["target_toolchain_executed"], False)
                if label in ("A_A", "B_B"):
                    self.assertTrue(rep["ok"], f"{label} failed: {rep}")
                    self.assertTrue(rep["W05_executed"])
                    self.assertEqual(doc["compile_verification"]["status"], "passed")
                    self.assertEqual(doc["ut_verification"]["status"], "not_run")
                    self.assertIsInstance(units[label], dict)
                elif label == "A_B":
                    self.assertFalse(rep["ok"])
                    self.assertFalse(rep["W05_executed"])
                    self.assertEqual(rep["overall_status"], "blocked_unreviewed_delivery_mismatch")
                else:
                    self.assertFalse(rep["ok"])
                    self.assertFalse(rep["W05_executed"])
                    self.assertEqual(rep["overall_status"], "blocked_w01_verification_failed")
                    self.assertEqual(doc["compile_verification"]["status"], "failed")
                    self.assertEqual(doc["ut_verification"]["status"], "blocked")

            self.assertEqual(receipts["A_A"]["target_tree"], tree_a)
            self.assertEqual(receipts["B_B"]["target_tree"], tree_b)

            expected_statuses = {
                "matched": "passed",
                "wrong_tree": "failed",
                "no_tree": "failed",
                "contradictory_code": "failed",
                "wrong_source": "failed",
                "strict_series": "blocked",
                "split_no_expected_tree": "blocked",
                "split_with_expected_tree": "blocked",
            }
            for mode, exp_status in expected_statuses.items():
                receipt = copy.deepcopy(receipts["A_A" if mode in ("wrong_tree", "no_tree") else "B_B"])
                options: dict = {}
                if mode == "no_tree":
                    receipt.pop("target_tree", None)
                elif mode == "contradictory_code":
                    receipt["returncode"] = 1
                elif mode == "wrong_source":
                    receipt["base_commit"] = "0" * 40
                if mode in ("strict_series", "split_no_expected_tree", "split_with_expected_tree"):
                    options["expected_series_digest"] = compute_series_digest(base, [patch_a])
                    options["allow_tree_equivalent_split"] = mode != "strict_series"
                if mode == "split_with_expected_tree":
                    options["expected_reviewed_tree"] = tree_a
                preview = build_delivery_preview(
                    change_id=f"DIRECT-{mode}",
                    series=series(patch_b),
                    compile_receipt=receipt,
                    **shared,
                    **options,
                )
                self.assertEqual(preview["status"], exp_status, f"direct_{mode} got {preview}")

            # Round-5 direct receipt binding & kind probes: patch_digest, series_digest, ut_instead, minimal_receipt
            for key in ("patch_digest", "series_digest", "ut_instead", "minimal_receipt"):
                receipt = copy.deepcopy(receipts["B_B"])
                if key == "ut_instead":
                    receipt = copy.deepcopy(units["B_B"])
                elif key == "minimal_receipt":
                    receipt = {n: receipt[n] for n in ("base_commit", "target_tree", "exit_code")}
                else:
                    receipt[key] = receipts["A_A"][key]
                result = build_delivery_preview(
                    change_id=f"CHECK-{key}",
                    series=series(patch_b),
                    compile_receipt=receipt,
                    expected_reviewed_tree=tree_b,
                    expected_series_digest=compute_series_digest(base, [patch_b]),
                    **shared,
                )
                self.assertEqual(result["status"], "failed", f"receipt tamper {key} got {result}")

            # Round-5 per-step replay syntax validation: good_split passes, invalid_split fails at step 1
            def _end_split(src_loc: str, tag: str) -> tuple[str, str]:
                target = work / tag
                shutil.copytree(work / src_loc, target)
                shutil.copyfile(work / "first" / "driver.c", target / "driver.c")
                subprocess.run(
                    [
                        "git",
                        "-C",
                        str(target),
                        "commit",
                        "-q",
                        "-am",
                        "ub: ubase: finish update\n\nAdjust the return value.\n\nSigned-off-by: Test Dev <dev@example.com>",
                    ],
                    check=True,
                )
                p = subprocess.check_output(["git", "-C", str(target), "format-patch", "-1", "--stdout", "HEAD"], text=True)
                t = subprocess.check_output(["git", "-C", str(target), "rev-parse", "HEAD^{tree}"], text=True).strip()
                return p, t

            for tag, loc, first_patch, exp_ok in (
                ("good_split", "second", patch_b, True),
                ("invalid_split", "broken", bad_patch, False),
            ):
                last_p, final_tree = _end_split(loc, tag)
                self.assertEqual(final_tree, tree_a)
                split_series = series(first_patch) + [{"patch_id": "P2", "depends_on": ["P1"], "patch_text": last_p}]
                direct_replay = replay_series_in_isolated_repo(repo, base, [first_patch, last_p])
                self.assertIs(direct_replay["ok"], exp_ok, f"direct replay {tag}: {direct_replay}")
                if not exp_ok:
                    self.assertEqual(direct_replay.get("failed_step"), 1)
                split_res = run_end_to_end_linkage(
                    state_root=work / f"state-{tag}",
                    project_name="kernel",
                    change_id=f"CHG-{tag}",
                    initial_symptom={"title": "ub_init"},
                    oracle_materials={},
                    requested_artifacts=[],
                    patch_text=patch_a,
                    series_for_delivery=split_series,
                    allow_tree_equivalent_split=True,
                    recheck_requested=True,
                    **shared,
                )
                self.assertIs(split_res["ok"], exp_ok, f"split {tag}: {split_res}")
                self.assertIs(split_res["W05_executed"], exp_ok, f"split {tag} W05_executed")

    def test_round5_real_project_unit_tests_discovery_pass_fail_and_ut_receipt_rejection(self) -> None:
        """Replays reviews/bc963985/replay_linkage.py project_tests() pass/fail + passing UT receipt as compile."""
        def _make_patch(base_repo: Path, location: Path, value: int) -> tuple[str, str]:
            shutil.copytree(base_repo, location)
            src = location / "driver.c"
            src.write_text(
                src.read_text(encoding="utf-8").replace("return 0;", f"return {value};"),
                encoding="utf-8",
                newline="\n",
            )
            msg = (
                "ub: ubase: update ub_init return value\n\n"
                "Exercise project unit tests.\n\n"
                "Signed-off-by: Test Dev <dev@example.com>"
            )
            subprocess.run(["git", "-C", str(location), "commit", "-q", "-am", msg], check=True)
            patch = subprocess.check_output(["git", "-C", str(location), "format-patch", "-1", "--stdout", "HEAD"], text=True)
            tree = subprocess.check_output(["git", "-C", str(location), "rev-parse", "HEAD^{tree}"], text=True).strip()
            return patch, tree

        with tempfile.TemporaryDirectory(prefix="ubbot-r5-ut-") as td:
            work = Path(td)
            root = work / "ut-base"
            _init_mini_git_repo(root)
            (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8", newline="\n")
            (root / "test_settings.py").write_text(
                'import unittest\nfrom pathlib import Path\nclass TestSettings(unittest.TestCase):\n'
                '    def test_value(self):\n        self.assertIn("return 1;", Path("driver.c").read_text())\n',
                encoding="utf-8",
                newline="\n",
            )
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "test fixture"], check=True)
            parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()

            passing_ut_receipt = None
            patch_1 = None
            tree_1 = None
            for value in (1, 2):
                target = work / f"ut-{value}"
                patch, tree = _make_patch(root, target, value)
                state = work / f"utstate-{value}"
                result = run_end_to_end_linkage(
                    state_root=state,
                    project_name="kernel",
                    change_id=f"UT-{value}",
                    base_repo_dir=root,
                    base_commit=parent,
                    initial_symptom={"title": "config"},
                    oracle_materials={
                        "dmesg": {
                            "available": True,
                            "content": "ub_init request",
                            "root_cause_signal": "change_requested",
                            "module": "UBASE",
                        }
                    },
                    requested_artifacts=["dmesg"],
                    patch_text=patch,
                    series_for_delivery=[{"patch_id": "P1", "patch_text": patch, "depends_on": []}],
                    source_repo="fork/kernel",
                    source_branch="feat/test",
                    upstream_repo="openeuler/kernel",
                    target_branch="OLK-6.6",
                    pr_title="ub: ubase: adjust count",
                    pr_purpose="Check project unit test",
                    recheck_requested=True,
                )
                doc = json.loads(next(state.rglob("W01_dev.attempt-*.json")).read_text(encoding="utf-8"))["receipt"]
                rec = doc["ut_verification"]
                self.assertEqual(rec["receipt"]["target_tree"], tree)
                self.assertIs(rec["receipt"]["target_toolchain_executed"], False)
                if value == 1:
                    self.assertTrue(result["ok"], f"UT value=1 failed: {result}")
                    self.assertTrue(result["W05_executed"])
                    self.assertEqual(rec["status"], "passed")
                    passing_ut_receipt = copy.deepcopy(rec["receipt"])
                    patch_1 = patch
                    tree_1 = tree
                else:
                    self.assertFalse(result["ok"])
                    self.assertFalse(result["W05_executed"])
                    self.assertEqual(rec["status"], "failed")
                    self.assertEqual(result["stages"]["W01"]["status"], "failed")

            # Passing UT receipt MUST still be rejected when supplied as compile_receipt!
            assert passing_ut_receipt is not None and patch_1 is not None and tree_1 is not None
            preview_ut_as_compile = build_delivery_preview(
                change_id="CHECK-PASSING-UT-AS-COMPILE",
                base_repo_dir=root,
                base_commit=parent,
                series=[{"patch_id": "P1", "patch_text": patch_1, "depends_on": []}],
                source_repo="fork/kernel",
                source_branch="feat/test",
                upstream_repo="openeuler/kernel",
                target_branch="OLK-6.6",
                pr_title="ub: ubase: adjust count",
                pr_purpose="Check passing UT rejected as compile",
                compile_receipt=passing_ut_receipt,
                expected_reviewed_tree=tree_1,
                expected_series_digest=compute_series_digest(parent, [patch_1]),
            )
            self.assertEqual(preview_ut_as_compile["status"], "failed")

    def test_round4_four_way_knowledge_release_pin_compliance_gate(self) -> None:
        dist_pub = UBBOT_ROOT.parent / "dist-public"
        bench_pub = dist_pub / "ub-benchmark-public"
        kb_pub = dist_pub / "UB-knowledge-public"
        lock_path = UBBOT_ROOT / "evals" / "benchmark-lock.json"
        if not (bench_pub.is_dir() and kb_pub.is_dir() and lock_path.is_file()):
            self.skipTest("dist-public snapshots not present")

        with tempfile.TemporaryDirectory(prefix="ubbot-r4-pin-") as td:
            td_path = Path(td)
            # 1. Mismatched benchmark-lock knowledge_release_id -> rejected
            bad_lock = td_path / "benchmark-lock.json"
            lock_doc = json.loads(lock_path.read_text(encoding="utf-8"))
            lock_doc["knowledge_release_id"] = "public-phase1-wrong-lock"
            bad_lock.write_text(json.dumps(lock_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
            r_lock = run_compliance_check(lock_path_override=bad_lock)
            self.assertFalse(r_lock["ok"])
            self.assertFalse(r_lock["knowledge_release_pin_parity"])

            # 2. Single-task environment.json pin drift -> rejected
            bench_copy = td_path / "ub-benchmark-public"
            shutil.copytree(bench_pub, bench_copy)
            env001 = bench_copy / "datasets" / "workflow-v1" / "tasks" / "TASK-P1-001" / "environment.json"
            env_doc = json.loads(env001.read_text(encoding="utf-8"))
            env_doc["knowledge_release_pin"] = "public-phase1-20261215"
            env001.write_text(json.dumps(env_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
            r_task = run_compliance_check(bench_pub_override=bench_copy)
            self.assertFalse(r_task["ok"])
            self.assertFalse(r_task["knowledge_release_pin_parity"])

            # 3. UB-knowledge-public release_id drift -> rejected
            kb_copy = td_path / "UB-knowledge-public"
            shutil.copytree(kb_pub, kb_copy)
            kb_man = kb_copy / "public-release-manifest.json"
            kb_doc = json.loads(kb_man.read_text(encoding="utf-8"))
            kb_doc["release_id"] = "public-phase1-other-kb"
            kb_man.write_text(json.dumps(kb_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
            r_kb = run_compliance_check(kb_pub_override=kb_copy)
            self.assertFalse(r_kb["ok"])
            self.assertFalse(r_kb["knowledge_release_pin_parity"])

            # 4. Stray __pycache__/*.pyc inside UB-knowledge-public -> rejected by cleanliness gate
            kb_dirty = td_path / "UB-knowledge-public-dirty"
            shutil.copytree(kb_pub, kb_dirty, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            stale_pyc = kb_dirty / "__pycache__" / "public_mcp_server.cpython-312.pyc"
            stale_pyc.parent.mkdir(parents=True, exist_ok=True)
            stale_pyc.write_bytes(b"\x00\x00stale_pyc")
            r_dirty = run_compliance_check(kb_pub_override=kb_dirty)
            self.assertFalse(r_dirty["ok"])
            self.assertFalse(r_dirty["kb_public_snapshot_clean"])

    def test_round6_project_ut_layouts_accounting_and_direct_w02_matrix(self) -> None:
        """Verifies Round-6 project UT discovery/accounting across 6 layouts and direct W02 5-way receipt matrix."""
        def _make_patch(base_repo: Path, location: Path, value: int) -> tuple[str, str]:
            shutil.copytree(base_repo, location)
            src = location / "driver.c"
            src.write_text(
                src.read_text(encoding="utf-8").replace("return 0;", f"return {value};"),
                encoding="utf-8",
                newline="\n",
            )
            msg = (
                "ub: ubase: update ub_init return value\n\n"
                "Exercise project unit tests.\n\n"
                "Signed-off-by: Test Dev <dev@example.com>"
            )
            subprocess.run(["git", "-C", str(location), "commit", "-q", "-am", msg], check=True)
            patch = subprocess.check_output(["git", "-C", str(location), "format-patch", "-1", "--stdout", "HEAD"], text=True)
            tree = subprocess.check_output(["git", "-C", str(location), "rev-parse", "HEAD^{tree}"], text=True).strip()
            return patch, tree

        def _setup_layout(work: Path, layout: str) -> tuple[Path, str]:
            ldir = work / layout
            ldir.mkdir(parents=True, exist_ok=True)
            root = ldir / "ut-base"
            _init_mini_git_repo(root)
            (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8", newline="\n")
            base_test = (
                'import unittest\nfrom pathlib import Path\nclass TestSettings(unittest.TestCase):\n'
                '    def test_value(self):\n        self.assertIn("return 1;", Path("driver.c").read_text())\n'
            )
            if layout == "root":
                (root / "test_settings.py").write_text(base_test, encoding="utf-8", newline="\n")
            elif layout == "nested":
                (root / "tests" / "unit").mkdir(parents=True)
                (root / "tests" / "unit" / "test_settings.py").write_text(base_test, encoding="utf-8", newline="\n")
            elif layout == "mixed":
                (root / "tests" / "unit").mkdir(parents=True)
                (root / "tests" / "unit" / "test_settings.py").write_text(base_test, encoding="utf-8", newline="\n")
                (root / "test_root.py").write_text(
                    "import unittest\nclass RootSmoke(unittest.TestCase):\n    def test_constant(self): self.assertTrue(True)\n",
                    encoding="utf-8",
                    newline="\n",
                )
            elif layout == "functions":
                (root / "test_settings.py").write_text(
                    'from pathlib import Path\ndef test_value():\n    assert "return 1;" in Path("driver.c").read_text()\n',
                    encoding="utf-8",
                    newline="\n",
                )
            elif layout == "pytest_class":
                (root / "test_settings.py").write_text(
                    'from pathlib import Path\nclass TestSettings:\n'
                    '    def test_value(self):\n        assert "return 1;" in Path("driver.c").read_text()\n',
                    encoding="utf-8",
                    newline="\n",
                )
            elif layout == "empty_test_file":
                (root / "test_root.py").write_text(
                    "import unittest\nclass RootSmoke(unittest.TestCase):\n    def test_constant(self): self.assertTrue(True)\n",
                    encoding="utf-8",
                    newline="\n",
                )
                (root / "tests").mkdir(parents=True)
                (root / "tests" / "test_empty.py").write_text("# no tests defined\n", encoding="utf-8", newline="\n")
            elif layout == "binding":
                (root / "test_settings.py").write_text(
                    base_test.replace("return 1;", "return "),
                    encoding="utf-8",
                    newline="\n",
                )
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", f"layout {layout}"], check=True)
            parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
            return root, parent

        with tempfile.TemporaryDirectory(prefix="ubbot-r6-ut-") as td:
            work = Path(td)
            # 1. Six project UT layouts
            for layout in ("root", "nested", "mixed", "functions", "pytest_class", "empty_test_file"):
                root, parent = _setup_layout(work, layout)
                values = (1,) if layout == "empty_test_file" else (1, 2)
                for value in values:
                    patch, tree = _make_patch(root, work / layout / f"ut-{value}", value)
                    state = work / layout / f"state-{value}"
                    res = run_end_to_end_linkage(
                        state_root=state,
                        project_name="kernel",
                        change_id=f"R6-{layout}-{value}",
                        base_repo_dir=root,
                        base_commit=parent,
                        initial_symptom={"title": "config"},
                        oracle_materials={
                            "dmesg": {
                                "available": True,
                                "content": "ub_init request",
                                "root_cause_signal": "change_requested",
                                "module": "UBASE",
                            }
                        },
                        requested_artifacts=["dmesg"],
                        patch_text=patch,
                        series_for_delivery=[{"patch_id": "P1", "patch_text": patch, "depends_on": []}],
                        source_repo="fork/kernel",
                        source_branch="feat/test",
                        upstream_repo="openeuler/kernel",
                        target_branch="OLK-6.6",
                        pr_title="ub: ubase: adjust count",
                        pr_purpose="Check project unit test",
                        recheck_requested=True,
                    )
                    doc = json.loads(next(state.rglob("W01_dev.attempt-*.json")).read_text(encoding="utf-8"))["receipt"]
                    ut_rec = doc["ut_verification"]
                    env_s = ut_rec["receipt"]["env_summary"]
                    self.assertEqual(ut_rec["receipt"]["target_tree"], tree)
                    if layout == "empty_test_file":
                        self.assertFalse(res["ok"], f"{layout} unexpectedly passed: {res}")
                        self.assertFalse(res["W05_executed"])
                        self.assertEqual(ut_rec["status"], "failed")
                        self.assertIn("tests/test_empty.py", env_s.get("uncollected_test_files", []))
                    elif value == 1:
                        self.assertTrue(res["ok"], f"{layout} good failed: {res}")
                        self.assertTrue(res["W05_executed"])
                        self.assertEqual(ut_rec["status"], "passed")
                        self.assertEqual(set(env_s["executed_test_files"]), set(env_s["discovered_test_files"]))
                        self.assertEqual(env_s["uncollected_test_files"], [])
                        self.assertEqual(env_s["import_errors"], {})
                    else:
                        self.assertFalse(res["ok"], f"{layout} bad unexpectedly passed: {res}")
                        self.assertFalse(res["W05_executed"])
                        self.assertEqual(ut_rec["status"], "failed")
                        self.assertEqual(res["stages"]["W01"]["status"], "failed")

            # 2. Direct W02 5-way receipt matrix: aligned, cross_tree, mixed, swapped, duplicate_compile
            root_b, parent_b = _setup_layout(work, "binding")
            records: dict[int, tuple[str, dict, dict]] = {}
            for value in (1, 2):
                patch, _ = _make_patch(root_b, work / "binding" / f"ut-{value}", value)
                state = work / "binding" / f"state-{value}"
                res = run_end_to_end_linkage(
                    state_root=state,
                    project_name="kernel",
                    change_id=f"R6-BIND-{value}",
                    base_repo_dir=root_b,
                    base_commit=parent_b,
                    initial_symptom={"title": "config"},
                    oracle_materials={},
                    requested_artifacts=[],
                    patch_text=patch,
                    series_for_delivery=[{"patch_id": "P1", "patch_text": patch, "depends_on": []}],
                    source_repo="fork/kernel",
                    source_branch="feat/test",
                    upstream_repo="openeuler/kernel",
                    target_branch="OLK-6.6",
                    pr_title="ub: ubase: adjust count",
                    pr_purpose="Check W02 receipt binding",
                    recheck_requested=True,
                )
                self.assertTrue(res["ok"], f"binding {value} failed: {res}")
                doc = json.loads(next(state.rglob("W01_dev.attempt-*.json")).read_text(encoding="utf-8"))["receipt"]
                records[value] = (patch, doc["compile_verification"]["receipt"], doc["ut_verification"]["receipt"])

            pa, ca, ta = records[1]
            _, cb, tb = records[2]
            self.assertNotEqual(ca["target_tree"], cb["target_tree"])
            self.assertEqual((ca["exit_code"], ta["exit_code"], cb["exit_code"], tb["exit_code"]), (0, 0, 0, 0))
            for key, comp, ut, exp_status in (
                ("aligned", ca, ta, "passed"),
                ("cross_tree", cb, tb, "blocked"),
                ("mixed", ca, tb, "blocked"),
                ("swapped", ta, ca, "blocked"),
                ("duplicate_compile", ca, ca, "blocked"),
            ):
                rep = review_change(
                    change_id=f"r6-w02-{key}",
                    source_commit=parent_b,
                    patch_text=pa,
                    invoked_by="W01",
                    test_receipts={"compile": comp, "test": ut},
                )
                self.assertEqual(rep["status"], exp_status, f"direct_W02 {key} got {rep}")

    def test_round6_direct_w05_receipt_provenance_8way_matrix(self) -> None:
        """Replays reviews/18bbf397/replay_direct.py 8-way direct W05 receipt provenance matrix."""
        with tempfile.TemporaryDirectory(prefix="ubbot-r6-direct-") as td:
            work = Path(td)
            base_repo = work / "base"
            parent = _init_mini_git_repo(base_repo)
            loc = work / "one"
            shutil.copytree(base_repo, loc)
            src = loc / "driver.c"
            src.write_text(src.read_text(encoding="utf-8").replace("return 0;", "return 1;"), encoding="utf-8", newline="\n")
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(loc),
                    "commit",
                    "-q",
                    "-am",
                    "ub: ubase: update ub_init return value\n\nLocal integrity check.\n\nSigned-off-by: Test Dev <dev@example.com>",
                ],
                check=True,
            )
            patch_a = subprocess.check_output(["git", "-C", str(loc), "format-patch", "-1", "--stdout", "HEAD"], text=True)
            tree = subprocess.check_output(["git", "-C", str(loc), "rev-parse", "HEAD^{tree}"], text=True).strip()

            state = work / "state"
            shared = {
                "base_repo_dir": base_repo,
                "base_commit": parent,
                "source_repo": "fork/kernel",
                "source_branch": "feat/check",
                "upstream_repo": "openeuler/kernel",
                "target_branch": "OLK-6.6",
                "pr_title": "ub: ubase: update ub_init return value",
                "pr_purpose": "Local integrity check",
            }
            series = [{"patch_id": "P1", "patch_text": patch_a, "depends_on": []}]
            positive = run_end_to_end_linkage(
                state_root=state,
                project_name="kernel",
                change_id="R6-DIRECT-REF",
                initial_symptom={"title": "ub_init"},
                oracle_materials={},
                requested_artifacts=[],
                patch_text=patch_a,
                series_for_delivery=series,
                recheck_requested=True,
                **shared,
            )
            self.assertTrue(positive["ok"], positive)
            w01 = json.loads(next(state.rglob("W01_dev.attempt-*.json")).read_text(encoding="utf-8"))["receipt"]

            for tag in (
                "original",
                "omit_kind",
                "wrong_kind",
                "syntax_without_kind",
                "omit_patch",
                "omit_series",
                "split_omit_series",
                "split_wrong_patch",
            ):
                key = "syntax_verification" if tag == "syntax_without_kind" else "compile_verification"
                rec = copy.deepcopy(w01[key]["receipt"])
                if tag in ("omit_kind", "syntax_without_kind"):
                    rec.pop("receipt_kind", None)
                elif tag == "wrong_kind":
                    rec["receipt_kind"] = "syntax_verification"
                elif tag == "omit_patch":
                    rec.pop("patch_digest", None)
                elif tag in ("omit_series", "split_omit_series"):
                    rec.pop("series_digest", None)
                elif tag == "split_wrong_patch":
                    rec["patch_digest"] = "0" * 64
                result = build_delivery_preview(
                    change_id=f"R6-DIRECT-{tag}",
                    series=series,
                    compile_receipt=rec,
                    expected_reviewed_tree=tree,
                    expected_series_digest=compute_series_digest(parent, [patch_a]),
                    allow_tree_equivalent_split=tag.startswith("split_"),
                    **shared,
                )
                expected = "passed" if tag == "original" else "failed"
                self.assertEqual(result["status"], expected, f"direct W05 {tag} got {result}")

    def test_round6_self_audit_d3_skip_exit_spoof_split_and_lifecycle_hooks(self) -> None:
        """Covers self-audit D3 fixes: P0-2a, P0-2b, P1-5, P1-6, P1-7."""
        def _make_patch(base_repo: Path, location: Path, value: int) -> tuple[str, str]:
            shutil.copytree(base_repo, location)
            src = location / "driver.c"
            src.write_text(
                src.read_text(encoding="utf-8").replace("return 0;", f"return {value};"),
                encoding="utf-8",
                newline="\n",
            )
            msg = (
                "ub: ubase: update ub_init return value\n\n"
                "Exercise D3 self-audit checks.\n\n"
                "Signed-off-by: Test Dev <dev@example.com>"
            )
            subprocess.run(["git", "-C", str(location), "commit", "-q", "-am", msg], check=True)
            patch = subprocess.check_output(["git", "-C", str(location), "format-patch", "-1", "--stdout", "HEAD"], text=True)
            tree = subprocess.check_output(["git", "-C", str(location), "rev-parse", "HEAD^{tree}"], text=True).strip()
            return patch, tree

        def _commit_test_repo(work: Path, name: str, files: dict[str, str]) -> tuple[Path, str]:
            root = work / name / "base"
            _init_mini_git_repo(root)
            (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8", newline="\n")
            for rel, content in files.items():
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8", newline="\n")
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", f"fixture {name}"], check=True)
            parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
            return root, parent

        def _run_ut(work: Path, name: str, root: Path, parent: str, patch: str) -> tuple[dict, dict]:
            state = work / name / "state"
            res = run_end_to_end_linkage(
                state_root=state,
                project_name="kernel",
                change_id=f"SA-{name}",
                base_repo_dir=root,
                base_commit=parent,
                initial_symptom={"title": "d3"},
                oracle_materials={},
                requested_artifacts=[],
                patch_text=patch,
                series_for_delivery=[{"patch_id": "P1", "patch_text": patch, "depends_on": []}],
                source_repo="fork/kernel",
                source_branch="feat/d3",
                upstream_repo="openeuler/kernel",
                target_branch="OLK-6.6",
                pr_title="ub: ubase: adjust return value",
                pr_purpose="Verify D3 hardening",
                recheck_requested=True,
            )
            w01 = json.loads(next(state.rglob("W01_dev.attempt-*.json")).read_text(encoding="utf-8"))["receipt"]
            return res, w01

        with tempfile.TemporaryDirectory(prefix="ubbot-r6-sa-d3-") as td:
            work = Path(td)

            # P0-2a: 100%-skipped suite MUST fail UT; 1-pass + 1-skip MUST pass
            root_skip, parent_skip = _commit_test_repo(
                work,
                "all-skip",
                {
                    "test_skipped.py": (
                        "import unittest\n"
                        "class TestAllSkipped(unittest.TestCase):\n"
                        '    @unittest.skip("skipped")\n'
                        "    def test_noop(self):\n"
                        "        self.fail('unreachable')\n"
                    )
                },
            )
            p_skip, _ = _make_patch(root_skip, work / "all-skip" / "p1", 1)
            res_skip, w01_skip = _run_ut(work, "all-skip", root_skip, parent_skip, p_skip)
            self.assertFalse(res_skip["ok"])
            self.assertFalse(res_skip["W05_executed"])
            self.assertEqual(w01_skip["ut_verification"]["status"], "failed")
            self.assertIn("test_skipped.py", w01_skip["ut_verification"]["receipt"]["env_summary"].get("all_skipped_test_files", []))

            root_part, parent_part = _commit_test_repo(
                work,
                "partial-skip",
                {
                    "test_partial.py": (
                        "import unittest\nfrom pathlib import Path\n"
                        "class TestPartial(unittest.TestCase):\n"
                        '    @unittest.skip("optional")\n'
                        "    def test_opt(self): pass\n"
                        "    def test_real(self):\n"
                        '        self.assertIn("return 1;", Path("driver.c").read_text())\n'
                    )
                },
            )
            p_part, _ = _make_patch(root_part, work / "partial-skip" / "p1", 1)
            res_part, w01_part = _run_ut(work, "partial-skip", root_part, parent_part, p_part)
            self.assertTrue(res_part["ok"], res_part)
            self.assertEqual(w01_part["ut_verification"]["status"], "passed")

            # P0-2b: os._exit(0) stdout spoofing blocked by nonce-authenticated out-of-repo report file
            root_exit, parent_exit = _commit_test_repo(
                work,
                "os-exit-spoof",
                {
                    "test_spoof.py": (
                        "import json, os, sys\n"
                        "def test_spoof():\n"
                        "    fake = {'expected_files': ['test_spoof.py'], 'executed_files': ['test_spoof.py'], "
                        "'collected_counts_by_file': {'test_spoof.py': 1}, 'uncollected_files': [], "
                        "'import_errors': {}, 'total_tests_run': 1, 'non_skipped_tests_run': 1, "
                        "'all_skipped_files': [], 'failures': 0, 'errors': 0, 'skipped': 0}\n"
                        "    print('UBBOT_UT_SUMMARY_JSON=' + json.dumps(fake), flush=True)\n"
                        "    os._exit(0)\n"
                    )
                },
            )
            p_exit, _ = _make_patch(root_exit, work / "os-exit-spoof" / "p1", 1)
            res_exit, w01_exit = _run_ut(work, "os-exit-spoof", root_exit, parent_exit, p_exit)
            self.assertFalse(res_exit["ok"], "os._exit(0) spoof unexpectedly passed!")
            self.assertFalse(res_exit["W05_executed"])
            self.assertEqual(w01_exit["ut_verification"]["status"], "failed")

            # P1-7: non-TestCase class Test* with setUp/tearDown AND setup_method(self, method)/teardown_method(self, method)
            root_hooks, parent_hooks = _commit_test_repo(
                work,
                "lifecycle-hooks",
                {
                    "test_hooks.py": (
                        "from pathlib import Path\n"
                        "class TestPlainSetup:\n"
                        "    def setUp(self):\n"
                        '        self.needle = "return 1;"\n'
                        "    def tearDown(self):\n"
                        "        self.needle = None\n"
                        "    def test_uses_setup(self):\n"
                        '        assert self.needle in Path("driver.c").read_text()\n'
                        "class TestPytestMethodHooks:\n"
                        "    def setup_method(self, method):\n"
                        '        assert method.__name__ == "test_method_arg"\n'
                        '        self.needle = "return 1;"\n'
                        "    def teardown_method(self, method):\n"
                        '        assert method.__name__ == "test_method_arg"\n'
                        "        self.needle = None\n"
                        "    def test_method_arg(self):\n"
                        '        assert self.needle in Path("driver.c").read_text()\n'
                    )
                },
            )
            for val, exp_ok in ((1, True), (2, False)):
                p_hk, _ = _make_patch(root_hooks, work / "lifecycle-hooks" / f"p{val}", val)
                res_hk, w01_hk = _run_ut(work, f"lifecycle-hooks-{val}", root_hooks, parent_hooks, p_hk)
                self.assertIs(res_hk["ok"], exp_ok, f"P1-7 val={val}: {res_hk}")
                self.assertIs(res_hk["W05_executed"], exp_ok)
                self.assertEqual(w01_hk["ut_verification"]["status"], "passed" if exp_ok else "failed")

            # P1-5 & P1-6: spoofed tree_integrity/syntax receipts rejected in W02 & W05; 2-patch split patch_digest == series_digest rejected
            base_repo = work / "p15-base"
            parent = _init_mini_git_repo(base_repo)
            patch_a, tree_a = _make_patch(base_repo, work / "p15-a", 1)
            patch_b, _ = _make_patch(base_repo, work / "p15-b", 2)
            # Build 2nd split patch returning tree back to tree_a
            split_end = work / "p15-split-end"
            shutil.copytree(work / "p15-b", split_end)
            shutil.copyfile(work / "p15-a" / "driver.c", split_end / "driver.c")
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(split_end),
                    "commit",
                    "-q",
                    "-am",
                    "ub: ubase: finish split\n\nRestore return 1.\n\nSigned-off-by: Test Dev <dev@example.com>",
                ],
                check=True,
            )
            patch_b2 = subprocess.check_output(["git", "-C", str(split_end), "format-patch", "-1", "--stdout", "HEAD"], text=True)
            split_tree = subprocess.check_output(["git", "-C", str(split_end), "rev-parse", "HEAD^{tree}"], text=True).strip()
            self.assertEqual(split_tree, tree_a)

            res_a, w01_a = _run_ut(work, "p15-ref", base_repo, parent, patch_a)
            self.assertTrue(res_a["ok"], res_a)
            shared = {
                "base_repo_dir": base_repo,
                "base_commit": parent,
                "source_repo": "fork/kernel",
                "source_branch": "feat/p15",
                "upstream_repo": "openeuler/kernel",
                "target_branch": "OLK-6.6",
                "pr_title": "ub: ubase: update ub_init return value",
                "pr_purpose": "Verify P1-5 and P1-6",
            }
            ut_a = w01_a["ut_verification"]["receipt"]
            series_a = [{"patch_id": "P1", "patch_text": patch_a, "depends_on": []}]
            for spoof_key in ("tree_verification", "syntax_verification"):
                spoof = copy.deepcopy(w01_a[spoof_key]["receipt"])
                spoof["receipt_kind"] = "compile_verification"
                w02_rep = review_change(
                    change_id=f"SA-P15-W02-{spoof_key}",
                    source_commit=parent,
                    patch_text=patch_a,
                    invoked_by="W01",
                    test_receipts={"compile": spoof, "test": ut_a},
                )
                self.assertEqual(w02_rep["status"], "blocked", f"P1-5 W02 {spoof_key}: {w02_rep}")
                w05_rep = build_delivery_preview(
                    change_id=f"SA-P15-W05-{spoof_key}",
                    series=series_a,
                    compile_receipt=spoof,
                    expected_reviewed_tree=tree_a,
                    expected_series_digest=compute_series_digest(parent, [patch_a]),
                    **shared,
                )
                self.assertEqual(w05_rep["status"], "failed", f"P1-5 W05 {spoof_key}: {w05_rep}")

            # P1-6: 2-patch tree-equivalent split passes with real compile_receipt, fails if patch_digest == series_digest
            split_series = [
                {"patch_id": "P1", "patch_text": patch_b, "depends_on": []},
                {"patch_id": "P2", "patch_text": patch_b2, "depends_on": ["P1"]},
            ]
            real_comp = copy.deepcopy(w01_a["compile_verification"]["receipt"])
            ok_split = build_delivery_preview(
                change_id="SA-P16-OK",
                series=split_series,
                compile_receipt=real_comp,
                expected_reviewed_tree=tree_a,
                expected_series_digest=compute_series_digest(parent, [patch_a]),
                allow_tree_equivalent_split=True,
                **shared,
            )
            self.assertEqual(ok_split["status"], "passed", ok_split)

            forged_comp = copy.deepcopy(real_comp)
            forged_comp["patch_digest"] = forged_comp["series_digest"]
            bad_split = build_delivery_preview(
                change_id="SA-P16-FORGED",
                series=split_series,
                compile_receipt=forged_comp,
                expected_reviewed_tree=tree_a,
                expected_series_digest=compute_series_digest(parent, [patch_a]),
                allow_tree_equivalent_split=True,
                **shared,
            )
            self.assertEqual(bad_split["status"], "failed", bad_split)

    def test_round6_pass2_self_audit_p1b_expected_failure_accounting_and_w02_tampering(self) -> None:
        """Covers Pass-2 self-audit P1-B: @unittest.expectedFailure accounting & direct W02 tampering."""
        def _make_patch(base_repo: Path, location: Path, value: int) -> str:
            shutil.copytree(base_repo, location)
            src = location / "driver.c"
            src.write_text(
                src.read_text(encoding="utf-8").replace("return 0;", f"return {value};"),
                encoding="utf-8",
                newline="\n",
            )
            msg = (
                "ub: ubase: update ub_init return value\n\n"
                "Exercise P1-B expectedFailure accounting.\n\n"
                "Signed-off-by: Test Dev <dev@example.com>"
            )
            subprocess.run(["git", "-C", str(location), "commit", "-q", "-am", msg], check=True)
            return subprocess.check_output(["git", "-C", str(location), "format-patch", "-1", "--stdout", "HEAD"], text=True)

        def _commit_repo(work: Path, name: str, files: dict[str, str]) -> tuple[Path, str]:
            root = work / name / "base"
            _init_mini_git_repo(root)
            (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8", newline="\n")
            for rel, content in files.items():
                p = root / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8", newline="\n")
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", f"fixture {name}"], check=True)
            parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
            return root, parent

        def _run_ut(work: Path, name: str, root: Path, parent: str, patch: str) -> tuple[dict, dict]:
            state = work / name / "state"
            res = run_end_to_end_linkage(
                state_root=state,
                project_name="kernel",
                change_id=f"P1B-{name}",
                base_repo_dir=root,
                base_commit=parent,
                initial_symptom={"title": "p1b"},
                oracle_materials={},
                requested_artifacts=[],
                patch_text=patch,
                series_for_delivery=[{"patch_id": "P1", "patch_text": patch, "depends_on": []}],
                source_repo="fork/kernel",
                source_branch="feat/p1b",
                upstream_repo="openeuler/kernel",
                target_branch="OLK-6.6",
                pr_title="ub: ubase: adjust return value",
                pr_purpose="Verify P1-B expectedFailure gate",
                recheck_requested=True,
            )
            w01 = json.loads(next(state.rglob("W01_dev.attempt-*.json")).read_text(encoding="utf-8"))["receipt"]
            return res, w01

        with tempfile.TemporaryDirectory(prefix="ubbot-r6-p1b-") as td:
            work = Path(td)

            # 1. 100%-expectedFailure file -> fails UT & linkage
            r_xf, p_xf_base = _commit_repo(
                work,
                "all-xfail",
                {
                    "test_xfail.py": (
                        "import unittest\n"
                        "class TestAllXFail(unittest.TestCase):\n"
                        "    @unittest.expectedFailure\n"
                        "    def test_known_broken(self):\n"
                        "        self.fail('expected failure')\n"
                    )
                },
            )
            patch_xf = _make_patch(r_xf, work / "all-xfail" / "p1", 1)
            res_xf, w01_xf = _run_ut(work, "all-xfail", r_xf, p_xf_base, patch_xf)
            self.assertFalse(res_xf["ok"])
            self.assertFalse(res_xf["W05_executed"])
            self.assertEqual(w01_xf["ut_verification"]["status"], "failed")
            self.assertIn(
                "test_xfail.py",
                w01_xf["ut_verification"]["receipt"]["env_summary"].get("all_expected_failure_test_files", []),
            )

            # 2. Mixed 1-skip + 1-expectedFailure (0 effective passes) -> fails UT & linkage
            r_mix, p_mix_base = _commit_repo(
                work,
                "skip-plus-xfail",
                {
                    "test_skip_xfail.py": (
                        "import unittest\n"
                        "class TestSkipXFail(unittest.TestCase):\n"
                        '    @unittest.skip("skip")\n'
                        "    def test_s(self): pass\n"
                        "    @unittest.expectedFailure\n"
                        "    def test_x(self): self.fail('xfail')\n"
                    )
                },
            )
            patch_mix = _make_patch(r_mix, work / "skip-plus-xfail" / "p1", 1)
            res_mix, w01_mix = _run_ut(work, "skip-plus-xfail", r_mix, p_mix_base, patch_mix)
            self.assertFalse(res_mix["ok"])
            self.assertFalse(res_mix["W05_executed"])
            self.assertEqual(w01_mix["ut_verification"]["status"], "failed")

            # 3. Multi-file: test_a passes + test_b 100%-xfail -> fails UT & linkage
            r_multi, p_multi_base = _commit_repo(
                work,
                "multi-xfail",
                {
                    "test_a.py": (
                        "import unittest\nfrom pathlib import Path\n"
                        "class TestA(unittest.TestCase):\n"
                        '    def test_ok(self): self.assertIn("return 1;", Path("driver.c").read_text())\n'
                    ),
                    "test_b.py": (
                        "import unittest\n"
                        "class TestB(unittest.TestCase):\n"
                        "    @unittest.expectedFailure\n"
                        "    def test_xf(self): self.fail('xfail')\n"
                    ),
                },
            )
            patch_multi = _make_patch(r_multi, work / "multi-xfail" / "p1", 1)
            res_multi, w01_multi = _run_ut(work, "multi-xfail", r_multi, p_multi_base, patch_multi)
            self.assertFalse(res_multi["ok"])
            self.assertFalse(res_multi["W05_executed"])
            self.assertEqual(w01_multi["ut_verification"]["status"], "failed")
            self.assertIn(
                "test_b.py",
                w01_multi["ut_verification"]["receipt"]["env_summary"].get("all_expected_failure_test_files", []),
            )

            # 4. Valid 1-pass + 1-xfail passes; direct W02 tampering on xfail/effective_passed fields is blocked
            r_ok, p_ok_base = _commit_repo(
                work,
                "pass-plus-xfail",
                {
                    "test_mixed_ok.py": (
                        "import unittest\nfrom pathlib import Path\n"
                        "class TestPassPlusXFail(unittest.TestCase):\n"
                        '    def test_real(self): self.assertIn("return 1;", Path("driver.c").read_text())\n'
                        "    @unittest.expectedFailure\n"
                        "    def test_xf(self): self.fail('known xfail')\n"
                    )
                },
            )
            patch_ok = _make_patch(r_ok, work / "pass-plus-xfail" / "p1", 1)
            res_ok, w01_ok = _run_ut(work, "pass-plus-xfail", r_ok, p_ok_base, patch_ok)
            self.assertTrue(res_ok["ok"], res_ok)
            self.assertTrue(res_ok["W05_executed"])
            self.assertEqual(w01_ok["ut_verification"]["status"], "passed")
            env_ok = w01_ok["ut_verification"]["receipt"]["env_summary"]
            self.assertEqual(env_ok["effective_passed_tests_run"], 1)
            self.assertEqual(env_ok["expected_failures"], 1)
            self.assertEqual(env_ok["all_expected_failure_test_files"], [])

            comp_rec = w01_ok["compile_verification"]["receipt"]
            ut_rec = w01_ok["ut_verification"]["receipt"]
            base_w02 = review_change(
                change_id="P1B-W02-OK",
                source_commit=p_ok_base,
                patch_text=patch_ok,
                invoked_by="W01",
                test_receipts={"compile": comp_rec, "test": ut_rec},
            )
            self.assertEqual(base_w02["status"], "passed", base_w02)

            for tag, key, val in (
                ("all_xfail_nonempty", "all_expected_failure_test_files", ["test_mixed_ok.py"]),
                ("eff_zero", "effective_passed_tests_run", 0),
                ("eff_bool_true", "effective_passed_tests_run", True),
            ):
                tampered_ut = copy.deepcopy(ut_rec)
                tampered_ut["env_summary"][key] = val
                rep_bad = review_change(
                    change_id=f"P1B-W02-{tag}",
                    source_commit=p_ok_base,
                    patch_text=patch_ok,
                    invoked_by="W01",
                    test_receipts={"compile": comp_rec, "test": tampered_ut},
                )
                self.assertEqual(rep_bad["status"], "blocked", f"P1-B W02 tamper {tag} got {rep_bad}")


if __name__ == "__main__":
    unittest.main()
