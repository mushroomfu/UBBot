#!/usr/bin/env python3
"""Behavior tests for the UMMU durable UT workflow runner."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import textwrap
import time
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
RUNNER = REPO_ROOT / "references" / "ummu" / "scripts" / "ut_workflow.sh"
WINDOWS_BASH_WRAPPER = REPO_ROOT / "references" / "_shared" / "Invoke-BashScript.ps1"


class UmmuUtWorkflowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ummu-runner-test-"))
        self.source = self.tmp / "source"
        self.kernel_root = self.tmp / "kernel"
        self.kbuild_source = self.kernel_root / "drivers" / "iommu" / "hisilicon"
        self.report = self.tmp / "report"
        self.fake_bin = self.tmp / "bin"
        self.unit_dir = self.tmp / "unit"
        self.source.mkdir()
        self.kbuild_source.mkdir(parents=True)
        (self.kernel_root / "include").mkdir()
        self.fake_bin.mkdir()
        self.unit_dir.mkdir()
        (self.source / "CMakeLists.txt").write_text(
            "cmake_minimum_required(VERSION 3.10)\nproject(fake_ummu)\n",
            encoding="utf-8",
        )
        (self.kernel_root / "Makefile").write_text("obj-y += drivers/\n", encoding="utf-8")
        (self.kbuild_source / "Makefile").write_text("obj-y += ummu.o\n", encoding="utf-8")
        (self.kbuild_source / "Kconfig").write_text("config UB_UMMU\n\tbool\n", encoding="utf-8")
        self._write_fake_tool("cmake", "exit ${UMMU_FAKE_CMAKE_EXIT:-0}\n")
        self._write_fake_tool("ctest", "echo '100% tests passed, 0 tests failed out of 1'; exit 0\n")
        self._write_fake_tool(
            "make",
            textwrap.dedent(
                """\
                printf '%s\n' "$@" >> "${UMMU_FAKE_MAKE_LOG:-/dev/null}"
                exit_code="${UMMU_FAKE_MAKE_EXIT:-0}"
                if [ "$exit_code" -ne 0 ]; then
                  echo "fake make failed" >&2
                  exit "$exit_code"
                fi
                exit 0
                """
            ),
        )
        self._write_unit_binary()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp)

    def _write_fake_tool(self, name: str, body: str) -> None:
        path = self.fake_bin / name
        path.write_text("#!/usr/bin/env sh\n" + body, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def _write_unit_binary(self) -> None:
        path = self.unit_dir / "ummu_tests"
        path.write_text(
            textwrap.dedent(
                """\
                #!/usr/bin/env sh
                xml_path=""
                for arg in "$@"; do
                  case "$arg" in
                    --gtest_output=xml:*) xml_path="${arg#--gtest_output=xml:}" ;;
                  esac
                done
                mode="${UMMU_FAKE_GTEST_MODE:-pass}"
                if [ "$mode" = "fail" ]; then
                  echo "[==========] Running 1 test from 1 test suite."
                  echo "[  FAILED  ] UmmuMaptTest.rejects_invalid_entry"
                  [ -z "$xml_path" ] || printf '<testsuite failures="1"></testsuite>\\n' > "$xml_path"
                  exit 7
                fi
                if [ "$mode" = "skipped" ]; then
                  echo "[==========] Running 1 test from 1 test suite."
                  echo "[  RUN      ] UmmuMaptTest.optional_case"
                  echo "[  SKIPPED  ] UmmuMaptTest.optional_case"
                  echo "[  PASSED  ] 0 tests."
                  [ -z "$xml_path" ] || printf '<testsuite><testcase name="optional"><skipped/></testcase></testsuite>\\n' > "$xml_path"
                  exit 0
                fi
                if [ "$mode" = "zero" ]; then
                  echo "[==========] Running 0 tests from 0 test suites."
                  [ -z "$xml_path" ] || printf '<testsuite tests="0"></testsuite>\\n' > "$xml_path"
                  exit 0
                fi
                echo "[==========] Running 2 tests from 1 test suite."
                echo "[  PASSED  ] 2 tests."
                [ -z "$xml_path" ] || printf '<testsuite tests="2" failures="0"></testsuite>\\n' > "$xml_path"
                exit 0
                """
            ),
            encoding="utf-8",
        )
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def _env(self, **extra_env: str) -> dict[str, str]:
        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{self.fake_bin}{os.pathsep}{env.get('PATH', '')}",
                "UMMU_SOURCE_DIR": str(self.source),
                "UMMU_UNIT_BINARY": str(self.unit_dir / "ummu_tests"),
                "UMMU_REPORT_DIR": str(self.report),
                "UMMU_ENABLE_COVERAGE": "0",
                "UMMU_FAKE_MAKE_LOG": str(self.tmp / "make.log"),
                "UMMU_MAKE_BIN": "make",
                "UMMU_BUILD_ONLY": "0",
            }
        )
        env.update(extra_env)
        return env

    def _run(self, **extra_env: str) -> subprocess.CompletedProcess[str]:
        env = self._env(**extra_env)
        command = [str(RUNNER)]
        if os.name == "nt":
            command = [
                "powershell",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(WINDOWS_BASH_WRAPPER),
                "-ScriptPath",
                str(RUNNER.relative_to(REPO_ROOT)),
            ]
        return subprocess.run(
            command,
            cwd=REPO_ROOT,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def _report_text(self) -> str:
        return (self.report / "test_report.md").read_text(encoding="utf-8")

    def _assert_logged_path(
        self, make_log: str, expected: Path, *, prefix: str = ""
    ) -> None:
        arguments = make_log.splitlines()
        direct = f"{prefix}{expected}"
        if direct in arguments:
            return
        relative = expected.relative_to(self.tmp).as_posix()
        git_bash_suffix = f"/{self.tmp.name}/{relative}"
        self.assertTrue(
            os.name == "nt"
            and any(
                argument.startswith(prefix)
                and argument[len(prefix) :]
                .replace("\\", "/")
                .endswith(git_bash_suffix)
                for argument in arguments
            ),
            f"expected {direct!r} (or Git Bash path suffix {git_bash_suffix!r}) "
            f"in {make_log!r}",
        )

    def test_success_writes_durable_report(self) -> None:
        result = self._run()

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        report = self._report_text()
        self.assertIn("Status: PASS", report)
        self.assertIn("unit", report)
        self.assertTrue((self.report / "gtest_results.xml").exists())

    def test_cmake_build_only_skips_tests_and_reports_scope(self) -> None:
        result = self._run(
            UMMU_BUILD_ONLY="1",
            UMMU_UNIT_BINARY=str(self.tmp / "missing-unit-binary"),
        )

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        report = self._report_text()
        self.assertIn("Status: PASS", report)
        self.assertIn("build_only: 1", report)
        self.assertIn("build-only mode: tests intentionally not run", report)
        self.assertFalse((self.report / "gtest_results.xml").exists())

    def test_missing_source_fails_closed_and_writes_report(self) -> None:
        missing = self.tmp / "missing"
        result = self._run(UMMU_SOURCE_DIR=str(missing))

        self.assertNotEqual(result.returncode, 0)
        report = self._report_text()
        self.assertIn("Status: FAIL", report)
        self.assertIn("failed_stage: preflight", report)
        self.assertIn("UMMU_SOURCE_DIR does not exist", report)

    def test_compile_failure_propagates_nonzero_and_keeps_diagnostics(self) -> None:
        result = self._run(UMMU_FAKE_CMAKE_EXIT="23")

        self.assertEqual(result.returncode, 23)
        report = self._report_text()
        self.assertIn("failed_stage: configure", report)
        self.assertIn("exit_code: 23", report)

    def test_test_failure_propagates_nonzero_and_keeps_diagnostics(self) -> None:
        result = self._run(UMMU_FAKE_GTEST_MODE="fail")

        self.assertEqual(result.returncode, 7)
        report = self._report_text()
        self.assertIn("failed_stage: unit", report)
        self.assertIn("rejects_invalid_entry", report)

    def test_zero_tests_is_a_failure(self) -> None:
        result = self._run(UMMU_FAKE_GTEST_MODE="zero")

        self.assertNotEqual(result.returncode, 0)
        report = self._report_text()
        self.assertIn("failed_stage: unit", report)
        self.assertIn("zero tests", report)

    def test_requested_system_test_requires_device_node(self) -> None:
        result = self._run(UMMU_RUN_SYSTEM_TESTS="1", UMMU_DEVICE_NODE=str(self.tmp / "no-device"))

        self.assertNotEqual(result.returncode, 0)
        report = self._report_text()
        self.assertIn("failed_stage: system", report)
        self.assertIn("device node unavailable", report)

    def test_kbuild_source_auto_detects_kernel_root_and_writes_report(self) -> None:
        result = self._run(UMMU_SOURCE_DIR=str(self.kbuild_source), UMMU_BUILD_ONLY="1")

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        report = self._report_text()
        self.assertIn("Status: PASS", report)
        self.assertIn("mode: kbuild", report)
        self.assertIn("build_only: 1", report)
        make_log = (self.tmp / "make.log").read_text(encoding="utf-8")
        self.assertIn("-C", make_log)
        self._assert_logged_path(make_log, self.kernel_root)
        self._assert_logged_path(make_log, self.kbuild_source, prefix="M=")
        self.assertIn("modules", make_log)

    def test_kbuild_without_build_only_or_kernel_tests_fails_closed(self) -> None:
        result = self._run(UMMU_SOURCE_DIR=str(self.kbuild_source))

        self.assertNotEqual(result.returncode, 0)
        report = self._report_text()
        self.assertIn("failed_stage: preflight", report)
        self.assertIn("UMMU_BUILD_ONLY=1 or UMMU_RUN_KERNEL_TESTS=1", report)

    def test_kbuild_source_without_kernel_root_fails_closed(self) -> None:
        standalone = self.tmp / "standalone-kbuild"
        standalone.mkdir()
        (standalone / "Makefile").write_text("obj-y += ummu.o\n", encoding="utf-8")
        (standalone / "Kconfig").write_text("config UB_UMMU\n\tbool\n", encoding="utf-8")

        result = self._run(UMMU_SOURCE_DIR=str(standalone))

        self.assertNotEqual(result.returncode, 0)
        report = self._report_text()
        self.assertIn("failed_stage: preflight", report)
        self.assertIn("UMMU_KERNEL_ROOT is required", report)

    def test_stale_gtest_xml_does_not_survive_a_failing_run(self) -> None:
        # A previous run's green evidence used to sit next to a fresh
        # configure failure in the reused REPORT_DIR.
        self.report.mkdir(parents=True, exist_ok=True)
        (self.report / "gtest_results.xml").write_text(
            "OLD-GREEN-EVIDENCE\n", encoding="utf-8"
        )

        result = self._run(UMMU_FAKE_CMAKE_EXIT="23")

        self.assertEqual(result.returncode, 23)
        stale = self.report / "gtest_results.xml"
        self.assertFalse(
            stale.exists() and "OLD-GREEN-EVIDENCE" in stale.read_text(encoding="utf-8"),
            "stale green evidence survived the run",
        )

    def test_silent_system_binary_is_rejected(self) -> None:
        # exit 0 with no recognizable output used to count as a system-test
        # pass; the stage now requires positive evidence.
        device_node = self.tmp / "devnode"
        device_node.write_text("", encoding="utf-8")
        self._write_fake_tool("silent_system_tests", "exit 0\n")
        result = self._run(
            UMMU_RUN_SYSTEM_TESTS="1",
            UMMU_DEVICE_NODE=str(device_node),
            UMMU_SYSTEM_BINARY=str(self.fake_bin / "silent_system_tests"),
        )

        self.assertNotEqual(result.returncode, 0, result.stderr + result.stdout)
        report = self._report_text()
        self.assertIn("failed_stage: system", report)
        self.assertIn("no positive test evidence", report)

    def test_system_binary_with_evidence_passes(self) -> None:
        device_node = self.tmp / "devnode"
        device_node.write_text("", encoding="utf-8")
        self._write_fake_tool("chatty_system_tests", "echo 'device check OK'; exit 0\n")

        result = self._run(
            UMMU_RUN_SYSTEM_TESTS="1",
            UMMU_DEVICE_NODE=str(device_node),
            UMMU_SYSTEM_BINARY=str(self.fake_bin / "chatty_system_tests"),
        )

        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        report = self._report_text()
        self.assertIn("Status: PASS", report)

    def test_hung_stage_times_out(self) -> None:
        self._write_fake_tool("cmake", "sleep 5\n")

        result = self._run(UMMU_STAGE_TIMEOUT="1")

        self.assertEqual(result.returncode, 124, result.stderr + result.stdout)
        report = self._report_text()
        self.assertIn("failed_stage: configure", report)
        self.assertIn("stage timeout 1s", report)

    def test_skipped_unit_tests_cannot_pass(self) -> None:
        # Ported hard rule: skipped/disabled cases do not satisfy required
        # verification, even when the binary exits 0.
        result = self._run(UMMU_FAKE_GTEST_MODE="skipped")

        self.assertNotEqual(result.returncode, 0, result.stderr + result.stdout)
        report = self._report_text()
        self.assertIn("failed_stage: unit", report)
        self.assertIn("skipped or disabled", report)

    def test_report_is_fail_closed_while_the_runner_is_running(self) -> None:
        # Bootstrap semantics (upstream in_progress port): from startup until
        # finish() publishes the real outcome, the report must show FAIL, so
        # an abnormal termination (kill, crash) can never inherit the previous
        # run's PASS. The runner is invoked through bash directly so the test
        # can terminate exactly the runner process tree.
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("bash is required")
        self._write_fake_tool("cmake", "sleep 30\n")
        report = self.report / "test_report.md"
        process = subprocess.Popen(
            [bash, RUNNER.as_posix()],
            cwd=REPO_ROOT,
            env=self._env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 20
            content = ""
            while time.monotonic() < deadline:
                if report.is_file():
                    content = report.read_text(encoding="utf-8")
                    if "not finalized" in content:
                        break
                if process.poll() is not None:
                    self.fail(
                        "runner exited before the fail-closed report appeared: "
                        + str(process.communicate(timeout=5))
                    )
                time.sleep(0.05)
            else:
                self.fail("fail-closed bootstrap report never appeared")
            self.assertIn("Status: FAIL", content)
            self.assertIn("failed_stage: runner", content)
            self.assertIn("not finalized", content)
        finally:
            if process.poll() is None:
                if os.name == "nt":
                    # Kill the whole tree: orphaned stage subshells keep their
                    # cwd inside the temp directory and would block teardown.
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                        capture_output=True,
                    )
                else:
                    process.kill()
            process.communicate(timeout=10)
        self.assertNotEqual(process.returncode, 0)


if __name__ == "__main__":
    unittest.main()
