#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Tests for P16: Round-8 audit remediation (P0-1 project-declared tests & load_tests, P1-01 quiet pytest, P1-02 receipt_dir & unicode paths)."""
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

UBBOT_ROOT = Path(__file__).resolve().parents[1]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.code_review import review_change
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


def _make_patch(base_repo: Path, work_dir: Path, return_value: int) -> tuple[str, str]:
    shutil.copytree(base_repo, work_dir)
    src = work_dir / "driver.c"
    text = src.read_text(encoding="utf-8").replace("return 0;", f"return {return_value};")
    src.write_text(text, encoding="utf-8", newline="\n")
    msg = (
        "ub: ubase: update ub_init return value\n\n"
        "Exercise Round-8 local linkage verification.\n\n"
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
    ut_command: list[str] | None = None,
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
        series_for_delivery=[{"patch_id": "P1", "patch_text": patch_text, "depends_on": []}],
        source_repo="fork/kernel",
        source_branch="feat/r8",
        upstream_repo="openeuler/kernel",
        target_branch="OLK-6.6",
        pr_title="ub: ubase: update ub_init return value",
        pr_purpose="Verify Round-8 remediation",
        recheck_requested=True,
        ut_command=ut_command,
    )
    w01_files = list(state_root.rglob("W01_dev.attempt-*.json"))
    w01_doc = json.loads(w01_files[0].read_text(encoding="utf-8"))["receipt"] if w01_files else {}
    return res, w01_doc


