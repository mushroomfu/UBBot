#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Tests for P17: Round-9 independent audit remediation (P0-1, P0-2, P1-01, P1-02)."""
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

os.environ.setdefault("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")

UBBOT_ROOT = Path(__file__).resolve().parents[1]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.code_review import review_change
from engines.delivery_preview import compute_patch_digest, compute_series_digest, validate_ut_receipt
from evals import linkage_runner
from evals.linkage_runner import run_end_to_end_linkage


def _init_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    for cmd in (
        ["git", "init", "-q"],
        ["git", "config", "core.autocrlf", "false"],
        ["git", "config", "user.name", "Test Dev"],
        ["git", "config", "user.email", "dev@example.com"],
    ):
        subprocess.run(cmd, cwd=str(repo_dir), check=True)
    (repo_dir / ".gitignore").write_bytes(b"__pycache__/\n.pytest_cache/\n")
    (repo_dir / "driver.c").write_bytes(
        b"/* SPDX-License-Identifier: GPL-2.0 */\nint ub_init(void) { return 0; }\n"
    )
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=str(repo_dir), check=True)


def _commit_all(repo_dir: Path, msg: str = "add tests") -> str:
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "commit", "-q", "-m", msg], cwd=str(repo_dir), check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(repo_dir), text=True).strip()


def _make_patch(base_repo: Path, work_dir: Path, val: int) -> str:
    shutil.copytree(base_repo, work_dir)
    src = work_dir / "driver.c"
    src.write_bytes(src.read_text(encoding="utf-8").replace("return 0;", f"return {val};").encode("utf-8"))
    msg = (
        "ub: ubase: update ub_init return value\n\n"
        "Exercise Round-9 local linkage verification.\n\n"
        "Signed-off-by: Test Dev <dev@example.com>"
    )
    subprocess.run(["git", "-C", str(work_dir), "commit", "-q", "-am", msg], check=True)
    return subprocess.check_output(["git", "-C", str(work_dir), "format-patch", "-1", "--stdout", "HEAD"], text=True)


def _run_linkage(base: Path, parent: str, patch: str, state: Path, cid: str, ut_command=None) -> dict:
    return run_end_to_end_linkage(
        state_root=state,
        project_name="kernel",
        change_id=cid,
        base_repo_dir=base,
        base_commit=parent,
        initial_symptom={"title": "ub_init"},
        oracle_materials={},
        requested_artifacts=[],
        patch_text=patch,
        series_for_delivery=[{"patch_id": "P1", "patch_text": patch, "depends_on": []}],
        source_repo="fork/kernel",
        source_branch="feat/r9",
        upstream_repo="openeuler/kernel",
        target_branch="OLK-6.6",
        pr_title="ub: ubase: update ub_init return value",
        pr_purpose="Round-9 regression",
        recheck_requested=True,
        ut_command=ut_command,
    )


