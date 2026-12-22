#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Tests for P15: Round-7 audit remediation (native pytest UT, C99/param syntax, W02->W03/W05 gating)."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

UBBOT_ROOT = Path(__file__).resolve().parents[1]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.code_review import review_change
from engines.compile_runner import validate_c_syntax
from engines.delivery_preview import build_delivery_preview, compute_series_digest, validate_ut_receipt
from evals import linkage_runner
from evals.linkage_runner import run_end_to_end_linkage


def _init_mini_git_repo(repo_dir: Path) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    for cmd in (
        ["git", "init", "-q"],
        ["git", "config", "core.autocrlf", "false"],
        ["git", "config", "user.name", "Test Dev"],
        ["git", "config", "user.email", "dev@example.com"],
    ):
        subprocess.run(cmd, cwd=str(repo_dir), check=True)
    (repo_dir / ".gitignore").write_text("__pycache__/\n", encoding="utf-8", newline="\n")
    (repo_dir / "driver.c").write_text(
        "/* SPDX-License-Identifier: GPL-2.0 */\nint ub_init(void) { return 0; }\n",
        encoding="utf-8",
        newline="\n",
    )
    for cmd in (
        ["git", "add", "."],
        ["git", "commit", "-q", "-m", "initial commit"],
    ):
        subprocess.run(cmd, cwd=str(repo_dir), check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(repo_dir), text=True).strip()


def _make_patch(base_repo: Path, work_dir: Path, *, return_expr: str = "1", sig_replace: tuple[str, str] | None = None) -> tuple[str, str]:
    shutil.copytree(base_repo, work_dir)
    src = work_dir / "driver.c"
    text = src.read_text(encoding="utf-8").replace("return 0;", f"return {return_expr};")
    if sig_replace is not None:
        old_sig, new_sig = sig_replace
        text = text.replace(old_sig, new_sig)
    src.write_text(text, encoding="utf-8", newline="\n")
    msg = (
        "ub: ubase: update ub_init implementation\n\n"
        "Exercise Round-7 local linkage verification.\n\n"
        "Signed-off-by: Test Dev <dev@example.com>"
    )
    subprocess.run(["git", "-C", str(work_dir), "commit", "-q", "-am", msg], check=True)
    patch = subprocess.check_output(
        ["git", "-C", str(work_dir), "format-patch", "-1", "--stdout", "HEAD"],
        text=True,
    )
    tree = subprocess.check_output(["git", "-C", str(work_dir), "rev-parse", "HEAD^{tree}"], text=True).strip()
    return patch, tree


def _make_finish_patch(from_repo: Path, target_driver_c: Path, work_dir: Path) -> tuple[str, str]:
    shutil.copytree(from_repo, work_dir)
    shutil.copyfile(target_driver_c, work_dir / "driver.c")
    msg = (
        "ub: ubase: finalize ub_init update\n\n"
        "Restore target implementation in final split patch.\n\n"
        "Signed-off-by: Test Dev <dev@example.com>"
    )
    subprocess.run(["git", "-C", str(work_dir), "commit", "-q", "-am", msg], check=True)
    patch = subprocess.check_output(
        ["git", "-C", str(work_dir), "format-patch", "-1", "--stdout", "HEAD"],
        text=True,
    )
    tree = subprocess.check_output(["git", "-C", str(work_dir), "rev-parse", "HEAD^{tree}"], text=True).strip()
    return patch, tree


def _run_linkage(
    *,
    state_root: Path,
    change_id: str,
    base_repo_dir: Path,
    base_commit: str,
    patch_text: str,
    series_for_delivery: list[dict] | None = None,
    ut_command: list[str] | None = None,
    allow_tree_equivalent_split: bool = False,
    recheck_requested: bool = True,
    recheck_materials: dict | None = None,
) -> tuple[dict, dict]:
    res = run_end_to_end_linkage(
        state_root=state_root,
        project_name="kernel",
        change_id=change_id,
        base_repo_dir=base_repo_dir,
        base_commit=base_commit,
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
        patch_text=patch_text,
        series_for_delivery=series_for_delivery or [{"patch_id": "P1", "patch_text": patch_text, "depends_on": []}],
        source_repo="fork/kernel",
        source_branch="feat/r7",
        upstream_repo="openeuler/kernel",
        target_branch="OLK-6.6",
        pr_title="ub: ubase: update ub_init implementation",
        pr_purpose="Verify Round-7 remediation",
        recheck_requested=recheck_requested,
        recheck_materials=recheck_materials,
        allow_tree_equivalent_split=allow_tree_equivalent_split,
        ut_command=ut_command,
    )
    w01_files = list(state_root.rglob("W01_dev.attempt-*.json"))
    w01_doc = json.loads(w01_files[0].read_text(encoding="utf-8"))["receipt"] if w01_files else {}
    return res, w01_doc


