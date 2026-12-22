#!/usr/bin/env python3
"""Behavior tests for the UBASE remote UT runner."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import tempfile
import textwrap
import unittest
import shlex
from pathlib import Path
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[3]
RUNNER = REPO_ROOT / "references" / "ubase" / "scripts" / "ut_workflow.sh"

FAKE_SSH = textwrap.dedent(
    """\
    #!/usr/bin/env bash
    command="${!#}"
    printf '%s\\n' "$command" >> "${UBASE_FAKE_SSH_LOG:?}"
    case "$command" in
      *"git status --porcelain"*)
        if [[ -n "${UBASE_FAKE_STATUS_EXIT:-}" ]]; then
          exit "${UBASE_FAKE_STATUS_EXIT}"
        fi
        bash -c "$command"
        ;;
      *"git reset --hard HEAD && git clean -fd"*)
        bash -c "$command"
        code=$?
        exit "${UBASE_FAKE_RESET_EXIT:-$code}"
        ;;
      *"git fetch --depth 1"*)
        # kernel baseline sync: no network in tests; behavior is asserted
        # via the logged command line instead
        exit 0
        ;;
      *"git reset --hard FETCH_HEAD"*)
        exit 0
        ;;
      *"git apply --check -"*)
        cat > /dev/null
        exit 0
        ;;
      *"git apply -R -"*)
        # simulate reversal: restore the byte-exact backup this run made
        # (cp/cat only — sed would renormalize line endings on MSYS)
        cat > /dev/null
        target="${UBASE_FAKE_KERNEL:?}/core.c"
        if [[ -f "$target.fakebak" ]]; then
          cat "$target.fakebak" > "$target"
          rm -f "$target.fakebak"
        fi
        exit 0
        ;;
      *"git apply -"*)
        # simulate a patch modifying a tracked file
        cat > /dev/null
        target="${UBASE_FAKE_KERNEL:?}/core.c"
        cp "$target" "$target.fakebak"
        printf 'fake-patched\\n' >> "$target"
        exit 0
        ;;
      *"git clean -fd"*)
        bash -c "$command"
        ;;
      *"cat > /tmp/mockcpp.tar.gz"*)
        cat > /dev/null
        exit 0
        ;;
      *"echo \\$HOME"*)
        # REMOTE_HOME discovery: mockcpp installs under the remote account's
        # real home, queried at runtime instead of assuming /home/<user>.
        echo "${UBASE_FAKE_REMOTE_HOME:-/home/fake-user}"
        exit 0
        ;;
      *mockcpp*)
        # mockcpp probing/symlinking is layout plumbing; no-op (and avoid
        # Windows symlink semantics in the fake environment)
        exit 0
        ;;
      *"readlink -f"*|*"ln -sfn"*)
        # ensure_remote_symlink for the kernel link: execute for real
        bash -c "$command"
        ;;
      *"tar -C"*)
        cat > /dev/null
        exit 0
        ;;
      *"ctest"*)
        # The ported result parser counts CTest completion rows: emit one
        # real passing case so success runs carry positive test evidence
        # (zero executed tests can no longer produce success).
        printf '%s\\n' "1/1 Test #1: fake_ubase_case .............. Passed  0.00 sec"
        printf '%s\\n' "100% tests passed, 0 tests failed out of 1"
        exit 0
        ;;
      *) exit 0 ;;
    esac
    """
)


class UbaseUtWorkflowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ubase-runner-test-"))
        self.desktop = self.tmp / "desktop"
        self.remote_home = self.tmp / "remote-home"
        self.remote_kernel = self.remote_home / "kernel"
        self.remote_ut = self.remote_home / "ut"
        self.fake_bin = self.tmp / "bin"
        self.ssh_log = self.tmp / "ssh.log"

        for directory in (
            self.desktop / "llt",
            self.desktop / "kernel" / "drivers" / "ub" / "ubase",
            self.remote_kernel,
            self.fake_bin,
        ):
            directory.mkdir(parents=True)
        (self.desktop / "llt" / "CMakeLists.txt").write_text(
            "cmake_minimum_required(VERSION 3.10)\nproject(fake_ubase)\n",
            encoding="utf-8",
        )
        self._write_tool(self.fake_bin / "ssh", FAKE_SSH)

        subprocess.run(
            ["git", "-C", str(self.remote_kernel), "init", "-q"],
            check=True,
            capture_output=True,
        )
        # Byte-exact test repo: do not inherit the host's autocrlf — with
        # autocrlf=true a byte-identical rewrite (append + reverse) can make
        # git status report " M" with an empty diff (eol stat state), which
        # would false-fail the rollback assertions.
        subprocess.run(
            ["git", "-C", str(self.remote_kernel), "config", "core.autocrlf", "false"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(self.remote_kernel), "config", "user.email", "t@example.com"],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(self.remote_kernel), "config", "user.name", "tester"],
            check=True,
            capture_output=True,
        )
        # LF-explicit fixture: Path.write_text would translate \n to CRLF on
        # Windows, and the fake's byte-level patch/reverse round-trip would
        # then permanently disagree with the committed blob.
        with open(self.remote_kernel / "core.c", "w", encoding="utf-8", newline="\n") as handle:
            handle.write("int base = 0;\n")
        subprocess.run(
            ["git", "-C", str(self.remote_kernel), "add", "."],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-C", str(self.remote_kernel), "commit", "-qm", "baseline"],
            check=True,
            capture_output=True,
        )

        self.config = self.tmp / "ut_test_config.local.ini"
        self.config.write_text(
            "\n".join(
                [
                    "ip=127.0.0.1",
                    "username=fake-user",
                    "port=22",
                    "private_key_path=/dev/null",
                    f"remote_code_path={self._git_bash_path(self.remote_kernel)}",
                    f"remote_ut_path={self._git_bash_path(self.remote_ut)}",
                    "",
                ]
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, onerror=self._make_writable_and_retry)

    @staticmethod
    def _make_writable_and_retry(function, path, _exc_info) -> None:
        os.chmod(path, stat.S_IWRITE)
        function(path)

    @staticmethod
    def _git_bash_path(path: Path) -> str:
        posix = path.resolve().as_posix()
        if len(posix) > 1 and posix[1] == ":":
            return f"/{posix[0].lower()}{posix[2:]}"
        return posix

    @staticmethod
    def _find_git_bash() -> Path:
        bash = shutil.which("bash")
        if bash:
            return Path(bash)
        git = shutil.which("git")
        if not git:
            raise AssertionError("bash or git is required to locate Git Bash")
        current = Path(git).resolve().parent
        while current != current.parent:
            if (current / "usr" / "bin").is_dir() and (
                (current / "bin").is_dir() or (current / "cmd").is_dir()
            ):
                candidate = current / "bin" / "bash.exe"
                if candidate.is_file():
                    return candidate
            current = current.parent
        raise AssertionError("Git Bash was not found near the git executable")

    def _write_tool(self, path: Path, body: str) -> None:
        path.write_text(body, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def _run(
        self,
        *,
        arguments: list[str] | None = None,
        **extra_env: str,
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.update(
            {
                "PATH": f"{self.fake_bin}{os.pathsep}{env.get('PATH', '')}",
                "UB_DESKTOP": str(self.desktop),
                "UB_UT_CONFIG": str(self.config),
                "UBASE_FAKE_SSH_LOG": str(self.ssh_log),
            }
        )
        env.update(extra_env)
        runner_arguments = arguments if arguments is not None else [
            "--compile-all",
            "--baseline",
        ]
        if os.name == "nt":
            bash = self._find_git_bash()
            command = [
                str(bash),
                "-c",
                f"PATH={shlex.quote(self._git_bash_path(self.fake_bin))}:$PATH; "
                'exec "$0" "$@"',
                RUNNER.as_posix(),
                *runner_arguments,
            ]
        else:
            bash = shutil.which("bash")
            if not bash:
                raise AssertionError("bash is required")
            command = [bash, str(RUNNER), *runner_arguments]
        return subprocess.run(
            command,
            cwd=REPO_ROOT,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    def _result_json(self) -> dict:
        return json.loads(
            (self.desktop / "llt" / "ut_state" / "compile_result.json").read_text(
                encoding="utf-8"
            )
        )

    def _write_config(self, remote_ut: Path) -> None:
        self.config.write_text(
            "\n".join(
                [
                    "ip=127.0.0.1",
                    "username=fake-user",
                    "port=22",
                    "private_key_path=/dev/null",
                    f"remote_code_path={self._git_bash_path(self.remote_kernel)}",
                    f"remote_ut_path={self._git_bash_path(remote_ut)}",
                    "",
                ]
            ),
            encoding="utf-8",
        )

    def test_sibling_layout_kernel_tree_is_reused_not_deleted(self) -> None:
        # H1 regression: with the template sibling layout, REMOTE_UT/../kernel
        # IS the configured remote_code_path; the runner must reuse the real
        # directory, never rm -rf it.
        self._write_config(self.remote_home / "llt")

        result = self._run()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.remote_kernel / "core.c").is_file())
        self.assertTrue((self.remote_kernel / ".git").is_dir())
        commands = self.ssh_log.read_text(encoding="utf-8")
        kernel_rm = [
            line
            for line in commands.splitlines()
            if "rm -rf" in line and "kernel" in line
        ]
        self.assertFalse(kernel_rm, commands)

    def test_unrelated_real_kernel_dir_is_refused(self) -> None:
        other_root = self.remote_home / "ut2"
        victim = other_root / "kernel"
        victim.mkdir(parents=True)
        (victim / "user-data.txt").write_text("keep me\n", encoding="utf-8")
        self._write_config(other_root / "llt")

        result = self._run()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refusing to replace", result.stdout + result.stderr)
        self.assertTrue((victim / "user-data.txt").is_file())

    @unittest.skipUnless(os.name == "posix", "symlink creation/inspection needs POSIX")
    def test_stale_kernel_symlink_is_replaced(self) -> None:
        other_root = self.remote_home / "ut3"
        stale_target = self.remote_home / "stale-target"
        other_root.mkdir()
        stale_target.mkdir()
        os.symlink(stale_target, other_root / "kernel")
        self._write_config(other_root / "llt")

        result = self._run()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        link = other_root / "kernel"
        self.assertTrue(link.is_symlink())
        self.assertEqual(
            os.readlink(link), self._git_bash_path(self.remote_kernel)
        )

    def test_patches_are_reversed_after_each_run(self) -> None:
        # C13 regression: the per-case loop reruns the runner against the
        # same tree; a tree left dirty by the previous run is refused on the
        # next one. Two consecutive runs must both succeed without
        # --allow-reset, and the tracked file must be restored.
        patch_dir = self.tmp / "patches"
        patch_dir.mkdir()
        (patch_dir / "0001-demo.patch").write_text(
            "# fake patch body\n", encoding="utf-8"
        )
        arguments = ["--compile-all", f"--patch-dir={patch_dir.as_posix()}"]
        kernel_arg = self._git_bash_path(self.remote_kernel)

        first = self._run(arguments=arguments, UBASE_FAKE_KERNEL=kernel_arg)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertEqual(
            (self.remote_kernel / "core.c").read_bytes(),
            b"int base = 0;\n",
        )

        second = self._run(arguments=arguments, UBASE_FAKE_KERNEL=kernel_arg)
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)

    def test_kernel_baseline_is_synced_from_configured_repo(self) -> None:
        # The baseline must come from the configured remote repository, not
        # from the build machine's local tree state: every run fetches the
        # configured repo/branch and resets to FETCH_HEAD before applying.
        result = self._run(
            UB_KERNEL_REPO="https://atomgit.example/kernel",
            UB_KERNEL_BRANCH="OLK-6.6",
        )

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.ssh_log.read_text(encoding="utf-8")
        self.assertIn(
            "git fetch --depth 1 https://atomgit.example/kernel OLK-6.6",
            commands,
        )
        self.assertIn("git reset --hard FETCH_HEAD", commands)

    def test_unknown_option_is_rejected(self) -> None:
        result = self._run(arguments=["--compile-all", "--no-such-flag"])

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown option", result.stdout + result.stderr)

    def test_dirty_tree_blocks_without_allow_reset(self) -> None:
        stale = self.remote_kernel / "stale-patch-file.c"
        stale.write_text("int stale;\n", encoding="utf-8")

        result = self._run()

        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(stale.exists())
        self.assertIn("refusing to reset without --allow-reset", result.stdout + result.stderr)
        document = self._result_json()
        self.assertFalse(document["success"])
        self.assertTrue(document["errors"])

    def test_allow_reset_removes_untracked_files_from_previous_patch_run(self) -> None:
        stale = self.remote_kernel / "stale-patch-file.c"
        stale.write_text("int stale;\n", encoding="utf-8")

        result = self._run(arguments=["--compile-all", "--baseline", "--allow-reset"])

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = self.ssh_log.read_text(encoding="utf-8")
        self.assertFalse(stale.exists(), commands)
        self.assertIn("git reset --hard HEAD", commands)
        self.assertIn("git clean -fd", commands)
        self.assertNotIn("git checkout -- .", commands)
        document = self._result_json()
        self.assertTrue(document["success"])
        self.assertEqual(document["errors"], [])

    def test_status_failure_is_durable_and_reports_errors(self) -> None:
        result = self._run(UBASE_FAKE_STATUS_EXIT="23")

        self.assertNotEqual(result.returncode, 0)
        document = self._result_json()
        self.assertFalse(document["success"])
        # The workflow died before any test completion row and without
        # compile markers, so the ported classifier files it as runner_error
        # (setup/deploy failure), not compile_error.
        self.assertEqual(document["error_type"], "runner_error")
        self.assertTrue(document["errors"])
        self.assertIn("failed to inspect remote kernel tree", result.stdout + result.stderr)

    def test_missing_remote_paths_fail_before_remote_execution(self) -> None:
        self.config.write_text(
            "\n".join(
                [
                    "ip=127.0.0.1",
                    "username=fake-user",
                    "port=22",
                    "private_key_path=/dev/null",
                    f"remote_code_path={self._git_bash_path(self.remote_kernel)}",
                    "",
                ]
            ),
            encoding="utf-8",
        )

        result = self._run()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "remote_code_path and remote_ut_path are required",
            result.stdout + result.stderr,
        )
        self.assertFalse(self.ssh_log.exists())

    def test_traversing_remote_path_is_rejected(self) -> None:
        self.config.write_text(
            "\n".join(
                [
                    "ip=127.0.0.1",
                    "username=fake-user",
                    "port=22",
                    "private_key_path=/dev/null",
                    f"remote_code_path={self._git_bash_path(self.remote_kernel)}",
                    f"remote_ut_path={self._git_bash_path(self.remote_ut.parent)}/../escape",
                    "",
                ]
            ),
            encoding="utf-8",
        )

        result = self._run()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsafe remote_ut_path", result.stdout + result.stderr)
        self.assertFalse(self.ssh_log.exists())

    def test_top_level_remote_ut_path_is_rejected(self) -> None:
        self.config.write_text(
            "\n".join(
                [
                    "ip=127.0.0.1",
                    "username=fake-user",
                    "port=22",
                    "private_key_path=/dev/null",
                    f"remote_code_path={self._git_bash_path(self.remote_kernel)}",
                    "remote_ut_path=/home",
                    "",
                ]
            ),
            encoding="utf-8",
        )

        result = self._run()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "must have at least two path components",
            result.stdout + result.stderr,
        )
        self.assertFalse(self.ssh_log.exists())

    def test_early_validation_failure_writes_durable_result(self) -> None:
        result = self._run(arguments=[])

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("usage:", result.stdout + result.stderr)
        document = self._result_json()
        self.assertFalse(document["success"])
        # No test ran and no compile stage was reached: runner_error under
        # the ported classification, never a bare compile_error guess.
        self.assertEqual(document["error_type"], "runner_error")
        self.assertTrue(document["errors"])

    def test_cleanup_targets_remote_build_dir(self) -> None:
        # --cleanup runs before the test-state block, so it must not depend
        # on helpers defined after it: an unresolved remote_quote silently
        # sends "rm -rf  || true" (empty path) and still exits 0.
        result = self._run(arguments=["--cleanup"])

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("remote cleanup done", result.stdout)
        commands = self.ssh_log.read_text(encoding="utf-8")
        rm_lines = [line for line in commands.splitlines() if "rm -rf" in line]
        self.assertTrue(rm_lines, commands)
        self.assertIn(f"{self._git_bash_path(self.remote_ut)}/build", rm_lines[0])
        self.assertNotIn("rm -rf  ||", rm_lines[0])

    @unittest.skipUnless(
        os.name == "nt" and Path(r"C:\Program Files\Git\mingw64\bin\git.exe").is_file(),
        "asserts the default Windows Git-for-Windows layout (non-default "
        "install locations are covered by _find_bash's PATH fallback)",
    )
    def test_git_bash_is_located_from_mingw64_git_layout(self) -> None:
        git = r"C:\Program Files\Git\mingw64\bin\git.exe"
        with patch.object(shutil, "which", side_effect=[None, git]):
            bash = self._find_git_bash()

        self.assertEqual(bash, Path(r"C:\Program Files\Git\bin\bash.exe"))
        self.assertTrue(bash.is_file())

    # --- fresh-machine bootstrap (llt auto-clone used to be dead code) ------

    def _make_llt_source_repo(self) -> Path:
        source = self.tmp / "llt-source"
        source.mkdir()
        subprocess.run(
            ["git", "-C", str(source), "init", "-q"], check=True, capture_output=True
        )
        (source / "CMakeLists.txt").write_text(
            "cmake_minimum_required(VERSION 3.10)\nproject(fake_llt)\n",
            encoding="utf-8",
        )
        subprocess.run(
            ["git", "-C", str(source), "add", "."], check=True, capture_output=True
        )
        subprocess.run(
            [
                "git", "-C", str(source),
                "-c", "user.email=t@example.com",
                "-c", "user.name=tester",
                "commit", "-qm", "llt scaffold",
            ],
            check=True, capture_output=True,
        )
        return source

    def _config_with_extra_lines(self, name: str, *lines: str) -> Path:
        config = self.tmp / name
        config.write_text(
            self.config.read_text(encoding="utf-8") + "\n".join(lines) + "\n",
            encoding="utf-8",
        )
        return config

    def test_fresh_machine_clones_missing_llt_from_ini_repo_url(self) -> None:
        # mkdir -p on the state dirs used to create ${DESKTOP}/llt itself,
        # making the clone branch unreachable: fresh machines died on
        # "local llt incomplete" instead of cloning.
        source = self._make_llt_source_repo()
        shutil.rmtree(self.desktop / "llt")
        config = self._config_with_extra_lines(
            "bootstrap.ini", f"llt_repo_url={source.resolve().as_posix()}"
        )

        result = self._run(UB_UT_CONFIG=str(config))

        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, out)
        self.assertIn("local llt missing", out)
        self.assertTrue((self.desktop / "llt" / "CMakeLists.txt").is_file())

    def test_bootstrap_with_stale_state_dirs_still_clones(self) -> None:
        # ut_state/ut_logs left by a previous failed bootstrap are this
        # runner's own artifacts and must not block the clone.
        source = self._make_llt_source_repo()
        llt = self.desktop / "llt"
        (llt / "CMakeLists.txt").unlink()
        (llt / "ut_state").mkdir()
        (llt / "ut_logs").mkdir()
        config = self._config_with_extra_lines(
            "bootstrap-stale.ini", f"llt_repo_url={source.resolve().as_posix()}"
        )

        result = self._run(UB_UT_CONFIG=str(config))

        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, out)
        self.assertTrue((llt / "CMakeLists.txt").is_file())

    def test_bootstrap_refuses_to_delete_foreign_llt_content(self) -> None:
        llt = self.desktop / "llt"
        (llt / "CMakeLists.txt").unlink()
        (llt / "not-ours.txt").write_text("user data\n", encoding="utf-8")

        result = self._run()

        out = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unexpected content", out)
        self.assertTrue((llt / "not-ours.txt").is_file())

    def test_ini_parser_keeps_spaces_and_strips_inline_comments(self) -> None:
        # The old per-key awk stripped ALL spaces from values (gluing inline
        # comments into them) and truncated values at the next '='.
        config = self.tmp / "commented.ini"
        config.write_text(
            "\n".join(
                [
                    "ip = 10.0.0.9 # lab machine",
                    "username=fake-user",
                    "port=22",
                    "private_key_path=/dev/null",
                    f"remote_code_path={self._git_bash_path(self.remote_kernel)}",
                    f"remote_ut_path={self._git_bash_path(self.remote_ut)}",
                    "kernel_repo_url=https://example.invalid/kernel?a=b",
                    "kernel_branch=OLK-6.6",
                    "",
                ]
            ),
            encoding="utf-8",
        )

        result = self._run(UB_UT_CONFIG=str(config))

        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, out)
        self.assertIn("host=fake-user@10.0.0.9", out)
        self.assertNotIn("10.0.0.9#", out)
        # URL payload after '=' must survive into the remote command line
        # (remote_quote may escape the '?' as '\?' — both forms prove the
        # value was not truncated at the second '=').
        commands = self.ssh_log.read_text(encoding="utf-8")
        self.assertTrue(
            "https://example.invalid/kernel?a=b" in commands
            or "https://example.invalid/kernel\\?a=b" in commands,
            commands,
        )


if __name__ == "__main__":
    unittest.main()
