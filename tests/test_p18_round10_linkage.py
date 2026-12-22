#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Project UT discovery and instance coverage on real local Git replays."""
from __future__ import annotations

from collections import Counter
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.linkage_runner import run_end_to_end_linkage


def _git_env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_ALLOW_PROTOCOL="", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_TERMINAL_PROMPT="0")
    return env


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], env=_git_env(), encoding="utf-8",
    ).strip()


class TestRound10Linkage(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="ubbot-linkage-r10-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.trace = self.root / "executions"
        _git(self.repo, "init", "-q")
        _git(self.repo, "config", "user.name", "Test Dev")
        _git(self.repo, "config", "user.email", "dev@example.com")
        _git(self.repo, "config", "core.autocrlf", "false")
        self.write(".gitignore", "__pycache__/\n.pytest_cache/\n")
        self.source = "/* SPDX-License-Identifier: GPL-2.0 */\nint ub_init(void) { return 0; }\n"
        self.write("driver.c", self.source)
        self.write("probe.py", f"""
            import os
            from pathlib import Path

            def check(label, required=False):
                with Path({str(self.trace)!r}).open("a", encoding="utf-8") as stream:
                    print(os.getpid(), label, file=stream)
                source = Path("driver.c").read_text(encoding="utf-8")
                assert ("return 1;" if required else "ub_init") in source
        """)

    def write(self, relative: str, content: str) -> None:
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(content).lstrip("\n"), encoding="utf-8", newline="\n")

    def freeze(self) -> None:
        _git(self.repo, "add", ".")
        _git(self.repo, "commit", "-qm", "Add project tests")
        self.parent = _git(self.repo, "rev-parse", "HEAD")

    def run_case(self, tag: str, value: int, *args: str) -> tuple[dict, dict, list[list[str]]]:
        target = self.root / f"target-{tag}"
        shutil.copytree(self.repo, target)
        (target / "driver.c").write_text(
            self.source.replace("return 0;", f"return {value};"), encoding="utf-8", newline="\n",
        )
        _git(target, "commit", "-qam", "ub: ubase: adjust return value", "-m",
             "Signed-off-by: Test Dev <dev@example.com>")
        patch = _git(target, "format-patch", "-1", "--stdout", "HEAD") + "\n"
        target_tree = _git(target, "rev-parse", "HEAD^{tree}")
        self.trace.write_bytes(b"")
        state = self.root / f"state-{tag}"
        result = run_end_to_end_linkage(
            state_root=state, project_name="kernel", change_id=tag,
            base_repo_dir=self.repo, base_commit=self.parent, patch_text=patch,
            series_for_delivery=[{"patch_id": "P1", "patch_text": patch, "depends_on": []}],
            initial_symptom={"title": "ub_init"}, oracle_materials={}, requested_artifacts=[],
            source_repo="fork/kernel", source_branch="feat/linkage", upstream_repo="openeuler/kernel",
            target_branch="OLK-6.6", pr_title="ub: ubase: adjust return value",
            pr_purpose="Exercise project UT coverage", recheck_requested=True,
            ut_command=[sys.executable, "-B", "-m", *args] if args else None,
        )
        w01 = json.loads(next(state.rglob("W01_dev.attempt-*.json")).read_text(encoding="utf-8"))["receipt"]
        ut = w01["ut_verification"]["receipt"]
        self.assertEqual(w01["compile_verification"]["status"], "passed")
        self.assertEqual(ut["target_tree"], target_tree)
        self.assertTrue(ut["env_summary"]["tree_verified"])
        groups: dict[str, list[str]] = {}
        for line in self.trace.read_text(encoding="utf-8").splitlines():
            pid, label = line.split(maxsplit=1)
            groups.setdefault(pid, []).append(label)
        return result, ut["env_summary"], list(groups.values())

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is required")
    def test_direct_testpaths_file_is_an_initial_collection_target(self) -> None:
        self.write("pytest.ini", '[pytest]\ntestpaths = tests "qa checks/regression.py"\n')
        self.write("tests/test_api.py", """
            from probe import check

            def test_init():
                check("api")
        """)
        self.write("qa checks/regression.py", """
            from probe import check

            def test_init():
                check("regression", required=True)
        """)
        self.freeze()

        good, receipt, trace = self.run_case("direct-full", 1, "pytest", "-p", "no:cacheprovider", "-q")
        self.assertTrue(good["ok"], receipt)
        self.assertTrue(receipt["explicit_coverage_complete"])
        self.assertEqual(trace, [["api", "regression"], ["api", "regression"]])
        bad, receipt, trace = self.run_case("direct-bad", 2)
        self.assertFalse(bad["W05_executed"])
        self.assertEqual(bad["stages"]["W01"]["status"], "failed")
        self.assertEqual(trace, [["api", "regression"]])
        self.assertEqual(receipt["failed_test_ids"], ["qa checks/regression.py::test_init"])

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is required")
    def test_same_pytest_ids_from_two_configurations_execute_both_instances(self) -> None:
        self.write("pytest.ini", "[pytest]\naddopts = --board=device\n")
        self.write("conftest.py", """
            def pytest_addoption(parser):
                parser.addoption("--board", default="host")

            def pytest_generate_tests(metafunc):
                board = metafunc.config.getoption("board")
                secondary = "uplink" if board == "device" else "loopback"
                metafunc.parametrize("board, port", [(board, "mgmt"), (board, secondary)], ids=["mgmt", secondary])
        """)
        self.write("test_port.py", """
            from probe import check

            def test_port(board, port):
                check(f"{board}/{port}", required=(board, port) == ("device", "mgmt"))
        """)
        self.freeze()
        for value in (1, 2):
            with self.subTest(value=value):
                result, receipt, trace = self.run_case(f"port-{value}", value)
                self.assertEqual(result["W05_executed"], value == 1, receipt)
                self.assertEqual(trace, [["device/mgmt", "device/uplink"], ["host/mgmt", "host/loopback"]])
                instances = receipt["executed_test_instances"]
                self.assertEqual(len({item["canon_key"] for item in instances}), 4)
                self.assertEqual(receipt["failed_test_ids"], [] if value == 1 else ["test_port.py::test_port[mgmt]"])

    def test_load_tests_preserves_instance_attributes_and_multiplicity(self) -> None:
        self.write("test_device.py", """
            import unittest
            from probe import check

            class DeviceCase(unittest.TestCase):
                __slots__ = ("mode",)

                def test_mode(self):
                    mode = getattr(self, "mode", "host")
                    check(mode, required=mode == "device")

            def load_tests(loader, tests, pattern):
                for _ in range(2):
                    case = DeviceCase("test_mode")
                    case.mode = "device"
                    tests.addTest(case)
                return tests
        """)
        self.freeze()
        for value in (1, 2):
            with self.subTest(value=value):
                result, receipt, trace = self.run_case(f"attr-{value}", value)
                self.assertEqual(result["W05_executed"], value == 1, receipt)
                self.assertEqual(Counter(label for group in trace for label in group), {"host": 1, "device": 2})
                self.assertEqual(len(receipt["failed_test_ids"]), 0 if value == 1 else 2)

    def install_bound_cases(self, members: str) -> None:
        self.write("tests/__init__.py", "")
        self.write("tests/boards.py", """
            import unittest
            from probe import check

            class Board:
                def __init__(self, mode):
                    self.mode = mode

                def verify(self):
                    check(self.mode, required=self.mode == "device")

            class BoardCase(unittest.FunctionTestCase):
                def __init__(self, mode, label="shared"):
                    super().__init__(Board(mode).verify)
                    self.label = label

                def id(self):
                    return "board." + self.label
        """)
        self.write("tests/test_board.py", f"""
            import unittest
            from .boards import BoardCase

            def host():
                return BoardCase("host", "shared")

            def device():
                return BoardCase("device", "shared")

            def alternate_device():
                return BoardCase("device", "alternate")

            def load_tests(loader, tests, pattern):
                return unittest.TestSuite([{members}])
        """)
        self.freeze()

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is required")
    def test_bound_methods_keep_state_and_explicit_id_without_implicit_runtest(self) -> None:
        self.install_bound_cases("device(), host(), alternate_device()")
        for value in (1, 2):
            with self.subTest(value=value):
                result, receipt, trace = self.run_case(f"bound-{value}", value)
                self.assertEqual(result["W05_executed"], value == 1, receipt)
                self.assertEqual(trace, [["device", "host", "device"]])
                instances = receipt["executed_test_instances"]
                self.assertEqual(len({item["canon_key"] for item in instances}), 3)
                self.assertEqual(len(receipt["failed_test_ids"]), 0 if value == 1 else 2)

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is required")
    def test_explicit_unittest_distinguishes_same_id_and_supplement_coverage(self) -> None:
        self.install_bound_cases("device()")
        good, receipt, trace = self.run_case("device", 1, "unittest", "tests.test_board.device")
        self.assertTrue(good["ok"], receipt)
        self.assertEqual(trace, [["device"], ["device"]])
        self.assertTrue(receipt["explicit_coverage_complete"])
        self.assertTrue(receipt["combined_coverage_complete"])

        partial, receipt, trace = self.run_case("host", 1, "unittest", "tests.test_board.host")
        self.assertFalse(partial["W05_executed"])
        self.assertEqual(trace, [["host"], ["device"]])
        self.assertTrue(receipt["partial_coverage_detected"])
        self.assertFalse(receipt["explicit_coverage_complete"])
        self.assertTrue(receipt["combined_coverage_complete"])
        self.assertTrue(receipt["native_verification_passed"])
        self.assertEqual(receipt["missing_from_native_ids"], ["board.shared"])
        self.assertEqual(len(receipt["missing_from_explicit_ids"]), 1)
        explicit, supplement = receipt["explicit_executed_test_instances"], receipt["native_executed_test_instances"]
        self.assertNotEqual(explicit[0]["canon_key"], supplement[0]["canon_key"])

        bad, receipt, trace = self.run_case("host-bad", 2, "unittest", "tests.test_board.host")
        self.assertFalse(bad["W05_executed"])
        self.assertEqual(trace, [["host"], ["device"]])
        self.assertEqual(receipt["explicit_executed_test_instances"][0]["outcome"], "passed")
        self.assertEqual(receipt["native_executed_test_instances"][0]["outcome"], "failure")

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is required")
    def test_explicit_pytest_config_can_change_fixture_with_same_params_and_id(self) -> None:
        self.write("conftest.py", """
            import pytest

            def pytest_addoption(parser):
                parser.addoption("--board", default="device")

            @pytest.fixture
            def board(request):
                return request.config.getoption("board")
        """)
        self.write("test_driver.py", """
            import pytest
            from probe import check

            @pytest.mark.parametrize("port", ["mgmt"])
            def test_port(board, port):
                check(f"{board}/{port}", required=board == "device")
        """)
        self.freeze()
        command = ("pytest", "-p", "no:cacheprovider", "-q")
        good, receipt, trace = self.run_case("pytest-device", 1, *command)
        self.assertTrue(good["ok"], receipt)
        self.assertEqual(trace, [["device/mgmt"], ["device/mgmt"]])
        different, receipt, trace = self.run_case("pytest-host", 1, *command, "--board=host")
        self.assertFalse(different["W05_executed"])
        self.assertEqual(trace, [["host/mgmt"], ["device/mgmt"]])
        self.assertFalse(receipt["explicit_coverage_complete"])
        self.assertTrue(receipt["combined_coverage_complete"])
        self.assertEqual(receipt["missing_from_native_ids"], receipt["missing_from_explicit_ids"])


if __name__ == "__main__":
    unittest.main()
