#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Project test selection and execution receipts from isolated interpreters."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evals import linkage_runner as runner


needs_pytest = unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest required")


class TestProjectExecution(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="ubbot-r11-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.log = self.root / "trace"
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("GIT_", "PYTEST_", "_UBBOT_", "PYTHONPATH"))}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="",
                   GIT_TERMINAL_PROMPT="0", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                   PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
        # Restoring the whole process environment on Windows can drop empty
        # Git config values. Isolate only the children started by this fixture.
        self.child_env = env
        subprocess.run(["git", "init", "-q"], cwd=self.repo, env=self.child_env, check=True)
        self.write("probe.py", f"""
            def record(value):
                with open({str(self.log)!r}, 'a', encoding='utf-8') as stream:
                    print(value, file=stream)
        """)

    def write(self, name, body):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body), encoding="utf-8", newline="\n")

    def invoke(self, *args, fallback=False, expected=0, expected_errors=(), **env):
        self.log.write_bytes(b"")
        report = self.root / "report.json"
        report.write_text("{}", encoding="utf-8")
        explicit_pytest = bool(args and args[0] == "pytest")
        mode = "EXPLICIT" if args else "UT"
        env[f"_UBBOT_{mode}_REPORT_PATH"] = str(report)
        env[f"_UBBOT_{mode}_REPORT_NONCE"] = "round11"
        if not args:
            subprocess.run(["git", "add", "."], cwd=self.repo, env=self.child_env, check=True)
            files, command = runner._discover_project_unit_tests(self.repo)
            self.assertIsNotNone(command)
            env["_UBBOT_UT_CONFIG_JSON"] = json.dumps(runner._parse_project_pytest_config(self.repo))
            source = runner._PROJECT_UT_HARNESS_SRC
            args = files
        elif explicit_pytest:
            source = runner._EXPLICIT_PYTEST_SIDEBAND_SRC
            env["PYTHONPATH"] = str(self.root)
            args = ["-m", "pytest", "-p", "sideband", "-p", "no:cacheprovider", "-q", *args[1:]]
        else:
            source = runner._EXPLICIT_UNITTEST_SIDEBAND_SRC
        script = self.root / "sideband.py"
        script.write_text(source, encoding="utf-8")
        cmd = [sys.executable, "-B"]
        if fallback:
            cmd.append("-S")
        if not explicit_pytest:
            cmd.append(str(script))
        proc = subprocess.run([*cmd, *args], cwd=self.repo, env={**self.child_env, **env},
                              capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(proc.returncode, expected, proc.stderr + proc.stdout)
        data = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(data["nonce"], "round11")
        self.assertCountEqual(data["import_errors"], expected_errors)
        if fallback:
            self.assertEqual(data["runner_backend"], "unittest_fallback")
        return data, self.log.read_text(encoding="utf-8").splitlines()

    def reconcile(self, report, explicit):
        ok, fields = runner._evaluate_project_ut_summary(report, report["expected_files"])
        self.assertTrue(ok, fields)
        return runner._reconcile_explicit_ut(runner._explicit_ut_entries(explicit), explicit, report, fields)

    @needs_pytest
    def test_positional_targets_override_testpaths_and_keep_default_cases(self):
        self.write("pytest.ini", """
            [pytest]
            testpaths = other
            addopts = tests "custom checks/channel.py::test_read"
        """)
        self.write("tests/test_main.py", "from probe import record\ndef test_main(): record('main')")
        self.write("custom checks/channel.py", """
            from probe import record
            def test_read():
                record('read')
                assert False
            def test_write(): record('write')
        """)
        self.write("other/test_extra.py", "from probe import record\ndef test_extra(): record('extra')")
        data, trace = self.invoke(expected=1)
        self.assertEqual(trace[:2], ["main", "read"])
        self.assertCountEqual(trace, ["main", "read", "extra", "write"])
        self.assertEqual(data["failed_test_ids"], ["custom checks/channel.py::test_read"])
        self.assertEqual(data["test_sources_by_id"]["custom checks/channel.py::test_read"], "project_pytest")
        self.assertEqual(data["test_sources_by_id"]["other/test_extra.py::test_extra"], "default_pytest")

    @needs_pytest
    def test_missing_initial_target_blocks_despite_passing_defaults(self):
        self.write("pytest.ini", "[pytest]\naddopts = test_base.py qa/missing.py\n")
        self.write("test_base.py", "from probe import record\ndef test_base(): record('base')")
        report, trace = self.invoke(expected=1, expected_errors=("<project>",))
        self.assertEqual(trace, ["base"])
        self.assertEqual(report["pytest_raw_exit_code"], 4)
        self.assertIn("qa/missing.py", report["import_errors"]["<project>"].replace("\\", "/"))
        self.assertFalse(runner._evaluate_project_ut_summary(report, report["expected_files"])[0])

    @needs_pytest
    def test_first_eligible_config_controls_options_and_patterns(self):
        self.write("tox.ini", "[pytest]\naddopts = --mode=shadow\npython_files = hidden.py")
        self.write("hidden.py", "def test_shadow(): assert False")
        self.write("pyproject.toml", '[tool.pytest.ini_options]\naddopts = "--mode=active"')
        self.write("conftest.py", "def pytest_addoption(parser): parser.addoption('--mode', default='base')")
        self.write("test_options.py", """
            from probe import record
            def test_mode(pytestconfig):
                value = pytestconfig.getoption('mode')
                record(value)
                assert value != 'active'
        """)
        data, trace = self.invoke(expected=1)
        self.assertEqual(trace, ["active", "base"])
        self.assertEqual(data["failures"], 1)
        self.write("pytest.ini", "")
        data, trace = self.invoke()
        self.assertEqual(trace, ["base"])
        self.assertEqual(data["expected_files"], ["test_options.py"])

    @needs_pytest
    def test_timedelta_parameters_preserve_value_across_interpreters(self):
        self.write("test_time.py", """
            import os
            import pytest
            from datetime import timedelta
            from probe import record
            offset = int(os.getenv('DELAY_OFFSET', '0'))
            @pytest.mark.parametrize('delay', [timedelta(days=-1, microseconds=3 + offset),
                                                timedelta(days=-1, microseconds=4)], ids=['a', 'b'])
            def test_duration(delay): record(delay.microseconds)
        """)
        report, trace = self.invoke()
        explicit, other = self.invoke("pytest")
        self.assertEqual(trace, ["3", "4"])
        self.assertEqual(trace, other)
        self.assertTrue(self.reconcile(report, explicit)["explicit_coverage_complete"])
        changed, trace = self.invoke("pytest", DELAY_OFFSET="1")
        self.assertEqual(trace, ["4", "4"])
        self.assertEqual(self.reconcile(report, changed)["missing_from_explicit_ids"],
                         ["test_time.py::test_duration[a]"])

    def test_suite_cannot_claim_a_member_it_did_not_run(self):
        self.write("test_short.py", """
            import unittest
            from probe import record
            class ShortSuite(unittest.TestSuite):
                def run(self, result, debug=False):
                    next(iter(self))(result)
                    return result
            def check(): record('ran')
            def load_tests(loader, tests, pattern):
                return ShortSuite([unittest.FunctionTestCase(check) for _ in range(2)])
        """)
        for fallback in (True, False):
            report, trace = self.invoke(fallback=fallback, expected=1)
            self.assertEqual(trace, ["ran"])
            self.assertEqual(report["total_tests_run"], 1)
            self.assertEqual(len(report["planned_test_ids"]), 2)
            self.assertEqual(len(report["unexecuted_test_ids"]), 1)
            self.assertFalse(runner._evaluate_project_ut_summary(report, report["expected_files"])[0])

    def test_namedtuple_instances_with_shared_id(self):
        self.write("test_profiles.py", """
            import unittest
            from typing import NamedTuple
            from probe import record
            class Profile(NamedTuple):
                channels: tuple
            class Port(unittest.TestCase):
                def __init__(self, methodName='runTest'):
                    super().__init__(methodName)
                    self.profile = Profile(('a', 1))
                def test_channel(self):
                    record(self.profile.channels[1])
            def alternate():
                case = Port('test_channel')
                case.profile = Profile(('a', 2))
                return case
            def load_tests(loader, tests, pattern):
                return unittest.TestSuite([alternate(), tests, alternate()])
        """)
        explicit, trace = self.invoke("discover")
        self.assertEqual(trace, ["2", "1", "2"])
        partial, trace = self.invoke("test_profiles.alternate")
        self.assertEqual(trace, ["2"])
        for fallback in (True, False):
            report, trace = self.invoke(fallback=fallback)
            self.assertCountEqual(trace, ["2", "1", "2"])
            self.assertEqual(len(set(report["planned_canon_by_cid"].values())), 2)
            self.assertTrue(self.reconcile(report, explicit)["explicit_coverage_complete"])
            self.assertEqual(len(self.reconcile(report, partial)["missing_from_explicit_ids"]), 2)

    def test_nested_suite_runs_in_context_and_accounts_in_execution_order(self):
        self.write("test_wrapped.py", """
            import unittest
            import os
            from probe import record
            class Scope(unittest.TestSuite):
                def run(self, result, debug=False):
                    record('enter')
                    self._tests.reverse()
                    os.environ['INSIDE_SCOPE'] = 'yes'
                    try:
                        return super().run(result, debug)
                    finally:
                        del os.environ['INSIDE_SCOPE']
                        record('leave')
            def verify():
                record(os.getenv('INSIDE_SCOPE', 'outside'))
                assert not os.getenv('EXPECT_FAILURE')
            def prepare(): record('prepare')
            def plain(): return unittest.FunctionTestCase(verify)
            def load_tests(loader, tests, pattern):
                return unittest.TestSuite([Scope([plain(), unittest.FunctionTestCase(prepare)])])
        """)
        expected = ["enter", "prepare", "yes", "leave"]
        explicit, trace = self.invoke("discover")
        self.assertEqual(trace, expected)
        plain, trace = self.invoke("test_wrapped.plain")
        self.assertEqual(trace, ["outside"])
        for fallback in (True, False):
            report, trace = self.invoke(fallback=fallback)
            self.assertEqual(trace, expected)
            self.assertTrue(self.reconcile(report, explicit)["explicit_coverage_complete"])
            self.assertEqual(len(self.reconcile(report, plain)["missing_from_explicit_ids"]), 2)
            report, trace = self.invoke(fallback=fallback, expected=1, EXPECT_FAILURE="1")
            self.assertEqual(trace, expected)
            self.assertEqual(report["failed_test_ids"], report["executed_test_ids"][1:])
            self.assertEqual(report["failures"], 1)


if __name__ == "__main__":
    unittest.main()
