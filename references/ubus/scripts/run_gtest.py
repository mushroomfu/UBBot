#!/usr/bin/env python3
"""
Gtest test runner and coverage reporter

This script runs Gtest tests and generates coverage reports.
"""

import os
import hashlib
import shutil
import sys
import json
import argparse
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Any
from datetime import datetime


def _stage_timeout(env_name: str, default_seconds: int) -> int:
    """Per-stage wall-clock budget (env-overridable). A hung test binary or
    an interactive cmake prompt used to block the runner forever with no
    report produced."""
    raw = os.environ.get(env_name, "")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default_seconds
    return value if value > 0 else default_seconds


CMAKE_TIMEOUT = lambda: _stage_timeout("UB_GTEST_CMAKE_TIMEOUT", 600)
MAKE_TIMEOUT = lambda: _stage_timeout("UB_GTEST_MAKE_TIMEOUT", 1800)
TEST_TIMEOUT = lambda: _stage_timeout("UB_GTEST_TEST_TIMEOUT", 600)
COVERAGE_TIMEOUT = lambda: _stage_timeout("UB_GTEST_COVERAGE_TIMEOUT", 600)





class GtestTestRunner:
    """Run Gtest tests and generate coverage reports"""

    def __init__(self, test_dir: str, coverage_threshold: int = 80):
        self.test_dir = Path(test_dir)
        self.build_dir = self.test_dir / 'build'
        self.coverage_threshold = coverage_threshold
        self.results = {
            "timestamp": datetime.now().isoformat(),
            "test_directory": str(test_dir),
            "build_status": None,
            "test_results": {
                "total": 0,
                "passed": 0,
                "failed": 0,
                "skipped": 0,
                "test_cases": [],
                "exit_codes": {},
                "exit_code": 1
            },
            "coverage": {
                "enabled": False,
                "line_coverage": None,
                # branch/function numbers are never collected (only LF/LH are
                # parsed): writing 0.0 was indistinguishable from a measured 0%.
                "function_coverage": None,
                "branch_coverage": None,
                "meets_threshold": False,
                "uncovered_files": []
            }
        }

    def compile_tests(self) -> bool:
        """Compile test program"""
        print("Compiling tests...")

        try:
            self.build_dir.mkdir(parents=True, exist_ok=True)

            try:
                cmake_result = subprocess.run(
                    ["cmake", ".."],
                    cwd=self.build_dir,
                    capture_output=True,
                    text=True,
                    # Remote/build output may carry non-locale bytes: without
                    # an explicit decode, cp936/cp1252 hosts raise inside the
                    # reader thread and a SUCCESSFUL build is recorded failed.
                    encoding="utf-8",
                    errors="replace",
                    timeout=CMAKE_TIMEOUT(),
                )
            except subprocess.TimeoutExpired:
                print(f"CMake configuration timed out after {CMAKE_TIMEOUT()}s")
                self.results["build_status"] = "failed"
                return False

            if cmake_result.returncode != 0:
                print(f"CMake configuration failed: {cmake_result.stderr}")
                self.results["build_status"] = "failed"
                return False

            try:
                make_result = subprocess.run(
                    ["make"],
                    cwd=self.build_dir,
                    capture_output=True,
                    text=True,
                    # Remote/build output may carry non-locale bytes: without
                    # an explicit decode, cp936/cp1252 hosts raise inside the
                    # reader thread and a SUCCESSFUL build is recorded failed.
                    encoding="utf-8",
                    errors="replace",
                    timeout=MAKE_TIMEOUT(),
                )
            except subprocess.TimeoutExpired:
                print(f"Make timed out after {MAKE_TIMEOUT()}s")
                self.results["build_status"] = "failed"
                return False

            if make_result.returncode != 0:
                print(f"Make failed: {make_result.stderr}")
                self.results["build_status"] = "failed"
                return False

            print("Tests compiled successfully")
            self.results["build_status"] = "success"
            return True

        except Exception as e:
            print(f"Compilation error: {str(e)}")
            self.results["build_status"] = "failed"
            return False

    def run_tests(self) -> bool:
        """Run every test executable and aggregate the results."""
        print("Running tests...")

        results = self.results["test_results"]
        exit_codes = {}
        results["exit_codes"] = exit_codes
        results["exit_code"] = 1

        execs = self._find_test_executable()
        if not execs:
            print("Test executable not found (expected *_test in build directory)")
            return False

        if not self._clean_previous_results():
            return False
        tests_ok = True

        for test_executable in execs:
            binary_key = test_executable.relative_to(self.build_dir).as_posix()
            xml_name = hashlib.sha256(binary_key.encode("utf-8")).hexdigest()[:16]
            xml_output = self.build_dir / f"test_results_{xml_name}.xml"
            print(f"Running test executable: {binary_key}")

            try:
                test_result = subprocess.run(
                    [str(test_executable), f"--gtest_output=xml:{xml_output}"],
                    cwd=self.build_dir,
                    capture_output=True,
                    text=True,
                    # Remote/build output may carry non-locale bytes: without
                    # an explicit decode, cp936/cp1252 hosts raise inside the
                    # reader thread and a SUCCESSFUL build is recorded failed.
                    encoding="utf-8",
                    errors="replace",
                    timeout=TEST_TIMEOUT(),
                )
            except subprocess.TimeoutExpired:
                print(
                    f"Test executable timed out after {TEST_TIMEOUT()}s: "
                    f"{binary_key}"
                )
                tests_ok = False
                exit_codes[binary_key] = 124
                continue
            except Exception as e:
                print(f"Test execution error for {binary_key}: {str(e)}")
                tests_ok = False
                exit_codes[binary_key] = 1
                continue

            exit_codes[binary_key] = test_result.returncode
            if test_result.returncode != 0:
                print(
                    f"Test executable failed: {binary_key} "
                    f"(exit {test_result.returncode})"
                )
                tests_ok = False

            if not xml_output.exists():
                print(f"Test result XML missing: {xml_output}")
                tests_ok = False
                continue

            counts_before = (
                results["total"],
                results["passed"],
                results["failed"],
                results["skipped"],
            )
            if not self._parse_test_results(xml_output, binary_key):
                tests_ok = False
                continue

            counts_after = (
                results["total"],
                results["passed"],
                results["failed"],
                results["skipped"],
            )
            binary_total = counts_after[0] - counts_before[0]
            binary_effective = (
                counts_after[1] - counts_before[1]
            ) + (
                counts_after[2] - counts_before[2]
            )
            if binary_total == 0:
                print(f"No test cases were executed by {binary_key}")
                tests_ok = False
            elif binary_effective == 0:
                print(
                    f"All test cases in {binary_key} were skipped "
                    "or disabled"
                )
                tests_ok = False

        results["exit_codes"] = exit_codes
        results["exit_code"] = next(
            (code for code in exit_codes.values() if code != 0),
            0,
        )

        if results["total"] == 0:
            print("No test cases were executed")
            tests_ok = False
        if results["passed"] + results["failed"] == 0:
            print("All test cases were skipped or disabled")
            tests_ok = False
        if results["failed"] != 0:
            tests_ok = False

        print(
            f"Tests completed: {results['passed']} passed, "
            f"{results['failed']} failed, {results['skipped']} skipped"
        )
        return tests_ok

    def _clean_previous_results(self) -> bool:
        """Remove stale test and coverage evidence before a new run."""
        try:
            for xml_file in self.build_dir.glob('test_results*.xml'):
                xml_file.unlink()

            coverage_info = self.build_dir / 'coverage.info'
            if coverage_info.exists():
                coverage_info.unlink()

            coverage_html = self.build_dir / 'coverage_html'
            if coverage_html.is_dir():
                shutil.rmtree(coverage_html)
            elif coverage_html.exists():
                coverage_html.unlink()

            for gcda_file in self.build_dir.rglob('*.gcda'):
                gcda_file.unlink()
        except OSError as e:
            print(f"Failed to clean previous results: {str(e)}")
            return False
        return True

    def _find_test_executable(self) -> List[Path]:
        """Find test executable"""
        # os.access(X_OK) is always True on Windows (no exec bit): keep the
        # filter for POSIX and accept every *_test file on Windows — a
        # non-executable leftover would fail at run time with the generic
        # execution error either way.
        execs = [
            path for path in self.build_dir.rglob("*_test")
            if path.is_file() and (os.name == "nt" or os.access(path, os.X_OK))
        ]
        return sorted(execs)

    def _parse_test_results(self, xml_file: Path, binary_name: str = "") -> bool:
        """Parse Gtest XML results and return whether parsing succeeded."""
        try:
            tree = ET.parse(xml_file)
            root = tree.getroot()

            for testsuite in root.findall('testsuite'):
                for testcase in testsuite.findall('testcase'):
                    test_name = testcase.get('name')
                    status = "passed"

                    failure = testcase.find('failure')
                    if failure is not None:
                        status = "failed"

                    skipped = testcase.find('skipped')
                    disabled = testcase.find('disabled')
                    if (
                        skipped is not None
                        or disabled is not None
                        or testcase.get('status') in ('skipped', 'notrun')
                        or testcase.get('disabled') == 'true'
                    ):
                        status = "skipped"

                    self.results["test_results"]["test_cases"].append({
                        "name": test_name,
                        "binary": binary_name,
                        "status": status,
                        "time": testcase.get('time', '0')
                    })

                    if status == "passed":
                        self.results["test_results"]["passed"] += 1
                    elif status == "failed":
                        self.results["test_results"]["failed"] += 1
                    else:
                        self.results["test_results"]["skipped"] += 1

            self.results["test_results"]["total"] = (
                self.results["test_results"]["passed"] +
                self.results["test_results"]["failed"] +
                self.results["test_results"]["skipped"]
            )
            return True

        except Exception as e:
            print(f"Error parsing test results: {str(e)}")
            return False

    def generate_coverage(self) -> bool:
        """Generate coverage report"""
        print("Generating coverage report...")

        try:
            try:
                coverage_result = subprocess.run(
                    ["make", "coverage"],
                    cwd=self.build_dir,
                    capture_output=True,
                    text=True,
                    # Remote/build output may carry non-locale bytes: without
                    # an explicit decode, cp936/cp1252 hosts raise inside the
                    # reader thread and a SUCCESSFUL build is recorded failed.
                    encoding="utf-8",
                    errors="replace",
                    timeout=COVERAGE_TIMEOUT(),
                )
            except subprocess.TimeoutExpired:
                print(f"Coverage generation timed out after {COVERAGE_TIMEOUT()}s")
                return False

            if coverage_result.returncode != 0:
                print("Coverage generation failed")
                return False

            if not self._parse_coverage_data():
                return False
            self.results["coverage"]["enabled"] = True
            print("Coverage report generated")
            return True

        except Exception as e:
            print(f"Coverage generation error: {str(e)}")

        return False

    def _parse_coverage_data(self) -> bool:
        """Parse coverage data"""
        coverage_info = self.build_dir / "coverage.info"

        if not coverage_info.exists():
            print("Coverage data missing: coverage.info")
            return False

        try:
            with open(coverage_info, 'r', encoding='utf-8') as f:
                content = f.read()

            lines = content.split('\n')
            total_lines = 0
            covered_lines = 0

            for line in lines:
                if line.startswith('LF:'):
                    total_lines += int(line.split(':')[1])
                elif line.startswith('LH:'):
                    covered_lines += int(line.split(':')[1])

            if total_lines > 0:
                self.results["coverage"]["line_coverage"] = (
                    covered_lines / total_lines * 100
                )
            else:
                print("Coverage data contains no lines")
                return False

            self.results["coverage"]["meets_threshold"] = (
                self.results["coverage"]["line_coverage"] >= self.coverage_threshold
            )
            return True

        except Exception as e:
            print(f"Error parsing coverage data: {str(e)}")
            return False

    def check_coverage_threshold(self, coverage_data: Dict[str, Any]) -> bool:
        """Check if coverage meets threshold"""
        return coverage_data.get("meets_threshold", False)

    def generate_test_report(self) -> str:
        """Generate test report"""
        report = []

        report.append("# Gtest Test Report\n")
        report.append(f"Generated: {self.results['timestamp']}\n")
        report.append(f"Test Directory: {self.results['test_directory']}\n")

        report.append("\n## Build Status\n")
        report.append(f"Status: {self.results['build_status']}\n")

        report.append("\n## Test Results\n")
        test_results = self.results["test_results"]
        report.append(f"Total: {test_results['total']}\n")
        report.append(f"Passed: {test_results['passed']}\n")
        report.append(f"Failed: {test_results['failed']}\n")
        report.append(f"Skipped: {test_results['skipped']}\n")

        if test_results['test_cases']:
            report.append("\n### Test Cases\n")
            for test_case in test_results['test_cases']:
                binary = test_case.get('binary', '')
                prefix = f"{binary}: " if binary else ""
                report.append(f"- {prefix}{test_case['name']}: {test_case['status']}\n")

        report.append("\n## Coverage\n")
        coverage = self.results["coverage"]
        if coverage["enabled"]:
            report.append(f"Line Coverage: {coverage['line_coverage']:.2f}%\n")
            report.append(
                "Branch Coverage: "
                + ("not collected" if coverage["branch_coverage"] is None
                   else f"{coverage['branch_coverage']:.2f}%")
                + "\n"
            )
            report.append(
                "Function Coverage: "
                + ("not collected" if coverage["function_coverage"] is None
                   else f"{coverage['function_coverage']:.2f}%")
                + "\n"
            )
            report.append(f"Threshold: {self.coverage_threshold}%\n")
            report.append(f"Meets Threshold: {coverage['meets_threshold']}\n")
            coverage_html = self.build_dir / "coverage_html" / "index.html"
            if coverage_html.exists():
                report.append(f"\nCoverage Report: {coverage_html}\n")
        else:
            report.append("Coverage: not collected\n")

        return ''.join(report)

    def save_report(self, output_file: str):
        """Save results to JSON file"""
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(self.results, f, indent=2, ensure_ascii=False)
        print(f"Results saved to: {output_file}")

    def run_all(self) -> bool:
        """Run all steps; returns False on compile or test failure"""
        if not self.compile_tests():
            return False

        if not self.run_tests():
            return False

        if not self.generate_coverage():
            return False

        return True


