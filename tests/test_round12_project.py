# SPDX-License-Identifier: MulanPSL-2.0
"""Exercise W01 collection and explicit commands on real, isolated Git trees."""
import importlib.util
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_p18_round10_linkage as fixture


@unittest.skipUnless(importlib.util.find_spec("pytest"), "requires pytest")
class ProjectExecution(unittest.TestCase):
    def setUp(self):
        self.project = fixture.TestRound10Linkage()
        self.addCleanup(self.project.doCleanups)
        self.project.setUp()

    def verify(self, tag, value=1, *args):
        outcome, env, calls = self.project.run_case(tag, value, *args)
        receipt = next((self.project.root / f"state-{tag}").rglob("W01_dev.attempt-*.json"))
        result = json.loads(receipt.read_bytes())["receipt"]["ut_verification"]
        return outcome, result, env, calls

    def assert_stopped(self, outcome, result):
        self.assertFalse(outcome["W05_executed"])
        self.assertNotIn("W02", outcome["stages"])
        self.assertEqual(outcome["overall_status"], "blocked_w01_verification_failed")
        self.assertEqual(result["status"], "failed")
        self.assertNotEqual(result["receipt"]["exit_code"], 0)

    def test_unresolved_only_target_is_not_pending(self):
        self.project.write("pytest.ini", "[pytest]\naddopts = qa/prices.py::test_bulk\n")
        self.project.freeze()
        outcome, result, env, calls = self.verify("only-missing")
        self.assert_stopped(outcome, result)
        self.assertEqual(calls, [])
        self.assertEqual(env["pytest_raw_exit_code"], 4)
        self.assertIn("qa/prices.py", env["import_errors"]["<project>"].replace("\\", "/"))

    def test_native_import_identity_for_twins(self):
        self.project.write("pyproject.toml", '[tool.pytest.ini_options]\naddopts = "--import-mode importlib"\n')
        for label in ("left", "right"):
            self.project.write(f"tests/{label}/test_item.py", f"""
                from probe import check
                def test_price():
                    check("{label}", required={label == 'right'})
            """)
        self.project.freeze()
        ok, result, env, calls = self.verify("twins")
        self.assertTrue(ok["ok"], result)
        self.assertEqual(env["total_tests_run"], 2)
        self.assertCountEqual([entry for group in calls for entry in group], ["left", "right"])
        failed, result, env, _ = self.verify("twins-fail", 2)
        self.assert_stopped(failed, result)
        self.assertEqual(env["failed_test_ids"], ["tests/right/test_item.py::test_price"])

    def test_zero_execution_stops_in_w01(self):
        self.project.freeze()
        outcome, result, env, _ = self.verify("empty", 1, "unittest", "discover")
        self.assert_stopped(outcome, result)
        self.assertEqual(env["explicit_command_ran_count"], 0)
        if sys.version_info >= (3, 12):
            self.assertEqual(env["explicit_command_exit_code"], 5)

    def test_explicit_file_outside_defaults_needs_real_complete_execution(self):
        self.project.write("qa/prices.py", """
            from probe import check
            def test_first(): check("first")
            def test_second(): check("second", required=True)
        """)
        self.project.freeze()
        cmd = ("pytest", "-p", "no:cacheprovider", "-q")
        empty, result, env, calls = self.verify("collect", 1, *cmd, "--collect-only", "qa/prices.py")
        self.assert_stopped(empty, result)
        self.assertEqual(env["explicit_command_ran_count"], 0)
        self.assertEqual(calls, [])
        partial, result, env, _ = self.verify("one", 1, *cmd, "qa/prices.py::test_first")
        self.assert_stopped(partial, result)
        self.assertTrue(env["partial_coverage_detected"])
        ok, result, env, calls = self.verify("both", 1, *cmd, "qa/prices.py")
        self.assertTrue(ok["ok"], result)
        self.assertEqual(env["total_tests_run"], 2)
        self.assertEqual(calls, [["first", "second"], ["first", "second"]])
        failed, result, env, _ = self.verify("failure", 2, *cmd, "qa/prices.py")
        self.assert_stopped(failed, result)
        self.assertEqual(env["failed_test_ids"], ["qa/prices.py::test_second"])