class TestRound9ConfigAndReceiptUnit(unittest.TestCase):
    """Fast unit checks for P0-2 config parsing and P1-02 validate_ut_receipt."""

    def test_ident_glob_accepts_bracket_classes_and_rejects_wildcards(self) -> None:
        self.assertTrue(linkage_runner._is_valid_ident_glob("[cC]heck_*"))
        self.assertTrue(linkage_runner._is_valid_ident_glob("?heck_*"))
        self.assertTrue(linkage_runner._is_valid_ident_glob("[!_]test_*"))
        self.assertFalse(linkage_runner._is_valid_ident_glob("*"))
        self.assertFalse(linkage_runner._is_valid_ident_glob("**"))
        self.assertFalse(linkage_runner._is_valid_ident_glob("[]*"))
        self.assertFalse(linkage_runner._is_valid_ident_glob("[cC*"))
        self.assertFalse(linkage_runner._is_valid_ident_glob("!test_*"))
        self.assertFalse(linkage_runner._is_valid_ident_glob("foo/bar*"))

    def test_parse_pytest_toml_and_filter_addopts(self) -> None:
        with tempfile.TemporaryDirectory(prefix="r9-cfg-") as td:
            p = Path(td)
            (p / "pytest.toml").write_bytes(
                b'[pytest]\npython_functions = ["test_*", "[cC]heck_*"]\n'
                b'addopts = ["--matrix=full", "-k", "smoke", "--ignore=bad.py", "-x", "--maxfail=1"]\n'
            )
            cfg = linkage_runner._parse_project_pytest_config(p)
            self.assertIn("[cC]heck_*", cfg["project_python_functions"])
            self.assertIn("--matrix=full", cfg["filtered_addopts"])
            self.assertNotIn("-k", cfg["filtered_addopts"])
            self.assertNotIn("smoke", cfg["filtered_addopts"])
            self.assertNotIn("-x", cfg["filtered_addopts"])
            self.assertNotIn("--maxfail=1", cfg["filtered_addopts"])

    def test_validate_ut_receipt_blocks_tampered_fields_and_unhashable_ids(self) -> None:
        sample_patch = "diff --git a/driver.c b/driver.c\n"
        base_sha = "0" * 40
        base_receipt = {
            "receipt_kind": "ut_verification",
            "mode": "unit_test",
            "verification_kind": "project_ut_command_executed",
            "command": "pytest",
            "base_commit": base_sha,
            "target_tree": "a" * 40,
            "patch_digest": compute_patch_digest(sample_patch),
            "series_digest": compute_series_digest(base_sha, [sample_patch]),
            "project_ut_executed": True,
            "exit_code": 0,
            "env_summary": {
                "cwd": ".",
                "discovered_test_files": ["test_a.py"],
                "collected_test_count": 2,
                "total_tests_run": 2,
                "effective_passed_tests_run": 2,
                "non_skipped_tests_run": 2,
                "deselected_tests": 0,
                "skipped_count": 0,
                "expected_failure_count": 0,
                "failures": 0,
                "errors": 0,
                "unexpected_successes": 0,
                "pytest_exit_code": 0,
                "planned_test_ids": ["test_a.py::t1", "test_a.py::t2"],
                "executed_test_ids": ["test_a.py::t1", "test_a.py::t2"],
                "collected_counts_by_file": {"test_a.py": 2},
                "executed_counts_by_file": {"test_a.py": 2},
                "effective_passed_counts_by_file": {"test_a.py": 2},
                "failure_or_error_counts_by_file": {"test_a.py": 0},
                "partial_coverage_detected": False,
                "report_authenticated": True,
                "tree_verified": True,
            },
        }
        status, issues, _ = validate_ut_receipt(base_receipt)
        self.assertEqual(status, "passed", f"Base receipt rejected: {issues}")

        tamper_cases = [
            {"failures": 1},
            {"errors": 1},
            {"pytest_exit_code": 1},
            {"unexpected_successes": 1},
            {"failure_or_error_counts_by_file": {"test_a.py": 1}},
            {"effective_passed_tests_run": 1},
            {"effective_passed_tests_run": 3},
            {"collected_counts_by_file": {"test_a.py": 0}, "executed_counts_by_file": {"test_a.py": 0}},
            {"executed_test_ids": []},
            {"executed_test_ids": [{"name": "t1"}]},
            {"planned_test_ids": ["test_else.py::t1", "test_else.py::t2"],
             "executed_test_ids": ["test_else.py::t1", "test_else.py::t2"]},
            {"explicit_duplicate_test_ids": ["test_a.py::t1"]},
            {"executed_test_ids_source": "unverified"},
            {"report_authenticated": False},
            {"tree_verified": False},
            {"native_verification_passed": False},
        ]
        for delta in tamper_cases:
            rec = copy.deepcopy(base_receipt)
            rec["env_summary"].update(delta)
            st, _iss, _det = validate_ut_receipt(rec)
            self.assertNotEqual(st, "passed", f"Expected tampered receipt to be blocked: {delta!r}")