class TestP15Round7Remediation(unittest.TestCase):
    def test_p0_1_native_pytest_ut_layouts_and_explicit_coverage_gates(self) -> None:
        """Covers inherited, autouse teardown, setup_function, ut_match, parameterized, explicit_mixed, explicit_pytest."""
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"

        def _setup_layout(work: Path, layout: str) -> tuple[Path, str]:
            root = work / layout / "base"
            _init_mini_git_repo(root)
            unit = root / "test_settings.py"
            unit.write_text(
                "import unittest\nfrom pathlib import Path\n"
                "class TestSettings(unittest.TestCase):\n"
                "    def test_value(self):\n"
                '        self.assertIn("return 1;", Path("driver.c").read_text())\n',
                encoding="utf-8",
                newline="\n",
            )
            if layout == "inherited":
                unit.write_text(
                    "from pathlib import Path\n"
                    "class BaseChecks:\n"
                    "    def test_business_value(self):\n"
                    "        assert 'return 1;' in Path('driver.c').read_text()\n"
                    "class TestChild(BaseChecks):\n"
                    "    def test_smoke(self):\n"
                    "        assert True\n",
                    encoding="utf-8",
                    newline="\n",
                )
            elif layout == "autouse":
                unit.write_text("def test_smoke():\n    assert True\n", encoding="utf-8", newline="\n")
                (root / "conftest.py").write_text(
                    "import pytest\nfrom pathlib import Path\n"
                    "@pytest.fixture(autouse=True)\n"
                    "def required_output():\n"
                    "    yield\n"
                    "    assert 'return 1;' in Path('driver.c').read_text()\n",
                    encoding="utf-8",
                    newline="\n",
                )
            elif layout == "setup":
                unit.write_text(
                    "from pathlib import Path\n"
                    "def setup_function():\n"
                    "    assert 'return 1;' in Path('driver.c').read_text()\n"
                    "def test_smoke():\n"
                    "    assert True\n",
                    encoding="utf-8",
                    newline="\n",
                )
            elif layout == "ut_match":
                unit.rename(root / "testDriver.py")
                (root / "test_smoke.py").write_text(
                    "import unittest\nclass Smoke(unittest.TestCase):\n    def test_ok(self): pass\n",
                    encoding="utf-8",
                    newline="\n",
                )
            elif layout == "parameterized":
                unit.write_text(
                    "import pytest\n"
                    '@pytest.mark.parametrize("n", [1, 2])\n'
                    "def test_positive(n):\n"
                    "    assert n > 0\n",
                    encoding="utf-8",
                    newline="\n",
                )
            elif layout in ("explicit_mixed", "explicit_pytest"):
                (root / "tests" / "unit").mkdir(parents=True)
                unit.rename(root / "tests" / "unit" / "test_settings.py")
                (root / "test_root.py").write_text(
                    "import unittest\nclass RootSmoke(unittest.TestCase):\n"
                    "    def test_constant(self): self.assertTrue(True)\n",
                    encoding="utf-8",
                    newline="\n",
                )
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", f"add {layout} fixture"], check=True)
            parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
            return root, parent

        with tempfile.TemporaryDirectory(prefix="ubbot-r7-pytest-") as td:
            work = Path(td)

            # 1. inherited: v1 passes with 2 collected items, v2 fails
            r_inh, p_inh = _setup_layout(work, "inherited")
            p1, _ = _make_patch(r_inh, work / "inherited" / "v1", return_expr="1")
            p2, _ = _make_patch(r_inh, work / "inherited" / "v2", return_expr="2")
            res1, w01_1 = _run_linkage(state_root=work / "inherited" / "s1", change_id="R7-INH-1", base_repo_dir=r_inh, base_commit=p_inh, patch_text=p1)
            self.assertTrue(res1["ok"], res1)
            self.assertTrue(res1["W05_executed"])
            self.assertEqual(w01_1["ut_verification"]["status"], "passed")
            self.assertEqual(w01_1["ut_verification"]["receipt"]["env_summary"]["collected_counts_by_file"].get("test_settings.py"), 2)

            res2, w01_2 = _run_linkage(state_root=work / "inherited" / "s2", change_id="R7-INH-2", base_repo_dir=r_inh, base_commit=p_inh, patch_text=p2)
            self.assertFalse(res2["ok"])
            self.assertFalse(res2["W05_executed"])
            self.assertEqual(w01_2["ut_verification"]["status"], "failed")

            # 2. autouse fixture teardown error on v2 -> fails, v1 -> passes
            r_auto, p_auto = _setup_layout(work, "autouse")
            pa1, _ = _make_patch(r_auto, work / "autouse" / "v1", return_expr="1")
            pa2, _ = _make_patch(r_auto, work / "autouse" / "v2", return_expr="2")
            res_a1, w01_a1 = _run_linkage(state_root=work / "autouse" / "s1", change_id="R7-AUTO-1", base_repo_dir=r_auto, base_commit=p_auto, patch_text=pa1)
            self.assertTrue(res_a1["ok"], res_a1)
            self.assertEqual(w01_a1["ut_verification"]["status"], "passed")

            res_a2, w01_a2 = _run_linkage(state_root=work / "autouse" / "s2", change_id="R7-AUTO-2", base_repo_dir=r_auto, base_commit=p_auto, patch_text=pa2)
            self.assertFalse(res_a2["ok"])
            self.assertFalse(res_a2["W05_executed"])
            self.assertEqual(w01_a2["ut_verification"]["status"], "failed")

            # 3. setup_function error on v2 -> fails, v1 -> passes
            r_set, p_set = _setup_layout(work, "setup")
            ps1, _ = _make_patch(r_set, work / "setup" / "v1", return_expr="1")
            ps2, _ = _make_patch(r_set, work / "setup" / "v2", return_expr="2")
            res_s1, w01_s1 = _run_linkage(state_root=work / "setup" / "s1", change_id="R7-SETUP-1", base_repo_dir=r_set, base_commit=p_set, patch_text=ps1)
            self.assertTrue(res_s1["ok"], res_s1)
            self.assertEqual(w01_s1["ut_verification"]["status"], "passed")

            res_s2, w01_s2 = _run_linkage(state_root=work / "setup" / "s2", change_id="R7-SETUP-2", base_repo_dir=r_set, base_commit=p_set, patch_text=ps2)
            self.assertFalse(res_s2["ok"])
            self.assertFalse(res_s2["W05_executed"])
            self.assertEqual(w01_s2["ut_verification"]["status"], "failed")

            # 4. ut_match (`testDriver.py` + `test_smoke.py`): both discovered, v2 fails
            r_utm, p_utm = _setup_layout(work, "ut_match")
            pu2, _ = _make_patch(r_utm, work / "ut_match" / "v2", return_expr="2")
            res_utm, w01_utm = _run_linkage(state_root=work / "ut_match" / "s2", change_id="R7-UTM-2", base_repo_dir=r_utm, base_commit=p_utm, patch_text=pu2)
            self.assertFalse(res_utm["ok"])
            self.assertFalse(res_utm["W05_executed"])
            self.assertEqual(w01_utm["ut_verification"]["status"], "failed")
            self.assertEqual(
                w01_utm["ut_verification"]["receipt"]["env_summary"]["discovered_test_files"],
                ["testDriver.py", "test_smoke.py"],
            )

            # 5. parameterized: v1 passes with 2 collected items
            r_par, p_par = _setup_layout(work, "parameterized")
            pp1, _ = _make_patch(r_par, work / "parameterized" / "v1", return_expr="1")
            res_par, w01_par = _run_linkage(state_root=work / "parameterized" / "s1", change_id="R7-PAR-1", base_repo_dir=r_par, base_commit=p_par, patch_text=pp1)
            self.assertTrue(res_par["ok"], res_par)
            self.assertTrue(res_par["W05_executed"])
            self.assertEqual(w01_par["ut_verification"]["status"], "passed")
            self.assertEqual(w01_par["ut_verification"]["receipt"]["env_summary"]["collected_counts_by_file"].get("test_settings.py"), 2)

            # 6. explicit_mixed (`unittest discover -v` misses nested `tests/unit/test_settings.py`): blocked on BOTH v1 and v2
            r_em, p_em = _setup_layout(work, "explicit_mixed")
            pem1, _ = _make_patch(r_em, work / "explicit_mixed" / "v1", return_expr="1")
            pem2, _ = _make_patch(r_em, work / "explicit_mixed" / "v2", return_expr="2")
            ut_cmd_mixed = [sys.executable, "-B", "-m", "unittest", "discover", "-v"]
            for tag, ptxt in (("v1", pem1), ("v2", pem2)):
                res_em, w01_em = _run_linkage(
                    state_root=work / "explicit_mixed" / f"s-{tag}",
                    change_id=f"R7-EXMIX-{tag}",
                    base_repo_dir=r_em,
                    base_commit=p_em,
                    patch_text=ptxt,
                    ut_command=ut_cmd_mixed,
                )
                self.assertFalse(res_em["ok"], f"explicit_mixed {tag} should fail partial coverage: {res_em}")
                self.assertFalse(res_em["W05_executed"])
                self.assertEqual(w01_em["ut_verification"]["status"], "failed")
                ut_rec = w01_em["ut_verification"]["receipt"]
                self.assertEqual(ut_rec["verification_kind"], "project_ut_command_partial_or_failed")
                self.assertTrue(ut_rec["env_summary"]["partial_coverage_detected"])
                self.assertIn("tests/unit/test_settings.py", ut_rec["env_summary"]["unexecuted_test_files"])

            # 7. explicit_pytest (`pytest -p no:cacheprovider -q`): v1 passes, v2 blocked
            r_ep, p_ep = _setup_layout(work, "explicit_pytest")
            pep1, _ = _make_patch(r_ep, work / "explicit_pytest" / "v1", return_expr="1")
            pep2, _ = _make_patch(r_ep, work / "explicit_pytest" / "v2", return_expr="2")
            ut_cmd_pytest = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q"]
            res_ep1, w01_ep1 = _run_linkage(
                state_root=work / "explicit_pytest" / "s1",
                change_id="R7-EXPY-1",
                base_repo_dir=r_ep,
                base_commit=p_ep,
                patch_text=pep1,
                ut_command=ut_cmd_pytest,
            )
            self.assertTrue(res_ep1["ok"], res_ep1)
            self.assertTrue(res_ep1["W05_executed"])
            self.assertEqual(w01_ep1["ut_verification"]["status"], "passed")

            res_ep2, w01_ep2 = _run_linkage(
                state_root=work / "explicit_pytest" / "s2",
                change_id="R7-EXPY-2",
                base_repo_dir=r_ep,
                base_commit=p_ep,
                patch_text=pep2,
                ut_command=ut_cmd_pytest,
            )
            self.assertFalse(res_ep2["ok"])
            self.assertFalse(res_ep2["W05_executed"])
            self.assertEqual(w01_ep2["ut_verification"]["status"], "failed")

    def test_named_receipt_passes_w01_w05_while_cross_purpose_swap_blocks(self) -> None:
        """`test_compile_verification.py` must pass W01-W05 while direct compile/UT receipt swaps remain blocked."""
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        with tempfile.TemporaryDirectory(prefix="ubbot-r7-named-") as td:
            work = Path(td)
            repo = work / "base"
            _init_mini_git_repo(repo)
            (repo / "test_compile_verification.py").write_text(
                "import unittest\nfrom pathlib import Path\n"
                "class TestCompileVerification(unittest.TestCase):\n"
                "    def test_value(self):\n"
                '        self.assertIn("return 1;", Path("driver.c").read_text())\n',
                encoding="utf-8",
                newline="\n",
            )
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "add test_compile_verification.py"], check=True)
            parent = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

            patch_1, tree_1 = _make_patch(repo, work / "v1", return_expr="1")
            res, w01 = _run_linkage(
                state_root=work / "state",
                change_id="R7-NAMED-1",
                base_repo_dir=repo,
                base_commit=parent,
                patch_text=patch_1,
            )
            self.assertTrue(res["ok"], res)
            self.assertTrue(res["W05_executed"])
            self.assertEqual(res["stages"]["W01"]["status"], "passed")
            self.assertEqual(res["stages"]["W02"]["status"], "passed")
            self.assertEqual(res["stages"]["W03"]["status"], "passed")
            self.assertEqual(res["stages"]["W05"]["status"], "passed")
            self.assertEqual(
                w01["ut_verification"]["receipt"]["env_summary"]["discovered_test_files"],
                ["test_compile_verification.py"],
            )

            comp_rec = w01["compile_verification"]["receipt"]
            ut_rec = w01["ut_verification"]["receipt"]

            # Direct W02: aligned passes; swapped & duplicate_compile still block
            aligned_w02 = review_change(
                change_id="R7-W02-ALIGNED",
                source_commit=parent,
                patch_text=patch_1,
                invoked_by="W01",
                test_receipts={"compile": comp_rec, "test": ut_rec},
            )
            self.assertEqual(aligned_w02["status"], "passed", aligned_w02)

            for tag, c_arg, u_arg in (
                ("swapped", ut_rec, comp_rec),
                ("duplicate_compile", comp_rec, comp_rec),
            ):
                bad_w02 = review_change(
                    change_id=f"R7-W02-{tag}",
                    source_commit=parent,
                    patch_text=patch_1,
                    invoked_by="W01",
                    test_receipts={"compile": c_arg, "test": u_arg},
                )
                self.assertEqual(bad_w02["status"], "blocked", f"Direct W02 {tag} should block: {bad_w02}")

            # Direct W02: Round-7 partial-coverage / unexecuted UT receipt tamper vectors must block
            for tag, mutate in (
                ("unexecuted", lambda r: r["env_summary"].update(unexecuted_test_files=["test_compile_verification.py"])),
                ("partial_cov", lambda r: r["env_summary"].update(partial_coverage_detected=True)),
                ("native_fail", lambda r: r["env_summary"].update(native_verification_passed=False)),
                ("fail_counts", lambda r: r["env_summary"].update(failure_or_error_counts_by_file={"test_compile_verification.py": 1})),
                ("bad_ver_kind", lambda r: r.update(verification_kind="project_ut_command_partial_or_failed")),
            ):
                tampered_ut = copy.deepcopy(ut_rec)
                mutate(tampered_ut)
                bad_w02 = review_change(
                    change_id=f"R7-W02-TAMP-{tag}",
                    source_commit=parent,
                    patch_text=patch_1,
                    invoked_by="W01",
                    test_receipts={"compile": comp_rec, "test": tampered_ut},
                )
                self.assertEqual(bad_w02["status"], "blocked", f"Direct W02 UT tamper {tag} should block: {bad_w02}")

            # Direct W05: genuine compile receipt passes; substituting UT receipt as compile_receipt blocks
            shared = dict(
                base_repo_dir=repo,
                base_commit=parent,
                source_repo="fork/kernel",
                source_branch="feat/r7",
                upstream_repo="openeuler/kernel",
                target_branch="OLK-6.6",
                pr_title="ub: ubase: update ub_init implementation",
                pr_purpose="Verify direct W05 receipt check",
                series=[{"patch_id": "P1", "patch_text": patch_1, "depends_on": []}],
                expected_reviewed_tree=tree_1,
                expected_series_digest=compute_series_digest(parent, [patch_1]),
            )
            ok_w05 = build_delivery_preview(change_id="R7-W05-OK", compile_receipt=comp_rec, **shared)
            self.assertEqual(ok_w05["status"], "passed", ok_w05)
            bad_w05 = build_delivery_preview(change_id="R7-W05-UT-SWAP", compile_receipt=ut_rec, **shared)
            self.assertEqual(bad_w05["status"], "failed", bad_w05)

    def test_w02_and_w03_failure_propagation_blocks_w05_execution(self) -> None:
        """W02 blocked/failed skips W03+W05 (`W05_executed=False`); W03 failed skips W05 (`W05_executed=False`)."""
        with tempfile.TemporaryDirectory(prefix="ubbot-r7-prop-") as td:
            work = Path(td)
            repo = work / "base"
            parent = _init_mini_git_repo(repo)
            patch_1, _ = _make_patch(repo, work / "v1", return_expr="1")

            # 1. W02 returns blocked -> blocked_w02_review_failed, W05_executed=False, W03/W05 not executed
            with mock.patch.object(
                linkage_runner,
                "review_change",
                return_value={"status": "blocked", "reason": "synthetic_w02_blocked", "findings": [], "metadata": {}},
            ):
                res_w02, _ = _run_linkage(
                    state_root=work / "state-w02",
                    change_id="R7-PROP-W02",
                    base_repo_dir=repo,
                    base_commit=parent,
                    patch_text=patch_1,
                )
            self.assertFalse(res_w02["ok"])
            self.assertFalse(res_w02["W05_executed"])
            self.assertEqual(res_w02["overall_status"], "blocked_w02_review_failed")
            self.assertEqual(res_w02["stages"]["W02"]["status"], "blocked")
            self.assertNotIn("W03", res_w02["stages"])
            self.assertNotIn("W05", res_w02["stages"])

            # 2. W03 fails (unverified isolated recheck) -> blocked_w03_recheck_failed, W05_executed=False, W05 skipped
            with mock.patch.object(
                linkage_runner,
                "run_isolated_recheck_process",
                return_value={
                    "execution_mode": "independent_recheck",
                    "independent_session": False,
                    "session_receipt_verified": False,
                    "session_receipt": {"worker_pid": 0, "read_materials_sha256": {}},
                    "verdicts": [{"finding_id": "F-LINK-1", "evidence_complete": False}],
                },
            ):
                res_w03, _ = _run_linkage(
                    state_root=work / "state-w03",
                    change_id="R7-PROP-W03",
                    base_repo_dir=repo,
                    base_commit=parent,
                    patch_text=patch_1,
                )
            self.assertFalse(res_w03["ok"])
            self.assertFalse(res_w03["W05_executed"])
            self.assertEqual(res_w03["overall_status"], "blocked_w03_recheck_failed")
            self.assertEqual(res_w03["stages"]["W03"]["status"], "failed")
            self.assertNotIn("W05", res_w03["stages"])

    def test_c_syntax_param_list_validation_single_and_split_linkage(self) -> None:
        """Missing comma (`int n int m`) rejected in checker + single/split linkage; C99 `[static 4]` accepted."""
        # Direct checker checks
        self.assertTrue(bool(validate_c_syntax("int ub_init(int n int m) { return 1; }\n", "driver.c")))
        self.assertTrue(bool(validate_c_syntax("int ub_init(struct s a struct s b) { return 1; }\n", "driver.c")))
        self.assertEqual(validate_c_syntax("int ub_init(int n, int m) { return 1; }\n", "driver.c"), [])
        self.assertEqual(validate_c_syntax("int ub_init(int a[static 4]) { return 1; }\n", "driver.c"), [])
        self.assertEqual(
            validate_c_syntax("int ub_init(int a[const restrict static 4], int (*cb)(int x, int y)) { return 1; }\n", "driver.c"),
            [],
        )

        with tempfile.TemporaryDirectory(prefix="ubbot-r7-csyn-") as td:
            work = Path(td)
            repo = work / "base"
            parent = _init_mini_git_repo(repo)

            good_patch, good_tree = _make_patch(repo, work / "good", return_expr="1")
            c99_patch, _ = _make_patch(
                repo,
                work / "c99-static",
                return_expr="1",
                sig_replace=("ub_init(void)", "ub_init(int a[static 4])"),
            )
            bad_param_patch, _ = _make_patch(
                repo,
                work / "bad-param",
                return_expr="1",
                sig_replace=("ub_init(void)", "ub_init(int n int m)"),
            )

            # 1. Single patch with missing comma -> blocked
            res_bad, w01_bad = _run_linkage(
                state_root=work / "s-bad-single",
                change_id="R7-CSYN-BAD",
                base_repo_dir=repo,
                base_commit=parent,
                patch_text=bad_param_patch,
            )
            self.assertFalse(res_bad["ok"])
            self.assertFalse(res_bad["W05_executed"])
            self.assertEqual(w01_bad["compile_verification"]["status"], "failed")

            # 2. Single patch with C99 `[static 4]` array parameter qualifier -> passes W01-W05
            res_c99, w01_c99 = _run_linkage(
                state_root=work / "s-c99-single",
                change_id="R7-CSYN-C99",
                base_repo_dir=repo,
                base_commit=parent,
                patch_text=c99_patch,
            )
            self.assertTrue(res_c99["ok"], res_c99)
            self.assertTrue(res_c99["W05_executed"])
            self.assertEqual(w01_c99["compile_verification"]["status"], "passed")

            # 3. Split series whose intermediate patch P1 introduces `int ub_init(int n int m)` -> blocked even when final tree == good_tree
            finish_patch, final_tree = _make_finish_patch(work / "bad-param", work / "good" / "driver.c", work / "bad-split-end")
            self.assertEqual(final_tree, good_tree)
            split_series = [
                {"patch_id": "P1", "patch_text": bad_param_patch, "depends_on": []},
                {"patch_id": "P2", "patch_text": finish_patch, "depends_on": ["P1"]},
            ]
            res_split, _ = _run_linkage(
                state_root=work / "s-bad-split",
                change_id="R7-CSYN-SPLIT",
                base_repo_dir=repo,
                base_commit=parent,
                patch_text=good_patch,
                series_for_delivery=split_series,
                allow_tree_equivalent_split=True,
            )
            self.assertFalse(res_split["ok"], res_split)
            self.assertFalse(res_split["W05_executed"])

    def test_p0_1_blocks_pytest_config_addopts_and_conftest_deselection(self) -> None:
        """[P0-1] pytest.ini/pyproject.toml/setup.cfg/tox.ini addopts and conftest deselection cannot mask failures."""
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        test_src = (
            "from pathlib import Path\n"
            "def test_smoke():\n"
            "    assert True\n"
            "def test_business():\n"
            "    assert 'return 1;' in Path('driver.c').read_text()\n"
        )
        cfg_specs = (
            ("pytest_ini", "pytest.ini", "[pytest]\naddopts = -k smoke\n"),
            ("pyproject", "pyproject.toml", '[tool.pytest.ini_options]\naddopts = "-k smoke"\n'),
            ("setup_cfg", "setup.cfg", "[tool:pytest]\naddopts = -k smoke\n"),
            ("tox_ini", "tox.ini", "[pytest]\naddopts = -k smoke\n"),
        )
        with tempfile.TemporaryDirectory(prefix="ubbot-r7-p01-cfg-") as td:
            work = Path(td)
            valid_ut_rec = None
            valid_comp_rec = None
            valid_parent = None
            valid_patch = None
            for tag, cfg_name, cfg_body in cfg_specs:
                repo = work / tag / "base"
                _init_mini_git_repo(repo)
                (repo / cfg_name).write_text(cfg_body, encoding="utf-8", newline="\n")
                (repo / "test_smoke_and_business.py").write_text(test_src, encoding="utf-8", newline="\n")
                subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
                subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", f"add {cfg_name}"], check=True)
                parent = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

                bad_patch, _ = _make_patch(repo, work / tag / "v2", return_expr="2")
                res_bad, w01_bad = _run_linkage(
                    state_root=work / tag / "state-bad",
                    change_id=f"R7-P01-{tag}-BAD",
                    base_repo_dir=repo,
                    base_commit=parent,
                    patch_text=bad_patch,
                )
                self.assertFalse(res_bad["ok"], f"{tag} bad unexpectedly passed: {res_bad}")
                self.assertFalse(res_bad["W05_executed"])
                self.assertEqual(res_bad["stages"]["W01"]["ut_status"], "failed")
                self.assertEqual(w01_bad["ut_verification"]["status"], "failed")
                env_bad = w01_bad["ut_verification"]["receipt"]["env_summary"]
                self.assertEqual(env_bad["collected_counts_by_file"].get("test_smoke_and_business.py"), 2)
                self.assertEqual(env_bad["executed_counts_by_file"].get("test_smoke_and_business.py"), 2)
                self.assertEqual(env_bad["total_tests_run"], 2)
                self.assertEqual(env_bad["failures"], 1)
                self.assertEqual(env_bad["deselected_tests"], 0)

                if tag in ("pytest_ini", "pyproject"):
                    good_patch, _ = _make_patch(repo, work / tag / "v1", return_expr="1")
                    res_ok, w01_ok = _run_linkage(
                        state_root=work / tag / "state-ok",
                        change_id=f"R7-P01-{tag}-OK",
                        base_repo_dir=repo,
                        base_commit=parent,
                        patch_text=good_patch,
                    )
                    self.assertTrue(res_ok["ok"], f"{tag} good failed: {res_ok}")
                    self.assertTrue(res_ok["W05_executed"])
                    self.assertEqual(w01_ok["ut_verification"]["status"], "passed")
                    env_ok = w01_ok["ut_verification"]["receipt"]["env_summary"]
                    self.assertEqual(env_ok["collected_counts_by_file"].get("test_smoke_and_business.py"), 2)
                    self.assertEqual(env_ok["executed_counts_by_file"].get("test_smoke_and_business.py"), 2)
                    self.assertEqual(env_ok["deselected_tests"], 0)
                    if valid_ut_rec is None:
                        valid_ut_rec = copy.deepcopy(w01_ok["ut_verification"]["receipt"])
                        valid_comp_rec = copy.deepcopy(w01_ok["compile_verification"]["receipt"])
                        valid_parent = parent
                        valid_patch = good_patch

            # conftest.py deselection (both explicit pytest_deselected hook and silent items[:] drop) must block
            conftest_variants = (
                (
                    "conftest_deselected",
                    "def pytest_collection_modifyitems(session, config, items):\n"
                    "    kept = [i for i in items if 'smoke' in i.name]\n"
                    "    desel = [i for i in items if 'smoke' not in i.name]\n"
                    "    if desel:\n"
                    "        config.hook.pytest_deselected(items=desel)\n"
                    "    items[:] = kept\n",
                    1,
                ),
                (
                    "conftest_silent_drop",
                    "def pytest_collection_modifyitems(session, config, items):\n"
                    "    items[:] = [i for i in items if 'smoke' in i.name]\n",
                    0,
                ),
            )
            for tag, conftest_src, exp_desel in conftest_variants:
                repo = work / tag / "base"
                _init_mini_git_repo(repo)
                (repo / "test_smoke_and_business.py").write_text(test_src, encoding="utf-8", newline="\n")
                (repo / "conftest.py").write_text(conftest_src, encoding="utf-8", newline="\n")
                subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
                subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", f"add {tag}"], check=True)
                parent = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
                good_patch, _ = _make_patch(repo, work / tag / "v1", return_expr="1")
                res_cf, w01_cf = _run_linkage(
                    state_root=work / tag / "state",
                    change_id=f"R7-P01-{tag}",
                    base_repo_dir=repo,
                    base_commit=parent,
                    patch_text=good_patch,
                )
                self.assertFalse(res_cf["ok"], f"{tag} should fail deselection: {res_cf}")
                self.assertFalse(res_cf["W05_executed"])
                self.assertEqual(res_cf["stages"]["W01"]["ut_status"], "failed")
                self.assertEqual(w01_cf["ut_verification"]["status"], "failed")
                env_cf = w01_cf["ut_verification"]["receipt"]["env_summary"]
                self.assertEqual(env_cf["collected_counts_by_file"].get("test_smoke_and_business.py"), 2)
                self.assertEqual(env_cf["executed_counts_by_file"].get("test_smoke_and_business.py"), 1)
                self.assertEqual(env_cf["deselected_tests"], exp_desel)

            # Direct validate_ut_receipt + W02 checks for deselected / collected!=executed tampering
            assert valid_ut_rec is not None and valid_comp_rec is not None and valid_parent is not None and valid_patch is not None
            for t_tag, mutate in (
                ("deselected_nonzero", lambda r: r["env_summary"].update(deselected_tests=1)),
                ("deselected_bool", lambda r: r["env_summary"].update(deselected_tests=True)),
                ("total_ne_collected", lambda r: r["env_summary"].update(collected_test_count=3)),
                ("exec_ne_coll_by_file", lambda r: r["env_summary"].update(collected_counts_by_file={"test_smoke_and_business.py": 3})),
            ):
                tampered = copy.deepcopy(valid_ut_rec)
                mutate(tampered)
                st, errs, _ = validate_ut_receipt(
                    tampered,
                    expected_base_commit=valid_parent,
                    expected_target_tree=valid_comp_rec["target_tree"],
                    expected_series_digest=valid_comp_rec["series_digest"],
                    expected_patch_digest=valid_comp_rec["patch_digest"],
                )
                self.assertEqual(st, "invalid", f"{t_tag} unexpectedly valid: {errs}")
                bad_w02 = review_change(
                    change_id=f"R7-P01-W02-{t_tag}",
                    source_commit=valid_parent,
                    patch_text=valid_patch,
                    invoked_by="W01",
                    test_receipts={"compile": valid_comp_rec, "test": tampered},
                )
                self.assertEqual(bad_w02["status"], "blocked", f"{t_tag} W02 not blocked: {bad_w02}")

    def test_p0_2_strict_ut_receipt_allowlists_block_disguised_compile_receipts(self) -> None:
        """[P0-2] Disguised compile receipts with ut_verification/mode=unit_test are rejected while test_compile_verification.py passes."""
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        with tempfile.TemporaryDirectory(prefix="ubbot-r7-p02-") as td:
            work = Path(td)
            repo = work / "base"
            _init_mini_git_repo(repo)
            (repo / "test_compile_verification.py").write_text(
                "import unittest\nfrom pathlib import Path\n"
                "class TestCompileVerification(unittest.TestCase):\n"
                "    def test_value(self):\n"
                '        self.assertIn("return 1;", Path("driver.c").read_text())\n',
                encoding="utf-8",
                newline="\n",
            )
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "add test_compile_verification.py"], check=True)
            parent = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

            patch_1, tree_1 = _make_patch(repo, work / "v1", return_expr="1")
            res_ok, w01_ok = _run_linkage(
                state_root=work / "state-ok",
                change_id="R7-P02-OK",
                base_repo_dir=repo,
                base_commit=parent,
                patch_text=patch_1,
            )
            self.assertTrue(res_ok["ok"], res_ok)
            self.assertTrue(res_ok["W05_executed"])

            comp_rec = w01_ok["compile_verification"]["receipt"]
            ut_rec = w01_ok["ut_verification"]["receipt"]
            series_digest = compute_series_digest(parent, [patch_1])

            # Legitimate test_compile_verification.py UT receipt must pass validate_ut_receipt & W02
            ok_state, ok_errs, _ = validate_ut_receipt(
                ut_rec,
                expected_base_commit=parent,
                expected_target_tree=tree_1,
                expected_series_digest=series_digest,
                expected_patch_digest=comp_rec["patch_digest"],
            )
            self.assertEqual(ok_state, "passed", ok_errs)

            shared_w05 = dict(
                base_repo_dir=repo,
                base_commit=parent,
                source_repo="fork/kernel",
                source_branch="feat/r7",
                upstream_repo="openeuler/kernel",
                target_branch="OLK-6.6",
                pr_title="ub: ubase: update ub_init implementation",
                pr_purpose="Verify P0-2 receipt allowlists",
                series=[{"patch_id": "P1", "patch_text": patch_1, "depends_on": []}],
                expected_reviewed_tree=tree_1,
                expected_series_digest=series_digest,
            )

            # Disguised compile receipts (both full env_summary and minimal env_summary={"cwd": "."})
            for env_tag, env_val in (
                ("full_env", copy.deepcopy(ut_rec["env_summary"])),
                ("minimal_env", {"cwd": "."}),
            ):
                disguised = {
                    "receipt_kind": "ut_verification",
                    "mode": "unit_test",
                    "verification_kind": "c_syntax_and_git_apply_check",
                    "command": "python -B -c check_c_and_apply",
                    "stdout_tail": "test_compile_verification.py ... ok",
                    "exit_code": 0,
                    "base_commit": parent,
                    "target_tree": tree_1,
                    "patch_digest": comp_rec["patch_digest"],
                    "series_digest": series_digest,
                    "project_ut_executed": True,
                    "env_summary": env_val,
                }
                st, errs, _ = validate_ut_receipt(
                    disguised,
                    expected_base_commit=parent,
                    expected_target_tree=tree_1,
                    expected_series_digest=series_digest,
                    expected_patch_digest=comp_rec["patch_digest"],
                )
                self.assertEqual(st, "invalid", f"{env_tag} unexpectedly accepted: {errs}")
                bad_w02 = review_change(
                    change_id=f"R7-P02-W02-{env_tag}",
                    source_commit=parent,
                    patch_text=patch_1,
                    invoked_by="W01",
                    test_receipts={"compile": comp_rec, "test": disguised},
                )
                self.assertEqual(bad_w02["status"], "blocked", f"{env_tag} W02 not blocked: {bad_w02}")
                bad_w05 = build_delivery_preview(
                    change_id=f"R7-P02-W05-{env_tag}",
                    compile_receipt=disguised,
                    **shared_w05,
                )
                self.assertEqual(bad_w05["status"], "failed", f"{env_tag} W05 not failed: {bad_w05}")

            # Additional allowlist rejection probes on validate_ut_receipt
            negative_mutations = (
                ("missing_mode", lambda r: r.pop("mode", None)),
                ("none_mode", lambda r: r.update(mode=None)),
                ("empty_mode", lambda r: r.update(mode="")),
                ("bad_mode_c_syntax", lambda r: r.update(mode="c_syntax")),
                ("missing_vk", lambda r: r.pop("verification_kind", None)),
                ("none_vk", lambda r: r.update(verification_kind=None)),
                ("empty_vk", lambda r: r.update(verification_kind="")),
                ("unknown_vk_compile_ok", lambda r: r.update(verification_kind="compile_ok")),
                ("native_vk_empty_env", lambda r: r.update(verification_kind="project_ut_pytest_executed", env_summary={"cwd": "."})),
                ("cmd_vk_compile_marker", lambda r: r.update(verification_kind="project_ut_command_executed", command="python -B -c check_c_and_apply")),
            )
            for tag, mut in negative_mutations:
                bad = copy.deepcopy(ut_rec)
                mut(bad)
                st, _, _ = validate_ut_receipt(
                    bad,
                    expected_base_commit=parent,
                    expected_target_tree=tree_1,
                    expected_series_digest=series_digest,
                    expected_patch_digest=comp_rec["patch_digest"],
                )
                self.assertEqual(st, "invalid", f"mutation {tag} should be invalid")

            # Pending receipt must also carry valid mode
            pending_ok = {
                "receipt_kind": "ut_verification",
                "mode": "unit_test",
                "verification_kind": "project_ut_not_discovered_pending",
                "project_ut_executed": False,
                "exit_code": None,
                "base_commit": parent,
                "target_tree": tree_1,
                "patch_digest": comp_rec["patch_digest"],
                "series_digest": series_digest,
            }
            st_p_ok, errs_p_ok, _ = validate_ut_receipt(
                pending_ok,
                expected_base_commit=parent,
                expected_target_tree=tree_1,
                expected_series_digest=series_digest,
                expected_patch_digest=comp_rec["patch_digest"],
            )
            self.assertEqual(st_p_ok, "not_run", errs_p_ok)
            pending_no_mode = dict(pending_ok)
            pending_no_mode.pop("mode")
            st_p_bad, _, _ = validate_ut_receipt(
                pending_no_mode,
                expected_base_commit=parent,
                expected_target_tree=tree_1,
                expected_series_digest=series_digest,
                expected_patch_digest=comp_rec["patch_digest"],
            )
            self.assertEqual(st_p_bad, "invalid")

    def test_pass3_grouped_declarator_c_syntax_validation(self) -> None:
        """[Pass-2 P1] validate_c_syntax strictly validates grouped declarators (nested fptr params, typedefs, struct members)."""
        invalid_cases = (
            ("fptr_ret_inner_missing_comma", "int (*get_cb_in(int a int b))(int x, int y);\n"),
            ("fptr_ret_outer_missing_comma", "int (*get_cb(int a))(int x int y);\n"),
            ("fptr_nested_missing_comma", "int (*(*get_cb2(int a int b))(int c))(int x, int y);\n"),
            ("typedef_missing_comma", "typedef int (*cb_t)(int x int y);\n"),
            ("fptr_var_missing_comma", "static int (*const cb_p)(int x int y);\n"),
            ("struct_member_fptr_missing_comma", "struct ops_probe { int (*fn)(int x int y); };\n"),
            ("struct_member_fptr_ret_inner", "struct ops_probe { int (*(*fn)(int a int b))(int x); };\n"),
        )
        for tag, src in invalid_cases:
            errs = validate_c_syntax(src, f"{tag}.c")
            self.assertTrue(bool(errs), f"{tag} should fail validate_c_syntax")

        valid_src = (
            "typedef int (*cb_t)(int x, int y);\n"
            "static int (*const cb_p)(int x, int y) = 0;\n"
            "int (*get_cb(int a))(int x, int y);\n"
            "int (*(*get_cb2(int a, int b))(int c))(int x, int y);\n"
            "void (*signal_like(int sig, void (*func)(int)))(int);\n"
            "struct ops_probe { int (*fn)(int x, void *ctx); int (*arr[4])(int a); };\n"
            "static int c99_ok(int a[const restrict static 8], int b[static 4], int c[*]);\n"
        )
        self.assertEqual(validate_c_syntax(valid_src, "valid_grouped.c"), [])


if __name__ == "__main__":
    unittest.main()
