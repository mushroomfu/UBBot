# SPDX-License-Identifier: MulanPSL-2.0
"""Leading recursive globs include the project root."""
import importlib.util
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_p18_round10_linkage as fixture
from evals import linkage_runner


class TestRecursiveGlobs(unittest.TestCase):
    def test_anchor_and_nested_suffix(self):
        for pattern, filename, want in (
            ("**/check_*.py", "check_vl.py", True),
            ("**/check_*.py", "qa/kernel/check_vl.py", True),
            ("**/qa/check_*.py", "qa/check_vl.py", True),
            ("qa/check_*.py", "userspace/qa/check_vl.py", True),
            ("**/qa/check_*.py", "userspace/notqa/check_vl.py", False),
            ("**/check_*.py", "qa/precheck_vl.py", False),
        ):
            with self.subTest(pattern=pattern, filename=filename):
                found = linkage_runner._matches_file_pattern(filename, Path(filename).name, pattern)
                self.assertIs(found, want)

    @unittest.skipUnless(importlib.util.find_spec("pytest"), "requires pytest")
    def test_root_and_nested_run_on_both_trees(self):
        case = fixture.TestRound10Linkage()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.write("pytest.ini", "[pytest]\npython_files = **/check_*.py\n")
        for module, where, required in (("check_root.py", "root", True), ("qa/check_sub.py", "sub", False)):
            case.write(module, f"from probe import check\ndef test_value(): check('{where}', {required})")
        case.freeze()
        for n in (1, 2):
            res, env, trace = case.run_case(f"round15-{n}", n)
            self.assertEqual(res["ok"], n == 1)
            self.assertEqual(res["W05_executed"], n == 1)
            self.assertCountEqual([label for calls in trace for label in calls], ["root", "sub"])
            self.assertEqual(env["total_tests_run"], 2)
            self.assertEqual(env["failed_test_ids"], [] if n == 1 else ["check_root.py::test_value"])