class TestP16Round8Remediation(unittest.TestCase):
    def _build_layout_repo(self, base_dir: Path, variant: str) -> tuple[Path, str, list[str]]:
        root = base_dir / variant / "ut-base"
        _init_mini_git_repo(root)
        smoke = "from pathlib import Path\ndef test_smoke():\n    assert True\n"
        business = "def test_value():\n    assert 'return 1;' in Path('driver.c').read_text()\n"
        native = ["pytest", "-p", "no:cacheprovider", "-q", "--tb=short"]

        if variant == "function_pattern":
            (root / "pytest.ini").write_text("[pytest]\npython_functions = test_* check_*\n", encoding="utf-8", newline="\n")
            business = business.replace("test_value", "check_value")
        elif variant == "class_pattern":
            (root / "pytest.ini").write_text("[pytest]\npython_classes = Test* Spec*\n", encoding="utf-8", newline="\n")
            business = (
                "class SpecContract:\n"
                "    def test_value(self):\n"
                "        assert 'return 1;' in Path('driver.c').read_text()\n"
            )
        elif variant == "file_pattern":
            (root / "pytest.ini").write_text("[pytest]\npython_files = test_*.py spec_*.py\n", encoding="utf-8", newline="\n")
            (root / "spec_driver.py").write_text("from pathlib import Path\n" + business, encoding="utf-8", newline="\n")
            business = ""
        elif variant == "suite_hook":
            smoke = (
                "import unittest\nfrom pathlib import Path\n"
                "class Smoke(unittest.TestCase):\n"
                "    def test_ok(self): pass\n"
            )
            business = (
                business.replace("test_value", "check_value")
                + "def load_tests(loader, tests, pattern):\n"
                + "    tests.addTest(unittest.FunctionTestCase(check_value))\n"
                + "    return tests\n"
            )
            native = ["unittest", "discover", "-v"]
        elif variant == "default_pair":
            pass
        else:
            raise ValueError(f"Unknown variant: {variant}")

        (root / "test_settings.py").write_text(smoke + business, encoding="utf-8", newline="\n")
        subprocess.run(["git", "-C", str(root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", f"fixture {variant}"], check=True)
        parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
        return root, parent, native

    def test_p0_1_all_five_project_declared_layouts_auto_and_direct_w02(self) -> None:
        """[P0-1] All 5 layouts collect=2 & execute=2 on good patch (pass W01-W05 & W02) and block bad patch in W01."""
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        with tempfile.TemporaryDirectory(prefix="ubbot-r8-p01-auto-") as td:
            work = Path(td)
            for variant in ("default_pair", "function_pattern", "class_pattern", "file_pattern", "suite_hook"):
                root, parent, _ = self._build_layout_repo(work, variant)
                good_patch, _ = _make_patch(root, work / variant / "v1", 1)
                bad_patch, _ = _make_patch(root, work / variant / "v2", 2)

                res_ok, w01_ok = _run_linkage(
                    state_root=work / variant / "state-good",
                    change_id=f"R8-{variant}-OK",
                    base_repo_dir=root,
                    base_commit=parent,
                    patch_text=good_patch,
                )
                self.assertTrue(res_ok["ok"], f"{variant} good failed: {res_ok}")
                self.assertTrue(res_ok["W05_executed"], f"{variant} W05 not executed")
                self.assertEqual(w01_ok["ut_verification"]["status"], "passed")
                env_ok = w01_ok["ut_verification"]["receipt"]["env_summary"]
                self.assertEqual(sum(env_ok["collected_counts_by_file"].values()), 2, f"{variant}: {env_ok}")
                self.assertEqual(sum(env_ok["executed_counts_by_file"].values()), 2, f"{variant}: {env_ok}")
                self.assertEqual(env_ok["collected_test_count"], 2)
                self.assertEqual(env_ok["total_tests_run"], 2)
                self.assertEqual(len(env_ok["planned_test_ids"]), 2)
                self.assertEqual(set(env_ok["planned_test_ids"]), set(env_ok["executed_test_ids"]))
                self.assertEqual(env_ok["unexecuted_test_ids"], [])
                self.assertEqual(env_ok["failed_test_ids"], [])
                if variant == "file_pattern":
                    self.assertEqual(env_ok["discovered_test_files"], ["spec_driver.py", "test_settings.py"])
                if variant == "suite_hook":
                    self.assertEqual(env_ok["unittest_load_tests_count"], 1)

                w02_direct = review_change(
                    change_id=f"R8-{variant}-W02",
                    source_commit=parent,
                    patch_text=good_patch,
                    invoked_by="W01",
                    test_receipts={
                        "compile": w01_ok["compile_verification"]["receipt"],
                        "test": w01_ok["ut_verification"]["receipt"],
                    },
                )
                self.assertEqual(w02_direct["status"], "passed", f"{variant} direct W02 failed: {w02_direct}")

                res_bad, w01_bad = _run_linkage(
                    state_root=work / variant / "state-bad",
                    change_id=f"R8-{variant}-BAD",
                    base_repo_dir=root,
                    base_commit=parent,
                    patch_text=bad_patch,
                )
                self.assertFalse(res_bad["ok"], f"{variant} bad patch unexpectedly passed: {res_bad}")
                self.assertFalse(res_bad["W05_executed"], f"{variant} bad patch executed W05")
                self.assertEqual(res_bad["stages"]["W01"]["status"], "failed")
                self.assertEqual(w01_bad["ut_verification"]["status"], "failed")
                env_bad = w01_bad["ut_verification"]["receipt"]["env_summary"]
                self.assertEqual(sum(env_bad["collected_counts_by_file"].values()), 2, f"{variant} bad: {env_bad}")
                self.assertEqual(sum(env_bad["executed_counts_by_file"].values()), 2, f"{variant} bad: {env_bad}")
                self.assertEqual(env_bad["total_tests_run"], 2)
                self.assertEqual(env_bad["failures"], 1)
                self.assertEqual(len(env_bad["failed_test_ids"]), 1)

    def test_p0_1_explicit_command_reconciliation_and_partial_detection(self) -> None:
        """[P0-1] Explicit commands reconcile to total_tests_run=2, explicit_command_ran_count=2, partial=False on good and block bad."""
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        with tempfile.TemporaryDirectory(prefix="ubbot-r8-p01-cmd-") as td:
            work = Path(td)
            for variant in ("default_pair", "function_pattern", "file_pattern", "suite_hook"):
                root, parent, native = self._build_layout_repo(work, variant)
                good_patch, _ = _make_patch(root, work / variant / "v1", 1)
                bad_patch, _ = _make_patch(root, work / variant / "v2", 2)
                explicit_cmd = [sys.executable, "-B", "-m", *native]

                res_ok, w01_ok = _run_linkage(
                    state_root=work / variant / "state-cmd-good",
                    change_id=f"R8-CMD-{variant}-OK",
                    base_repo_dir=root,
                    base_commit=parent,
                    patch_text=good_patch,
                    ut_command=explicit_cmd,
                )
                self.assertTrue(res_ok["ok"], f"command_{variant} good failed: {res_ok}")
                self.assertTrue(res_ok["W05_executed"])
                self.assertEqual(w01_ok["ut_verification"]["status"], "passed")
                env_ok = w01_ok["ut_verification"]["receipt"]["env_summary"]
                self.assertEqual(env_ok["total_tests_run"], 2, f"command_{variant}: {env_ok}")
                self.assertEqual(env_ok["explicit_command_ran_count"], 2, f"command_{variant}: {env_ok}")
                self.assertEqual(env_ok["collected_test_count"], 2)
                self.assertFalse(env_ok["partial_coverage_detected"])

                w02_direct = review_change(
                    change_id=f"R8-CMD-{variant}-W02",
                    source_commit=parent,
                    patch_text=good_patch,
                    invoked_by="W01",
                    test_receipts={
                        "compile": w01_ok["compile_verification"]["receipt"],
                        "test": w01_ok["ut_verification"]["receipt"],
                    },
                )
                self.assertEqual(w02_direct["status"], "passed", f"command_{variant} direct W02: {w02_direct}")

                res_bad, w01_bad = _run_linkage(
                    state_root=work / variant / "state-cmd-bad",
                    change_id=f"R8-CMD-{variant}-BAD",
                    base_repo_dir=root,
                    base_commit=parent,
                    patch_text=bad_patch,
                    ut_command=explicit_cmd,
                )
                self.assertFalse(res_bad["ok"], f"command_{variant} bad unexpectedly passed")
                self.assertFalse(res_bad["W05_executed"])
                self.assertEqual(w01_bad["ut_verification"]["status"], "failed")

                # Running pytest explicitly on `suite_hook` skips `load_tests` -> must detect partial coverage!
                if variant == "suite_hook":
                    res_part, w01_part = _run_linkage(
                        state_root=work / variant / "state-cmd-pytest-partial",
                        change_id="R8-CMD-SUITE-PYTEST-PARTIAL",
                        base_repo_dir=root,
                        base_commit=parent,
                        patch_text=good_patch,
                        ut_command=[sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q"],
                    )
                    self.assertFalse(res_part["ok"])
                    self.assertFalse(res_part["W05_executed"])
                    env_part = w01_part["ut_verification"]["receipt"]["env_summary"]
                    self.assertTrue(env_part["partial_coverage_detected"])
                    self.assertEqual(env_part["explicit_command_ran_count"], 1)
                    self.assertEqual(env_part["native_collected_count"], 2)

                # Explicit pytest `-k test_smoke` on `default_pair` must be caught as partial coverage
                if variant == "default_pair":
                    res_k, w01_k = _run_linkage(
                        state_root=work / variant / "state-cmd-k-partial",
                        change_id="R8-CMD-DEF-K-PARTIAL",
                        base_repo_dir=root,
                        base_commit=parent,
                        patch_text=good_patch,
                        ut_command=[sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q", "-k", "test_smoke"],
                    )
                    self.assertFalse(res_k["ok"])
                    self.assertFalse(res_k["W05_executed"])
                    env_k = w01_k["ut_verification"]["receipt"]["env_summary"]
                    self.assertTrue(env_k["partial_coverage_detected"])
                    self.assertEqual(env_k["explicit_command_ran_count"], 1)

    def test_p0_1_hostile_config_narrowing_multi_config_and_load_tests_only_file(self) -> None:
        """[P0-1] Hostile pytest configs cannot narrow below defaults; pyproject/setup.cfg/tox.ini & load_tests-only work."""
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        with tempfile.TemporaryDirectory(prefix="ubbot-r8-p01-hostile-") as td:
            work = Path(td)

            # 1. Hostile narrowing attempts in pytest.ini (narrowing function, negation, class, file, addopts+custom)
            hostile_cases = (
                (
                    "narrow_func",
                    "[pytest]\npython_functions = test_smoke\n",
                    {
                        "test_all.py": (
                            "from pathlib import Path\n"
                            "def test_smoke(): assert True\n"
                            "def test_business(): assert 'return 1;' in Path('driver.c').read_text()\n"
                        )
                    },
                ),
                (
                    "negated_func",
                    "[pytest]\npython_functions = test_* !test_business\n",
                    {
                        "test_all.py": (
                            "from pathlib import Path\n"
                            "def test_smoke(): assert True\n"
                            "def test_business(): assert 'return 1;' in Path('driver.c').read_text()\n"
                        )
                    },
                ),
                (
                    "narrow_class",
                    "[pytest]\npython_classes = SmokeOnly*\n",
                    {
                        "test_all.py": (
                            "from pathlib import Path\n"
                            "class SmokeOnly:\n    def test_ok(self): assert True\n"
                            "class TestBusiness:\n    def test_val(self): assert 'return 1;' in Path('driver.c').read_text()\n"
                        )
                    },
                ),
                (
                    "narrow_file",
                    "[pytest]\npython_files = test_smoke.py\n",
                    {
                        "test_smoke.py": "def test_ok(): assert True\n",
                        "test_business.py": "from pathlib import Path\ndef test_val(): assert 'return 1;' in Path('driver.c').read_text()\n",
                    },
                ),
                (
                    "addopts_plus_custom",
                    "[pytest]\naddopts = -k smoke\npython_functions = test_* check_*\n",
                    {
                        "test_all.py": (
                            "from pathlib import Path\n"
                            "def test_smoke(): assert True\n"
                            "def check_business(): assert 'return 1;' in Path('driver.c').read_text()\n"
                        )
                    },
                ),
            )
            for tag, ini_body, files in hostile_cases:
                root = work / tag / "base"
                _init_mini_git_repo(root)
                (root / "pytest.ini").write_text(ini_body, encoding="utf-8", newline="\n")
                for rel, body in files.items():
                    (root / rel).write_text(body, encoding="utf-8", newline="\n")
                subprocess.run(["git", "-C", str(root), "add", "."], check=True)
                subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", tag], check=True)
                parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
                bad_patch, _ = _make_patch(root, work / tag / "v2", 2)
                res_bad, w01_bad = _run_linkage(
                    state_root=work / tag / "state-bad",
                    change_id=f"R8-HOSTILE-{tag}",
                    base_repo_dir=root,
                    base_commit=parent,
                    patch_text=bad_patch,
                )
                self.assertFalse(res_bad["ok"], f"hostile {tag} bypassed W01: {res_bad}")
                self.assertFalse(res_bad["W05_executed"])
                env_bad = w01_bad["ut_verification"]["receipt"]["env_summary"]
                self.assertEqual(env_bad["collected_test_count"], 2, f"hostile {tag}: {env_bad}")
                self.assertEqual(env_bad["total_tests_run"], 2, f"hostile {tag}: {env_bad}")
                self.assertEqual(env_bad["failures"], 1, f"hostile {tag}: {env_bad}")

            # 2. pyproject.toml / setup.cfg / tox.ini custom discovery + testpaths scoping
            alt_cfgs = (
                (
                    "pyproject_toml",
                    "pyproject.toml",
                    '[tool.pytest.ini_options]\npython_files = ["test_*.py", "spec_*.py"]\npython_functions = ["test_*", "check_*"]\ntestpaths = ["specs"]\n',
                ),
                (
                    "setup_cfg",
                    "setup.cfg",
                    "[tool:pytest]\npython_files = test_*.py spec_*.py\npython_functions = test_* check_*\ntestpaths = specs\n",
                ),
                (
                    "tox_ini",
                    "tox.ini",
                    "[pytest]\npython_files = test_*.py spec_*.py\npython_functions = test_* check_*\ntestpaths = specs\n",
                ),
            )
            for tag, cfg_name, cfg_body in alt_cfgs:
                root = work / tag / "base"
                _init_mini_git_repo(root)
                (root / cfg_name).write_text(cfg_body, encoding="utf-8", newline="\n")
                (root / "specs").mkdir(parents=True)
                (root / "scripts").mkdir(parents=True)
                (root / "test_smoke.py").write_text("def test_smoke(): assert True\n", encoding="utf-8", newline="\n")
                (root / "specs" / "spec_business.py").write_text(
                    "from pathlib import Path\ndef check_val(): assert 'return 1;' in Path('driver.c').read_text()\n",
                    encoding="utf-8",
                    newline="\n",
                )
                # Non-test helper matching spec_*.py outside testpaths must NOT break collection!
                (root / "scripts" / "spec_helper.py").write_text("HELPER_CONST = 42\n", encoding="utf-8", newline="\n")
                subprocess.run(["git", "-C", str(root), "add", "."], check=True)
                subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", tag], check=True)
                parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
                good_p, _ = _make_patch(root, work / tag / "v1", 1)
                bad_p, _ = _make_patch(root, work / tag / "v2", 2)

                res_ok, w01_ok = _run_linkage(
                    state_root=work / tag / "state-ok",
                    change_id=f"R8-ALT-{tag}-OK",
                    base_repo_dir=root,
                    base_commit=parent,
                    patch_text=good_p,
                )
                self.assertTrue(res_ok["ok"], f"{tag} good failed: {res_ok}")
                env_ok = w01_ok["ut_verification"]["receipt"]["env_summary"]
                self.assertEqual(env_ok["discovered_test_files"], ["specs/spec_business.py", "test_smoke.py"])
                self.assertEqual(env_ok["total_tests_run"], 2)

                res_bad, _ = _run_linkage(
                    state_root=work / tag / "state-bad",
                    change_id=f"R8-ALT-{tag}-BAD",
                    base_repo_dir=root,
                    base_commit=parent,
                    patch_text=bad_p,
                )
                self.assertFalse(res_bad["ok"], f"{tag} bad unexpectedly passed")
                self.assertFalse(res_bad["W05_executed"])

            # 3. load_tests-only file (pytest collects 0 items -> exit 5, unittest load_tests executes 1 item)
            root_lt = work / "load_tests_only" / "base"
            _init_mini_git_repo(root_lt)
            (root_lt / "test_hook_only.py").write_text(
                "import unittest\nfrom pathlib import Path\n"
                "def check_only():\n    assert 'return 1;' in Path('driver.c').read_text()\n"
                "def load_tests(loader, tests, pattern):\n    tests.addTest(unittest.FunctionTestCase(check_only))\n    return tests\n",
                encoding="utf-8",
                newline="\n",
            )
            subprocess.run(["git", "-C", str(root_lt), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root_lt), "commit", "-q", "-m", "load_tests_only"], check=True)
            parent_lt = subprocess.check_output(["git", "-C", str(root_lt), "rev-parse", "HEAD"], text=True).strip()
            lt_good, _ = _make_patch(root_lt, work / "load_tests_only" / "v1", 1)
            lt_bad, _ = _make_patch(root_lt, work / "load_tests_only" / "v2", 2)

            res_lt_ok, w01_lt_ok = _run_linkage(
                state_root=work / "load_tests_only" / "state-ok",
                change_id="R8-LT-ONLY-OK",
                base_repo_dir=root_lt,
                base_commit=parent_lt,
                patch_text=lt_good,
            )
            self.assertTrue(res_lt_ok["ok"], res_lt_ok)
            self.assertEqual(w01_lt_ok["ut_verification"]["receipt"]["env_summary"]["total_tests_run"], 1)
            self.assertEqual(w01_lt_ok["ut_verification"]["receipt"]["env_summary"]["unittest_load_tests_count"], 1)

            res_lt_bad, _ = _run_linkage(
                state_root=work / "load_tests_only" / "state-bad",
                change_id="R8-LT-ONLY-BAD",
                base_repo_dir=root_lt,
                base_commit=parent_lt,
                patch_text=lt_bad,
            )
            self.assertFalse(res_lt_bad["ok"])
            self.assertFalse(res_lt_bad["W05_executed"])

    def test_p1_01_quiet_pytest_linkage_and_parser_unit_checks(self) -> None:
        """[P1-01] Explicit `pytest -qq --tb=no` passes W01-W05 and `_parse_explicit_ut_ran_count` parses quiet output cleanly."""
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        with tempfile.TemporaryDirectory(prefix="ubbot-r8-p101-") as td:
            work = Path(td)
            root, parent, _ = self._build_layout_repo(work, "default_pair")
            good_patch, _ = _make_patch(root, work / "default_pair" / "v1", 1)
            bad_patch, _ = _make_patch(root, work / "default_pair" / "v2", 2)

            quiet_cmd = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-qq", "--tb=no"]
            res_ok, w01_ok = _run_linkage(
                state_root=work / "state-quiet-ok",
                change_id="R8-P101-QUIET-OK",
                base_repo_dir=root,
                base_commit=parent,
                patch_text=good_patch,
                ut_command=quiet_cmd,
            )
            self.assertTrue(res_ok["ok"], f"command_quiet good failed: {res_ok}")
            self.assertTrue(res_ok["W05_executed"])
            self.assertEqual(w01_ok["ut_verification"]["status"], "passed")
            env_ok = w01_ok["ut_verification"]["receipt"]["env_summary"]
            self.assertEqual(env_ok["total_tests_run"], 2)
            self.assertEqual(env_ok["explicit_command_ran_count"], 2)
            self.assertFalse(env_ok["partial_coverage_detected"])
            self.assertTrue(env_ok["explicit_sideband_authenticated"])
            self.assertEqual(env_ok["post_dirty"], "")

            res_bad, w01_bad = _run_linkage(
                state_root=work / "state-quiet-bad",
                change_id="R8-P101-QUIET-BAD",
                base_repo_dir=root,
                base_commit=parent,
                patch_text=bad_patch,
                ut_command=quiet_cmd,
            )
            self.assertFalse(res_bad["ok"])
            self.assertFalse(res_bad["W05_executed"])
            self.assertEqual(w01_bad["ut_verification"]["status"], "failed")

            # Live subprocess check matching replay_paths.py:33-38 for BOTH -q --tb=no and -qq --tb=no
            for mode in ("-q", "-qq"):
                proc = subprocess.run(
                    [sys.executable, "-B", "-m", "pytest", mode, "--tb=no", "-p", "no:cacheprovider"],
                    cwd=work / "default_pair" / "v1",
                    env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONDONTWRITEBYTECODE": "1"},
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(
                    linkage_runner._parse_explicit_ut_ran_count(proc.stdout, proc.stderr),
                    2,
                    f"mode={mode} stdout={proc.stdout!r}",
                )

        # Direct parser unit tests (progress lines, bare dot/status lines, ANSI codes, prose rejection)
        self.assertEqual(
            linkage_runner._parse_explicit_ut_ran_count(
                "..                                                                       [100%]\n", ""
            ),
            2,
        )
        self.assertEqual(
            linkage_runner._parse_explicit_ut_ran_count(
                "...s                                                                     [ 50%]\n"
                ".F.x                                                                     [100%]\n",
                "",
            ),
            8,
        )
        self.assertEqual(linkage_runner._parse_explicit_ut_ran_count("..\n", ""), 2)
        self.assertEqual(linkage_runner._parse_explicit_ut_ran_count(".F\n", ""), 2)
        self.assertEqual(linkage_runner._parse_explicit_ut_ran_count("...\n", ""), 3)
        self.assertEqual(linkage_runner._parse_explicit_ut_ran_count("\x1b[32m..\x1b[0m [100%]\n", ""), 2)
        self.assertEqual(linkage_runner._parse_explicit_ut_ran_count("test_a.py .. [100%]\n", ""), 2)
        self.assertEqual(
            linkage_runner._parse_explicit_ut_ran_count(
                "test_a.py::test_1 PASSED [ 50%]\ntest_a.py::test_2 PASSED [100%]\n", ""
            ),
            2,
        )
        # Prose must NOT be miscounted
        self.assertIsNone(linkage_runner._parse_explicit_ut_ran_count("Running suite...\nAll good!\n", ""))
        self.assertIsNone(linkage_runner._parse_explicit_ut_ran_count("Hello world\n...\n", ""))
        self.assertIsNone(linkage_runner._parse_explicit_ut_ran_count("no tests ran\n", ""))
        self.assertIsNone(linkage_runner._parse_explicit_ut_ran_count("ex\n", ""))
        self.assertIsNone(linkage_runner._parse_explicit_ut_ran_count("", ""))

    def test_p1_02_part_a_compile_verification_dir_passes_while_disguised_receipts_block(self) -> None:
        """[P1-02A] `tests/compile_verification/test_driver.py` passes auto/explicit/W02 while disguised compile receipts still block."""
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        with tempfile.TemporaryDirectory(prefix="ubbot-r8-p102a-") as td:
            work = Path(td)
            root = work / "base"
            _init_mini_git_repo(root)
            tdir = root / "tests" / "compile_verification"
            tdir.mkdir(parents=True)
            (tdir / "test_driver.py").write_text(
                "import unittest\nfrom pathlib import Path\n"
                "class TestDriver(unittest.TestCase):\n"
                "    def test_value(self):\n"
                '        self.assertIn("return 1;", Path("driver.c").read_text())\n',
                encoding="utf-8",
                newline="\n",
            )
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "add compile_verification test dir"], check=True)
            parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
            good_patch, good_tree = _make_patch(root, work / "v1", 1)

            # 1. Auto linkage (`receipt_dir`) -> passes W01-W05 AND direct W02
            res_auto, w01_auto = _run_linkage(
                state_root=work / "state-auto",
                change_id="R8-P102A-AUTO",
                base_repo_dir=root,
                base_commit=parent,
                patch_text=good_patch,
            )
            self.assertTrue(res_auto["ok"], f"receipt_dir auto failed: {res_auto}")
            self.assertTrue(res_auto["W05_executed"])
            self.assertEqual(res_auto["stages"]["W02"]["status"], "passed")
            self.assertEqual(res_auto["stages"]["W05"]["status"], "passed")
            comp_rec = w01_auto["compile_verification"]["receipt"]
            ut_rec = w01_auto["ut_verification"]["receipt"]
            self.assertIn("tests/compile_verification/test_driver.py", ut_rec["command"])

            w02_auto = review_change(
                change_id="R8-P102A-W02-AUTO",
                source_commit=parent,
                patch_text=good_patch,
                invoked_by="W01",
                test_receipts={"compile": comp_rec, "test": ut_rec},
            )
            self.assertEqual(w02_auto["status"], "passed", w02_auto)

            # 2. Explicit verbose pytest (`stdout_tail` contains `tests/compile_verification/test_driver.py`) -> passes W01-W05 & W02
            res_v, w01_v = _run_linkage(
                state_root=work / "state-verbose",
                change_id="R8-P102A-VERBOSE",
                base_repo_dir=root,
                base_commit=parent,
                patch_text=good_patch,
                ut_command=[sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-v"],
            )
            self.assertTrue(res_v["ok"], f"receipt_dir verbose failed: {res_v}")
            self.assertTrue(res_v["W05_executed"])
            self.assertIn("compile_verification", w01_v["ut_verification"]["receipt"]["stdout_tail"])

            # 3. Disguised compile receipts & ID tampering MUST remain strictly blocked!
            series_digest = compute_series_digest(parent, [good_patch])
            bad_mutations = (
                ("disguised_vk", lambda r: r.update(verification_kind="c_syntax_and_git_apply_check")),
                ("disguised_cmd_check_c", lambda r: r.update(verification_kind="project_ut_command_executed", command="python -B -c check_c_and_apply")),
                ("disguised_cmd_gate_main", lambda r: r.update(verification_kind="project_ut_command_executed", command="python -B -c 'from evals.linkage_runner import _w01_compile_gate_main'")),
                ("disguised_cmd_git_tree", lambda r: r.update(verification_kind="project_ut_command_executed", command="git rev-parse HEAD^{tree} && git status --porcelain")),
                ("disguised_cmd_validate_c", lambda r: r.update(verification_kind="project_ut_command_executed", command="engines.compile_runner.validate_c_syntax")),
                ("disguised_stdout_gate", lambda r: r.update(stdout_tail=f"w01_host_c_syntax_verified tree={good_tree} files=3\n")),
                ("tampered_unexecuted_ids", lambda r: r["env_summary"].update(unexecuted_test_ids=["tests/compile_verification/test_driver.py::TestDriver::test_value"])),
                ("tampered_failed_ids", lambda r: r["env_summary"].update(failed_test_ids=["tests/compile_verification/test_driver.py::TestDriver::test_value"])),
                ("tampered_explicit_mismatch", lambda r: r["env_summary"].update(explicit_command_ran_count=2)),
            )
            for tag, mut in bad_mutations:
                tampered = copy.deepcopy(ut_rec)
                mut(tampered)
                st, errs, _ = validate_ut_receipt(
                    tampered,
                    expected_base_commit=parent,
                    expected_target_tree=good_tree,
                    expected_series_digest=series_digest,
                    expected_patch_digest=comp_rec["patch_digest"],
                )
                self.assertEqual(st, "invalid", f"{tag} unexpectedly valid: {errs}")
                w02_bad = review_change(
                    change_id=f"R8-P102A-BAD-{tag}",
                    source_commit=parent,
                    patch_text=good_patch,
                    invoked_by="W01",
                    test_receipts={"compile": comp_rec, "test": tampered},
                )
                self.assertEqual(w02_bad["status"], "blocked", f"{tag} W02 not blocked: {w02_bad}")

            # Cross-purpose swap in W02 & W05 remains blocked
            w02_swap = review_change(
                change_id="R8-P102A-SWAP",
                source_commit=parent,
                patch_text=good_patch,
                invoked_by="W01",
                test_receipts={"compile": ut_rec, "test": comp_rec},
            )
            self.assertEqual(w02_swap["status"], "blocked")
            w05_swap = build_delivery_preview(
                change_id="R8-P102A-W05-SWAP",
                base_repo_dir=root,
                base_commit=parent,
                series=[{"patch_id": "P1", "patch_text": good_patch, "depends_on": []}],
                source_repo="fork/kernel",
                source_branch="feat/r8",
                upstream_repo="openeuler/kernel",
                target_branch="OLK-6.6",
                pr_title="ub: ubase: update ub_init return value",
                pr_purpose="Check swap blocked",
                compile_receipt=ut_rec,
                expected_reviewed_tree=good_tree,
                expected_series_digest=series_digest,
            )
            self.assertEqual(w05_swap["status"], "failed")

    def test_p1_02_part_b_unicode_paths_with_core_quotepath_true_and_false(self) -> None:
        """[P1-02B] Non-ASCII path `tests/驱动/test_driver.py` works identically with core.quotePath=true and false."""
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        with tempfile.TemporaryDirectory(prefix="ubbot-r8-p102b-") as td:
            work = Path(td)
            root = work / "base"
            _init_mini_git_repo(root)
            (root / "test_smoke.py").write_text("def test_smoke(): pass\n", encoding="utf-8", newline="\n")
            udir = root / "tests" / "驱动"
            udir.mkdir(parents=True)
            (udir / "test_driver.py").write_text(
                "from pathlib import Path\n"
                "def test_value():\n"
                "    assert 'return 1;' in Path('driver.c').read_text()\n",
                encoding="utf-8",
                newline="\n",
            )
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "add unicode test dir"], check=True)
            parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
            tree = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD^{tree}"], text=True).strip()

            # Direct helper parity across core.quotePath=true and false (mirrors replay_paths.py:26-32)
            for quoted in ("true", "false"):
                subprocess.run(["git", "-C", str(root), "config", "--local", "core.quotePath", quoted], check=True)
                ok, why, count = linkage_runner._check_replayed_tree_integrity(root, tree)
                self.assertTrue(ok, f"quotePath={quoted} integrity failed: {why}")
                self.assertFalse(any("missing tracked file" in e for e in why))
                self.assertEqual(count, 4)  # .gitignore, driver.c, test_smoke.py, tests/驱动/test_driver.py
                syn_ok, syn_errs, syn_checked = linkage_runner._check_replayed_syntax_only(root)
                self.assertTrue(syn_ok, f"quotePath={quoted} syntax failed: {syn_errs}")
                self.assertEqual(syn_checked, 3)
                paths = linkage_runner._discover_project_unit_tests(root)[0]
                self.assertEqual(paths, ["test_smoke.py", "tests/驱动/test_driver.py"])

            # End-to-end W01-W05 linkage with core.quotePath=true on BOTH good and bad patches
            subprocess.run(["git", "-C", str(root), "config", "--local", "core.quotePath", "true"], check=True)
            good_patch, _ = _make_patch(root, work / "v1", 1)
            bad_patch, _ = _make_patch(root, work / "v2", 2)

            res_ok, w01_ok = _run_linkage(
                state_root=work / "state-unicode-ok",
                change_id="R8-P102B-UNICODE-OK",
                base_repo_dir=root,
                base_commit=parent,
                patch_text=good_patch,
            )
            self.assertTrue(res_ok["ok"], f"unicode_dir good failed: {res_ok}")
            self.assertTrue(res_ok["W05_executed"])
            self.assertEqual(w01_ok["tree_verification"]["status"], "passed")
            self.assertEqual(w01_ok["compile_verification"]["status"], "passed")
            self.assertEqual(w01_ok["ut_verification"]["status"], "passed")
            env_ok = w01_ok["ut_verification"]["receipt"]["env_summary"]
            self.assertEqual(env_ok["discovered_test_files"], ["test_smoke.py", "tests/驱动/test_driver.py"])
            self.assertEqual(env_ok["total_tests_run"], 2)

            res_bad, w01_bad = _run_linkage(
                state_root=work / "state-unicode-bad",
                change_id="R8-P102B-UNICODE-BAD",
                base_repo_dir=root,
                base_commit=parent,
                patch_text=bad_patch,
            )
            self.assertFalse(res_bad["ok"])
            self.assertFalse(res_bad["W05_executed"])
            self.assertEqual(w01_bad["ut_verification"]["status"], "failed")

    def test_p2_self_audit_ut_receipt_spoofs_and_load_tests_dedup(self) -> None:
        """[Round-8 Pass-2] Mandatory UT coverage fields, duplicate IDs, parser bypasses, python -c spoofs, __init__.py dedup."""
        from engines.delivery_preview import (
            _command_indicates_compile_or_non_ut,
            _command_indicates_non_compile,
        )
        from engines.recheck_component import compute_patch_digest

        # Helper edges
        self.assertTrue(
            _command_indicates_compile_or_non_ut(
                r"C:\Program Files\Python 3.12\python.exe -c 'import compile_verification'"
            )
        )
        self.assertTrue(_command_indicates_compile_or_non_ut("env python -c 'import compile_verification'"))
        self.assertTrue(_command_indicates_compile_or_non_ut("python -mcompile_runner"))
        self.assertTrue(_command_indicates_non_compile(r"C:\Program Files\Python 3.12\python.exe -m pytest"))
        self.assertTrue(_command_indicates_non_compile("env python -mpytest"))
        self.assertEqual(linkage_runner._parse_explicit_ut_ran_count("ss\n", ""), 2)
        self.assertEqual(linkage_runner._parse_explicit_ut_ran_count("xx\n", ""), 2)
        self.assertEqual(
            linkage_runner._split_config_pattern_tokens("test_*.py, spec_*.py,"),
            ["test_*.py", "spec_*.py"],
        )

        # Receipt tampering & direct W02 checks
        base_sha = "a" * 40
        tree_sha = "b" * 40
        patch_txt = "diff --git a/driver.c b/driver.c\n--- a/driver.c\n+++ b/driver.c\n@@ -1 +1 @@\n-int x=0;\n+int x=1;\n"
        pd = compute_patch_digest(patch_txt)
        sd = compute_series_digest(base_sha, [patch_txt])
        comp_rec = {
            "receipt_kind": "compile_verification",
            "verification_kind": "host_c_syntax_and_tree_gate",
            "command": f"python -B -c {linkage_runner._W01_COMPILE_CHECK_SCRIPT} {tree_sha} {UBBOT_ROOT}",
            "stdout_tail": f"w01_host_c_syntax_verified tree={tree_sha} files=1\n",
            "target_toolchain_executed": False,
            "exit_code": 0,
            "passed": True,
            "base_commit": base_sha,
            "target_tree": tree_sha,
            "patch_digest": pd,
            "series_digest": sd,
            "env_summary": {"tree_verified": True},
        }
        ut_base = {
            "receipt_kind": "ut_verification",
            "mode": "unit_test",
            "verification_kind": "project_ut_command_executed",
            "command": "pytest -qq --tb=no",
            "exit_code": 0,
            "passed": True,
            "project_ut_executed": True,
            "base_commit": base_sha,
            "target_tree": tree_sha,
            "patch_digest": pd,
            "series_digest": sd,
            "env_summary": {
                "cwd": ".",
                "tree_verified": True,
                "discovered_test_files": ["test_a.py", "test_b.py"],
                "collected_test_count": 2,
                "total_tests_run": 2,
                "non_skipped_tests_run": 2,
                "effective_passed_tests_run": 2,
                "expected_failures": 0,
                "deselected_tests": 0,
                "partial_coverage_detected": False,
                "planned_test_ids": ["test_a.py::test_1", "test_b.py::test_2"],
                "executed_test_ids": ["test_a.py::test_1", "test_b.py::test_2"],
            },
        }
        st_ok, errs_ok, _ = validate_ut_receipt(
            ut_base, expected_base_commit=base_sha, expected_target_tree=tree_sha, expected_series_digest=sd, expected_patch_digest=pd
        )
        self.assertEqual(st_ok, "passed", errs_ok)

        mutations = (
            ("minimal_env_on_explicit", lambda r: (r["env_summary"].clear(), r["env_summary"].update({"cwd": ".", "tree_verified": True}))),
            ("omit_r8_keys_on_native", lambda r: (r.update(verification_kind="project_ut_pytest_executed"), [r["env_summary"].pop(k, None) for k in ("planned_test_ids", "executed_test_ids", "deselected_tests", "total_tests_run", "partial_coverage_detected")])),
            ("dup_ids", lambda r: r["env_summary"].update(planned_test_ids=["test_a.py::test_1", "test_a.py::test_1"], executed_test_ids=["test_a.py::test_1", "test_a.py::test_1"])),
            ("pcd_str_true", lambda r: r["env_summary"].update(partial_coverage_detected="true")),
            ("epr_gt_ttr_no_ef", lambda r: (r["env_summary"].pop("expected_failures", None), r["env_summary"].update(effective_passed_tests_run=3))),
            ("disguised_env", lambda r: r.update(command="env python -c 'import compile_verification'")),
            ("disguised_attached_m", lambda r: r.update(command="python -mcompile_runner")),
            ("disguised_win_space", lambda r: r.update(command=r"C:\Program Files\Python 3.12\python.exe -c 'import compile_verification'")),
            ("inline_python_c", lambda r: r.update(command="python -B -c \"print('..')\"")),
        )
        for tag, mut in mutations:
            rec = copy.deepcopy(ut_base)
            mut(rec)
            st, _, _ = validate_ut_receipt(
                rec, expected_base_commit=base_sha, expected_target_tree=tree_sha, expected_series_digest=sd, expected_patch_digest=pd
            )
            self.assertEqual(st, "invalid", tag)
            w02 = review_change(
                change_id=f"R8P2-{tag}", source_commit=base_sha, patch_text=patch_txt, invoked_by="W01",
                test_receipts={"compile": comp_rec, "test": rec},
            )
            self.assertEqual(w02["status"], "blocked", tag)

        # Explicit python -c fake-dot & fake-unittest spoofs blocked on good patch
        with tempfile.TemporaryDirectory(prefix="r8p2-spoof-") as td:
            work = Path(td)
            root = work / "repo"
            _init_mini_git_repo(root)
            (root / "test_smoke.py").write_text("def test_smoke():\n    assert True\n", encoding="utf-8", newline="\n")
            (root / "test_biz.py").write_text(
                "from pathlib import Path\ndef test_biz():\n    assert 'return 1;' in Path('driver.c').read_text(encoding='utf-8')\n",
                encoding="utf-8",
                newline="\n",
            )
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "add tests"], check=True)
            parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
            good_patch, _ = _make_patch(root, work / "v1", 1)
            for tag, spoof_cmd in (
                ("fake_dots", [sys.executable, "-B", "-c", "print('..')"]),
                ("fake_unittest", [sys.executable, "-B", "-c", "print('Ran 2 tests in 0.001s\\n\\nOK')"]),
            ):
                res, w01 = _run_linkage(
                    state_root=work / f"state-{tag}",
                    change_id=f"R8P2-SPOOF-{tag}",
                    base_repo_dir=root,
                    base_commit=parent,
                    patch_text=good_patch,
                    ut_command=spoof_cmd,
                )
                self.assertFalse(res["ok"], (tag, res))
                self.assertFalse(res["W05_executed"], tag)
                self.assertEqual(w01["ut_verification"]["status"], "failed")
                env_s = w01["ut_verification"]["receipt"]["env_summary"]
                self.assertTrue(env_s["partial_coverage_detected"])
                self.assertEqual(env_s["executed_test_ids"], [])
                w02 = review_change(
                    change_id=f"R8P2-W02-{tag}",
                    source_commit=parent,
                    patch_text=good_patch,
                    invoked_by="W01",
                    test_receipts={"compile": w01["compile_verification"]["receipt"], "test": w01["ut_verification"]["receipt"]},
                )
                self.assertEqual(w02["status"], "blocked", tag)

        # Package-only tests/sub/__init__.py load_tests invoked exactly once
        with tempfile.TemporaryDirectory(prefix="r8p2-init-only-") as td:
            work = Path(td)
            root = work / "repo"
            _init_mini_git_repo(root)
            (root / "tests" / "sub").mkdir(parents=True, exist_ok=True)
            (root / "tests" / "__init__.py").write_text("", encoding="utf-8", newline="\n")
            (root / "tests" / "sub" / "__init__.py").write_text(
                "import unittest\n"
                "from pathlib import Path\n"
                "def check_only():\n"
                "    assert 'return 1;' in Path('driver.c').read_text(encoding='utf-8')\n"
                "def load_tests(loader, tests, pattern):\n"
                "    tests.addTest(unittest.FunctionTestCase(check_only))\n"
                "    return tests\n",
                encoding="utf-8",
                newline="\n",
            )
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "add pkg init load_tests"], check=True)
            parent = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
            good_patch, _ = _make_patch(root, work / "v1", 1)
            res_ok, w01_ok = _run_linkage(
                state_root=work / "state-init-only",
                change_id="R8P2-INIT-ONLY",
                base_repo_dir=root,
                base_commit=parent,
                patch_text=good_patch,
            )
            self.assertTrue(res_ok["ok"], res_ok)
            env_ok = w01_ok["ut_verification"]["receipt"]["env_summary"]
            self.assertEqual(env_ok["total_tests_run"], 1)
            self.assertEqual(env_ok["unittest_load_tests_count"], 1)
            self.assertEqual(len(env_ok["planned_test_ids"]), 1)


if __name__ == "__main__":
    unittest.main()