class TestRound9LinkageEndToEnd(unittest.TestCase):
    """End-to-end linkage checks covering P0-1, P0-2, and P1-01."""

    def _assert_good_passes_bad_fails(self, base: Path, label: str, *, ut_command=None) -> None:
        parent = _commit_all(base)
        good_patch = _make_patch(base, base.parent / f"{label}_good", 1)
        bad_patch = _make_patch(base, base.parent / f"{label}_bad", 2)
        res_good = _run_linkage(base, parent, good_patch, base.parent / f"st_{label}_g", f"{label}-g", ut_command)
        self.assertTrue(res_good["ok"], f"{label} good patch should pass: {res_good}")
        res_bad = _run_linkage(base, parent, bad_patch, base.parent / f"st_{label}_b", f"{label}-b", ut_command)
        self.assertFalse(res_bad["ok"], f"{label} bad patch must fail: {res_bad}")

    def test_p0_1_reordered_parametrized_load_tests_and_same_name_ftc(self) -> None:
        with tempfile.TemporaryDirectory(prefix="r9-p01-") as td:
            root = Path(td)
            b1 = root / "dev_first"
            _init_repo(b1)
            (b1 / "test_init.py").write_bytes(
                b"import unittest\nfrom pathlib import Path\n"
                b"class InitCase(unittest.TestCase):\n"
                b"    def __init__(self, methodName='runTest', mode='basic'):\n"
                b"        super().__init__(methodName); self.mode = mode\n"
                b"    def id(self): return super().id() + '[' + self.mode + ']'\n"
                b"    def test_init(self):\n"
                b"        self.assertIn('ub_init' if self.mode == 'basic' else 'return 1;', Path('driver.c').read_text())\n"
                b"def load_tests(loader, tests, pattern):\n"
                b"    return unittest.TestSuite([InitCase('test_init', 'device'), InitCase('test_init', 'basic')])\n"
            )
            self._assert_good_passes_bad_fails(b1, "dev_first")

            b2 = root / "same_name"
            _init_repo(b2)
            (b2 / "legacy.py").write_bytes(
                b"from pathlib import Path\n"
                b"def test_init(): assert 'return 1;' in Path('driver.c').read_text()\n"
            )
            (b2 / "test_compat.py").write_bytes(
                b"import unittest, legacy\nfrom pathlib import Path\n"
                b"class Basic(unittest.TestCase):\n"
                b"    def test_name(self): self.assertIn('ub_init', Path('driver.c').read_text())\n"
                b"def load_tests(loader, tests, pattern):\n"
                b"    tests.addTest(unittest.FunctionTestCase(legacy.test_init)); return tests\n"
                b"def test_init(): assert 'ub_init' in Path('driver.c').read_text()\n"
            )
            self._assert_good_passes_bad_fails(b2, "same_name")

    def test_p0_2_pytest_toml_addopts_and_package_load_tests(self) -> None:
        with tempfile.TemporaryDirectory(prefix="r9-p02-") as td:
            root = Path(td)
            b1 = root / "toml_glob"
            _init_repo(b1)
            (b1 / "pytest.toml").write_bytes(b'[pytest]\npython_functions = ["test_*", "[cC]heck_*"]\n')
            (b1 / "test_init.py").write_bytes(
                b"from pathlib import Path\nimport pytest\n"
                b"def test_name(): assert 'ub_init' in Path('driver.c').read_text()\n"
                b"@pytest.mark.parametrize('pat', ['ub_init', 'return 1;'])\n"
                b"def check_init(pat): assert pat in Path('driver.c').read_text()\n"
            )
            self._assert_good_passes_bad_fails(b1, "toml_glob")

            b2 = root / "matrix_host"
            _init_repo(b2)
            (b2 / "pytest.ini").write_bytes(b"[pytest]\naddopts = --matrix=full\n")
            (b2 / "conftest.py").write_bytes(
                b"def pytest_addoption(parser): parser.addoption('--matrix', default='host')\n"
                b"def pytest_generate_tests(metafunc):\n"
                b"    if 'mode' in metafunc.fixturenames:\n"
                b"        metafunc.parametrize('mode', ['host', 'device'] if metafunc.config.getoption('matrix') == 'full' else ['host'])\n"
            )
            (b2 / "test_init.py").write_bytes(
                b"from pathlib import Path\n"
                b"def test_init(mode): assert ('return 1;' if mode == 'device' else 'ub_init') in Path('driver.c').read_text()\n"
            )
            self._assert_good_passes_bad_fails(b2, "matrix_host")

            b3 = root / "empty_pkg"
            _init_repo(b3)
            (b3 / "tests").mkdir()
            (b3 / "tests" / "__init__.py").write_bytes(b"")
            (b3 / "tests" / "test_init.py").write_bytes(
                b"import unittest\nfrom pathlib import Path\n"
                b"class Basic(unittest.TestCase):\n"
                b"    def test_name(self): self.assertIn('ub_init', Path('driver.c').read_text())\n"
                b"def check_dev(): assert 'return 1;' in Path('driver.c').read_text()\n"
                b"def load_tests(loader, tests, pattern):\n"
                b"    tests.addTest(unittest.FunctionTestCase(check_dev)); return tests\n"
            )
            self._assert_good_passes_bad_fails(b3, "empty_pkg")

    def test_p1_01_explicit_unittest_duplicate_and_full_coverage(self) -> None:
        with tempfile.TemporaryDirectory(prefix="r9-p101-") as td:
            root = Path(td)
            base = root / "base"
            _init_repo(base)
            (base / "test_settings.py").write_bytes(
                b"import unittest\nfrom pathlib import Path\n"
                b"class TestValue(unittest.TestCase):\n"
                b"    def test_smoke(self): self.assertTrue(Path('driver.c').is_file())\n"
                b"    def test_business(self): self.assertIn('return 1;', Path('driver.c').read_text())\n"
            )
            parent = _commit_all(base)
            patch = _make_patch(base, root / "good", 1)
            smoke = "test_settings.TestValue.test_smoke"
            biz = "test_settings.TestValue.test_business"

            res_both = _run_linkage(
                base, parent, patch, root / "st_both", "r9-both",
                ut_command=[sys.executable, "-B", "-m", "unittest", "-v", smoke, biz],
            )
            self.assertTrue(res_both["ok"])
            w_both = json.loads(next((root / "st_both").rglob("W01_dev.attempt-*.json")).read_text(encoding="utf-8"))["receipt"]
            ut_both = w_both["ut_verification"]["receipt"]
            comp_both = w_both["compile_verification"]["receipt"]
            self.assertEqual(ut_both["env_summary"].get("partial_coverage_detected"), False)
            self.assertEqual(
                review_change(
                    change_id="r9-both-direct", source_commit=parent, patch_text=patch,
                    invoked_by="W01", test_receipts={"compile": comp_both, "test": ut_both},
                )["status"],
                "passed",
            )

            for tag, args in (("once", [smoke]), ("smoke_twice", [smoke, smoke]), ("biz_twice", [biz, biz])):
                st = root / f"st_{tag}"
                res_bad = _run_linkage(
                    base, parent, patch, st, f"r9-{tag}",
                    ut_command=[sys.executable, "-B", "-m", "unittest", "-v", *args],
                )
                self.assertFalse(res_bad["ok"], f"{tag} must be rejected")
                w_bad = json.loads(next(st.rglob("W01_dev.attempt-*.json")).read_text(encoding="utf-8"))["receipt"]
                ut_bad = w_bad["ut_verification"]["receipt"]
                self.assertTrue(ut_bad["env_summary"].get("partial_coverage_detected"))
                self.assertEqual(
                    review_change(
                        change_id=f"r9-{tag}-direct", source_commit=parent, patch_text=patch,
                        invoked_by="W01", test_receipts={"compile": comp_both, "test": ut_bad},
                    )["status"],
                    "blocked",
                )


if __name__ == "__main__":
    unittest.main()
