# SPDX-License-Identifier: MulanPSL-2.0
"""Keep pytest configuration and tracked-module discovery consistent."""
import importlib.util
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_p19_round11_linkage as fixture
from evals import linkage_runner as runner


class ProjectSelection(unittest.TestCase):
    def setUp(self):
        self.case = fixture.TestProjectExecution()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def test_option_values_are_not_paths(self):
        for flag, value in (("--tb", "short"), ("--color", "no"), ("--durations", "10"),
                            ("--import-mode", "importlib"), ("--capture", "fd")):
            for opts in (f"{flag} {value}", f"{flag}={value}"):
                with self.subTest(opts=opts):
                    self.case.write("pytest.ini", f"[pytest]\naddopts = {opts}\n")
                    cfg = runner._parse_project_pytest_config(self.case.repo)
                    self.assertEqual(cfg["declared_targets"], [])
                    self.assertEqual(runner._discover_project_unit_tests(self.case.repo), ([], None))
                    self.case.write("pytest.ini", f"[pytest]\naddopts = {opts} qa/missing.py\n")
                    cfg = runner._parse_project_pytest_config(self.case.repo)
                    self.assertEqual(cfg["declared_targets"], ["qa/missing.py"])
                    self.assertIsNotNone(runner._discover_project_unit_tests(self.case.repo)[1])

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires pytest")
    def test_python_globs_with_and_without_defaults(self):
        self.case.write("qa/check_item.py", """
            from probe import record
            def test_item():
                record('project')
                assert False
        """)
        for i, pattern in enumerate(("check_*", "check_*.p[y]", "qa/check_?tem.*")):
            if i == 1:
                self.case.write("test_basic.py", "from probe import record\ndef test_basic(): record('basic')\n")
            with self.subTest(pattern=pattern):
                self.case.write("pytest.ini", f"[pytest]\naddopts = --tb short\npython_files = {pattern}\n")
                report, calls = self.case.invoke(expected=1)
                self.assertCountEqual(calls, ["project", "basic"] if i else ["project"])
                self.assertEqual(report["failed_test_ids"], ["qa/check_item.py::test_item"])
                self.assertFalse(runner._evaluate_project_ut_summary(report, report["expected_files"])[0])