def main():
    parser = argparse.ArgumentParser(
        description='Run Gtest tests and generate coverage report'
    )
    parser.add_argument(
        'test_dir',
        help='Directory containing tests'
    )
    parser.add_argument(
        '-c', '--coverage-threshold',
        type=int,
        default=80,
        help='Coverage threshold percentage (default: 80)'
    )
    parser.add_argument(
        '-o', '--output',
        default='test_results.json',
        help='Output JSON file (default: test_results.json)'
    )
    parser.add_argument(
        '-r', '--report',
        default='test_report.md',
        help='Output Markdown report (default: test_report.md)'
    )

    args = parser.parse_args()

    runner = GtestTestRunner(args.test_dir, args.coverage_threshold)
    run_ok = runner.run_all()

    # Report is saved even on failure so the results are inspectable
    runner.save_report(args.output)

    report = runner.generate_test_report()
    with open(args.report, 'w', encoding='utf-8') as f:
        f.write(report)

    print(f"\nReport saved to: {args.report}")

    if not run_ok:
        # Attribute the failure to the actual stage: the old single message
        # blamed "test failures" even for compile/coverage breaks ("Tests
        # failed: 0 failed / 5 total") — misleading for whoever reads the
        # log into a report.
        build_status = runner.results["build_status"]
        test_results = runner.results["test_results"]
        if build_status == "failed":
            print("\nBuild failed: test compilation did not complete")
        elif test_results["failed"] > 0:
            print(f"\nTests failed: {test_results['failed']} failed / "
                  f"{test_results['total']} total")
        else:
            print(f"\nRun failed before tests completed "
                  f"(executables found: {bool(test_results['test_cases'])})")
        return 1

    coverage_meets = runner.check_coverage_threshold(
        runner.results["coverage"]
    )

    if not coverage_meets:
        print(f"\nCoverage gate failed: {runner.results['coverage']['line_coverage']:.2f}% "
              f"below threshold ({args.coverage_threshold}%)")
        return 1

    return 0


if __name__ == '__main__':
    sys.exit(main())
