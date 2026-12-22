# SPDX-License-Identifier: MulanPSL-2.0
"""Regression coverage for pytest basename, path, and scope semantics."""
import importlib.util
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_p18_round10_linkage as fixture


@unittest.skipUnless(importlib.util.find_spec("pytest"), "requires pytest")
class ConfiguredDiscovery(unittest.TestCase):
    def setUp(self):
        self.fx = fixture.TestRound10Linkage()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()

    def check_both(self):
        self.fx.freeze()
        for result in (1, 2):
            with self.subTest(result=result):
                row, report, trace = self.fx.run_case("sample" + str(result), result)
                self.assertEqual(row["W05_executed"], result == 1, row)
                self.assertEqual(row["ok"], result == 1)
                self.assertEqual(trace, [["price"]])
                self.assertEqual(report["total_tests_run"], 1)
                self.assertEqual(report["effective_passed_tests_run"], int(result == 1))
                self.assertEqual(len(report["discovered_test_files"]), 1)

    def test_broad_scope(self):
        self.fx.write("pytest.ini", "[pytest]\npython_files = *.py\ntestpaths = qa\n")
        self.fx.write("qa/prices.py", "from probe import check\ndef test_value(): check('price', True)")
        self.fx.write("qa/utils.py", "def double(n): return n*2")
        self.fx.write("other/prices.py", "def test_excluded_by_scope(): assert False")
        self.check_both()

    def test_relative_path_glob_matches_nested_modules(self):
        self.fx.write("pytest.ini", "[pytest]\npython_files = qa/check_*\n")
        self.fx.write("core/qa/check_value.py", "from probe import check\ndef test_value(): check('price', True)")
        self.fx.write("core/notqa/check_value.py", "def test_excluded_by_glob(): assert False")
        self.check_both()
