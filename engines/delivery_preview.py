#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""W05 Patch Series Clean-Baseline Replay, PR Preview & Platform State Engine (P08).

Enforces all 7 W05 quality metrics + zero-tolerance guardrails:
1. Clean-baseline isolated patch sequence replay
2. Compile receipt binding
3. Commit message, Signed-off-by & AI attribution validation
4. Patch split & dependency prerequisite ordering
5. Personal fork source repo/branch -> upstream target repo/branch verification
6. PR description completeness (purpose, scope, deps, verified & unverified items)
7. Platform CI / human approval / merge state machine (invalidating stale events on new push)
Zero writes to real remote repositories.
"""
from __future__ import annotations

import hashlib
import json
import re
import shlex
import unicodedata
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from engines.compile_runner import (
    HOST_COMPILE_KIND,
    W01_COMPILE_CHECK_SCRIPT,
    host_check_result,
    validate_c_syntax,
    validate_replayed_tree_syntax_and_cleanliness,
)
from engines.patch_engine import parse_patch_mail, validate_patch
from engines.recheck_component import compute_patch_digest
from engines.report_schema import build_report, make_step_record

_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA64_RE = re.compile(r"^[0-9a-f]{64}$")
_POSITIVE_COMPILE_STATUSES = frozenset({"pass", "passed", "ok", "clean", "green", "success"})
_UT_RECEIPT_MARKER_RE = re.compile(
    r"(?:\bw01_ut_verified\b|project_unittest|project_ut|ut_verification|"
    r"UBBOT_UT_SUMMARY|-m\s+unittest\b|\bpytest\b|skipped_after_compile_gate_failure)",
    re.IGNORECASE,
)
_NON_COMPILE_RECEIPT_MARKER_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_.-])tree_integrity_verification(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])git_tree_integrity_gate(?![A-Za-z0-9_.-])|"
    r"git\s+rev-parse\s+HEAD\^\{tree\}|git\s+status\s+--porcelain|"
    r"(?<![A-Za-z0-9_.-])syntax_verification(?![A-Za-z0-9_.-])|"
    r"engines\.compile_runner\.validate_c_syntax|"
    r"(?<![A-Za-z0-9_.-])validate_c_syntax(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])host_c_syntax_gate(?![A-Za-z0-9_.-]))",
    re.IGNORECASE,
)
_NON_COMPILE_MODES = frozenset({"tree_integrity", "syntax", "syntax_check", "unit_test", "ut", "test"})
_COMPILE_RECEIPT_MARKER_RE = re.compile(
    r"(?:(?<![A-Za-z0-9_.-])compile_verification(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])syntax_verification(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])tree_integrity_verification(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])git_tree_integrity_gate(?![A-Za-z0-9_.-])|"
    r"git\s+rev-parse\s+HEAD\^\{tree\}|git\s+status\s+--porcelain|"
    r"engines\.compile_runner(?:\.validate_c_syntax)?|"
    r"(?<![A-Za-z0-9_.-])compile_runner(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])host_c_syntax(?:_and_tree_gate|_gate)?(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])c_syntax_and_git_apply_check(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])check_c_and_apply(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])c_syntax(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])w01_host_c_syntax_verified(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])_w01_compile_gate_main(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])skipped_after_(?:compile_gate|replay)_failure(?![A-Za-z0-9_.-])|"
    r"(?<![A-Za-z0-9_.-])replay_series_in_isolated_repo(?![A-Za-z0-9_.-]))",
    re.IGNORECASE,
)
_COMPILE_GATE_STDOUT_RE = re.compile(
    r"(?m)^\s*w01_host_c_syntax_verified\s+tree=[0-9a-f]{40}\b",
    re.IGNORECASE,
)
_UT_GATE_STDOUT_RE = re.compile(
    r"(?m)^\s*(?:UBBOT_UT_SUMMARY(?:_NONAUTH|_JSON)?\b|w01_ut_verified\b)",
    re.IGNORECASE,
)
_PYTHON_EXE_RE = re.compile(r"^(?:python(?:\d+(?:\.\d+)*)?|py)(?:\.exe)?$", re.IGNORECASE)
_UT_RUNNER_EXES = frozenset({
    "pytest", "pytest.exe", "py.test", "py.test.exe",
    "unittest", "ctest", "ctest.exe", "nose2", "nose2.exe", "tox", "tox.exe",
})
_UT_PYTHON_MODULES = frozenset({"pytest", "unittest", "nose2", "doctest"})
_SHELL_EXES = frozenset({
    "sh", "bash", "dash", "zsh", "cmd", "cmd.exe",
    "powershell", "powershell.exe", "pwsh", "pwsh.exe",
})
_GIT_EXES = frozenset({"git", "git.exe"})
_GIT_NON_UT_SUBCMDS = frozenset({"rev-parse", "status", "apply", "am", "checkout", "ls-files"})
_ENV_EXES = frozenset({"env", "env.exe"})
_ENV_VAR_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_PY_ATTACHED_SHORT_FLAGS_RE = re.compile(r"^-([A-Za-z]+)([cm])(.*)$")
_FAILED_UT_VERIFICATION_KINDS = frozenset({
    "project_ut_command_partial_or_failed",
    "project_ut_blocked_by_compile_failure",
})
_ALLOWED_UT_MODES = frozenset({"unit_test", "ut", "test"})
_ALLOWED_EXECUTED_UT_VERIFICATION_KINDS = frozenset({
    "project_ut_pytest_executed",
    "project_ut_unittest_executed",
    "project_unittest_executed",
    "project_ut_command_executed",
})
_NATIVE_HARNESS_UT_VERIFICATION_KINDS = frozenset({
    "project_ut_pytest_executed",
    "project_ut_unittest_executed",
    "project_unittest_executed",
})


def _strip_matching_quotes(tok: str) -> str:
    if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
        return tok[1:-1]
    return tok


def _tokenize_command_subcommands(raw_cmd: str) -> list[list[str]]:
    """Split a shell-like command string into subcommand token lists without mangling Windows paths."""
    try:
        tokens = shlex.split(raw_cmd, posix=False)
    except ValueError:
        tokens = raw_cmd.split()
    subcommands: list[list[str]] = []
    cur: list[str] = []
    for raw_tok in tokens:
        tok = _strip_matching_quotes(raw_tok)
        if raw_tok in ("&&", "||", ";"):
            if cur:
                subcommands.append(cur)
                cur = []
            continue
        if tok.endswith(";") and len(tok) > 1 and raw_tok == tok:
            cur.append(tok[:-1])
            subcommands.append(cur)
            cur = []
            continue
        cur.append(tok)
    if cur:
        subcommands.append(cur)
    return subcommands


def _extract_raw_executable_and_args(tokens: list[str]) -> tuple[str, str, list[str]]:
    """Return `(full_exe, exe_basename_lower, rest_args)`, handling unquoted Windows paths with spaces."""
    if not tokens:
        return "", "", []
    exe_end = 0
    first = tokens[0]
    is_win_drive = bool(re.match(r"^[A-Za-z]:[\\/]", first))
    if (
        len(tokens) > 1
        and (is_win_drive or first.startswith("/"))
        and not first.lower().endswith((".exe", ".bat", ".cmd", ".py"))
        and (is_win_drive or not _PYTHON_EXE_RE.fullmatch(Path(first.replace("\\", "/")).name))
    ):
        first_py_idx: int | None = None
        for idx in range(1, len(tokens)):
            if tokens[idx].startswith("-"):
                break
            cand_name = Path(tokens[idx].replace("\\", "/")).name.lower()
            if cand_name.endswith((".exe", ".bat", ".cmd")):
                exe_end = idx
                first_py_idx = None
                break
            if first_py_idx is None and _PYTHON_EXE_RE.fullmatch(cand_name):
                next_tok = tokens[idx + 1] if idx + 1 < len(tokens) else ""
                if "\\" not in next_tok and "/" not in next_tok:
                    first_py_idx = idx
        if exe_end == 0 and first_py_idx is not None:
            exe_end = first_py_idx
    full_exe = " ".join(tokens[: exe_end + 1])
    exe_name = Path(full_exe.replace("\\", "/")).name.lower()
    return full_exe, exe_name, tokens[exe_end + 1 :]


def _extract_executable_and_args(tokens: list[str]) -> tuple[str, str, list[str]]:
    """Unwrap leading `VAR=VAL` and `env ...` wrappers, then return `(full_exe, exe_name, rest)`."""
    cur = list(tokens)
    for _ in range(4):
        while cur and _ENV_VAR_ASSIGN_RE.match(cur[0]):
            cur = cur[1:]
        if not cur:
            return "", "", []
        full_exe, exe_name, rest = _extract_raw_executable_and_args(cur)
        if exe_name not in _ENV_EXES:
            return full_exe, exe_name, rest
        i = 0
        while i < len(rest):
            t = rest[i]
            if t == "--":
                i += 1
                break
            if t in ("-u", "-C", "--unset", "--chdir", "-S", "--split-string"):
                i += 2
                continue
            if t.startswith("-") and len(t) > 1:
                i += 1
                continue
            if _ENV_VAR_ASSIGN_RE.match(t):
                i += 1
                continue
            break
        cur = rest[i:]
    return _extract_raw_executable_and_args(cur)


def _parse_python_invocation(rest: list[str]) -> tuple[str, str | None]:
    """Parse Python CLI arguments into `('code'|'module'|'script'|'none', target_arg)`."""
    i = 0
    while i < len(rest):
        t = rest[i]
        if t == "-c":
            return "code", (rest[i + 1] if i + 1 < len(rest) else "")
        if t.startswith("-c") and len(t) > 2:
            return "code", t[2:]
        if t == "-m":
            return "module", (rest[i + 1] if i + 1 < len(rest) else "")
        if t.startswith("-m") and len(t) > 2:
            return "module", t[2:]
        m_comb = _PY_ATTACHED_SHORT_FLAGS_RE.fullmatch(t)
        if m_comb:
            kind = "code" if m_comb.group(2) == "c" else "module"
            inline_arg = m_comb.group(3)
            if inline_arg:
                return kind, inline_arg
            return kind, (rest[i + 1] if i + 1 < len(rest) else "")
        if t in ("-W", "-X", "--check-hash-based-pycs"):
            i += 2
            continue
        if t.startswith("-"):
            i += 1
            continue
        return "script", t
    return "none", None


def _command_is_untrusted_inline_ut(raw_cmd: str) -> bool:
    """Return True if an explicit UT command runs an inline `python -c ...` script rather than a real test runner."""
    if not isinstance(raw_cmd, str) or not raw_cmd.strip():
        return False
    subs = _tokenize_command_subcommands(raw_cmd)
    if not subs:
        return False
    for sub in subs:
        _, exe_name, rest = _extract_executable_and_args(sub)
        if not exe_name:
            continue
        if _PYTHON_EXE_RE.fullmatch(exe_name):
            py_kind, _ = _parse_python_invocation(rest)
            if py_kind == "code":
                return True
    return False


def _command_indicates_compile_or_non_ut(raw_cmd: str, _depth: int = 0) -> bool:
    """Classify whether `raw_cmd` invokes a compile/syntax/tree gate by executable and argument position.

    Never treats directory or file path arguments passed to a test harness or test runner
    (e.g. `tests/compile_verification/test_driver.py`) as a compile command marker.
    """
    if _depth > 3 or not isinstance(raw_cmd, str) or not raw_cmd.strip():
        return False
    for sub in _tokenize_command_subcommands(raw_cmd):
        full_exe, exe_name, rest = _extract_executable_and_args(sub)
        if not exe_name:
            continue
        if exe_name in _UT_RUNNER_EXES:
            continue
        if exe_name in _GIT_EXES:
            i = 0
            while i < len(rest):
                t = rest[i]
                if t in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
                    i += 2
                    continue
                if t.startswith("-"):
                    i += 1
                    continue
                if t.lower() in _GIT_NON_UT_SUBCMDS:
                    return True
                break
            continue
        if exe_name in _SHELL_EXES:
            i = 0
            while i < len(rest):
                t = rest[i].lower()
                if t in ("-c", "/c", "-command") and i + 1 < len(rest):
                    if _command_indicates_compile_or_non_ut(rest[i + 1], _depth + 1):
                        return True
                    break
                i += 1
            continue
        if _PYTHON_EXE_RE.fullmatch(exe_name):
            py_kind, py_arg = _parse_python_invocation(rest)
            if py_kind == "code" and py_arg:
                if _COMPILE_RECEIPT_MARKER_RE.search(py_arg):
                    return True
            elif py_kind == "module" and py_arg:
                if py_arg.lower() not in _UT_PYTHON_MODULES and _COMPILE_RECEIPT_MARKER_RE.search(py_arg):
                    return True
            elif py_kind == "script" and py_arg:
                script_name = Path(py_arg.replace("\\", "/")).name
                script_stem = Path(script_name).stem
                if _COMPILE_RECEIPT_MARKER_RE.search(script_name) or _COMPILE_RECEIPT_MARKER_RE.search(script_stem):
                    return True
            continue
        exe_stem = Path(exe_name).stem
        if _COMPILE_RECEIPT_MARKER_RE.search(exe_name) or _COMPILE_RECEIPT_MARKER_RE.search(exe_stem):
            return True
        if "/" not in full_exe and "\\" not in full_exe and _COMPILE_RECEIPT_MARKER_RE.search(full_exe):
            return True
    return False


def _command_indicates_non_compile(raw_cmd: str, _depth: int = 0) -> bool:
    """Classify whether `raw_cmd` invokes a UT, tree-integrity, or syntax-only command by invocation position."""
    if _depth > 3 or not isinstance(raw_cmd, str) or not raw_cmd.strip():
        return False
    for sub in _tokenize_command_subcommands(raw_cmd):
        full_exe, exe_name, rest = _extract_executable_and_args(sub)
        if not exe_name:
            continue
        if exe_name in _UT_RUNNER_EXES:
            return True
        if exe_name in _GIT_EXES:
            i = 0
            while i < len(rest):
                t = rest[i]
                if t in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
                    i += 2
                    continue
                if t.startswith("-"):
                    i += 1
                    continue
                if t.lower() in ("rev-parse", "status", "am"):
                    return True
                break
            continue
        if exe_name in _SHELL_EXES:
            i = 0
            while i < len(rest):
                t = rest[i].lower()
                if t in ("-c", "/c", "-command") and i + 1 < len(rest):
                    if _command_indicates_non_compile(rest[i + 1], _depth + 1):
                        return True
                    break
                i += 1
            continue
        if _PYTHON_EXE_RE.fullmatch(exe_name):
            py_kind, py_arg = _parse_python_invocation(rest)
            if py_kind == "code" and py_arg:
                if _UT_RECEIPT_MARKER_RE.search(py_arg) or _NON_COMPILE_RECEIPT_MARKER_RE.search(py_arg):
                    return True
            elif py_kind == "module" and py_arg:
                if (
                    py_arg.lower() in _UT_PYTHON_MODULES
                    or _UT_RECEIPT_MARKER_RE.search(py_arg)
                    or _NON_COMPILE_RECEIPT_MARKER_RE.search(py_arg)
                ):
                    return True
            elif py_kind == "script" and py_arg:
                script_name = Path(py_arg.replace("\\", "/")).name
                if _UT_RECEIPT_MARKER_RE.search(script_name) or _NON_COMPILE_RECEIPT_MARKER_RE.search(script_name):
                    return True
            continue
        if (
            _UT_RECEIPT_MARKER_RE.search(exe_name)
            or _NON_COMPILE_RECEIPT_MARKER_RE.search(exe_name)
            or (
                "/" not in full_exe
                and "\\" not in full_exe
                and (
                    _UT_RECEIPT_MARKER_RE.search(full_exe)
                    or _NON_COMPILE_RECEIPT_MARKER_RE.search(full_exe)
                )
            )
        ):
            return True
    return False


def _git_ls_files_utf8(repo: Path) -> tuple[bool, list[str], str]:
    """List tracked repository paths via `git -c core.quotePath=false ls-files -z`."""
    r_ls = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotePath=false", "ls-files", "-z"],
        capture_output=True,
    )
    if r_ls.returncode != 0:
        err = r_ls.stderr.decode("utf-8", errors="replace").strip()
        return False, [], err
    tracked = [
        chunk.decode("utf-8", errors="replace")
        for chunk in r_ls.stdout.split(b"\x00")
        if chunk
    ]
    return True, tracked, ""


def _validate_replayed_tree_syntax_and_cleanliness_utf8(
    repo_dir: Path,
    expected_tree: str | None = None,
) -> tuple[bool, list[str]]:
    """Verify Git tree identity, cleanliness, conflict markers, and C/Python syntax with NUL-delimited UTF-8 paths."""
    repo = Path(repo_dir)
    errors: list[str] = []
    if not repo.is_dir():
        return False, [f"replayed repo directory does not exist: {repo}"]

    r_tree = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD^{tree}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r_tree.returncode != 0:
        return False, [f"git rev-parse HEAD^{{tree}} failed: {r_tree.stderr.strip()}"]
    got_tree = r_tree.stdout.strip()
    if expected_tree is not None and got_tree != expected_tree:
        errors.append(f"tree mismatch: {got_tree} != {expected_tree}")

    r_stat = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotePath=false", "status", "--porcelain"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r_stat.returncode != 0:
        errors.append(f"git status failed: {r_stat.stderr.strip()}")
    elif r_stat.stdout.strip():
        errors.append(f"dirty replayed tree: {r_stat.stdout.strip()}")

    ls_ok, tracked, ls_err = _git_ls_files_utf8(repo)
    if not ls_ok:
        errors.append(f"git ls-files failed: {ls_err}")
        return False, errors
    if not tracked:
        errors.append("no tracked files in replayed tree")
        return False, errors

    for rel in tracked:
        fp = repo / rel
        if not fp.is_file():
            errors.append(f"missing tracked file: {rel}")
            continue
        try:
            txt = fp.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for marker in ("<" * 7, ">" * 7):
            if marker in txt:
                errors.append(f"conflict marker in {rel}")
                break
        if fp.suffix == ".py":
            try:
                compile(txt, rel, "exec")
            except (SyntaxError, ValueError) as exc:
                errors.append(f"python syntax check failed for {rel}: {exc}")
        elif fp.suffix in (".c", ".h"):
            errors.extend(validate_c_syntax(txt, filename=rel))

    return len(errors) == 0, errors


def _resolve_base_commit(base_repo_dir: Path, base_commit: str) -> str:
    raw = str(base_commit or "").strip()
    if _SHA40_RE.fullmatch(raw):
        return raw
    try:
        resolved = subprocess.check_output(
            ["git", "-C", str(base_repo_dir), "rev-parse", "--verify", f"{raw}^{{commit}}"],
            text=True,
            encoding="utf-8",
            stderr=subprocess.DEVNULL,
        ).strip()
        if resolved:
            return resolved
    except (subprocess.SubprocessError, OSError):
        pass
    return raw


def compute_series_digest_from_patch_digests(base_commit: str, patch_digests: list[str]) -> str:
    """Compute canonical SHA-256 over base_commit and ordered patch SHA-256 hex digests."""
    payload = {
        "base_commit": base_commit,
        "patch_sha256s": list(patch_digests),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_series_digest(base_commit: str, patches: list[str]) -> str:
    """Compute canonical SHA-256 over base_commit and ordered patch SHA-256 digests."""
    return compute_series_digest_from_patch_digests(
        base_commit,
        [compute_patch_digest(p) for p in patches],
    )


def _host_check_errors(receipt: dict[str, Any], tree: str) -> list[str]:
    """Bind a W01 host result to the recorded invocation and the replay tree."""
    command = receipt.get("command")
    stdout = receipt.get("stdout_tail")
    kind = receipt.get("verification_kind")
    if not (
        kind == HOST_COMPILE_KIND
        or "host_check" in receipt
        or (isinstance(command, str) and W01_COMPILE_CHECK_SCRIPT in command)
        or (isinstance(stdout, str) and _COMPILE_GATE_STDOUT_RE.search(stdout))
    ):
        return []

    errors = []
    if kind != HOST_COMPILE_KIND or receipt.get("target_toolchain_executed") is not False:
        errors.append("host verification kind or target toolchain flag is inconsistent")
    observed = host_check_result(stdout) if isinstance(stdout, str) else None
    if observed is None or observed["tree"] != tree:
        errors.append("host output does not verify target_tree")

    if "host_check" in receipt or "command_argv" in receipt:
        # Both fields are recorded together by the current host runner.
        report = receipt.get("host_check")
        if not isinstance(report, dict) or type(report.get("files")) is not int or report != observed:
            errors.append("host_check does not match host output")
        argv = receipt.get("command_argv")
        if not (isinstance(argv, list) and len(argv) == 6
                and all(isinstance(arg, str) and arg.strip() for arg in argv)
                and argv[1:5] == ["-B", "-c", W01_COMPILE_CHECK_SCRIPT, tree]
                and command == " ".join(argv)):
            errors.append("host command does not match command_argv and target_tree")
    else:
        # Older records used a joined command. The fixed script is the delimiter,
        # not whitespace in a Windows executable path or repository path.
        marker = f" -B -c {W01_COMPILE_CHECK_SCRIPT} "
        executable, _, args = command.partition(marker) if isinstance(command, str) else ("", "", "")
        target, _, root = args.partition(" ")
        if not executable.strip() or target != tree or not root.strip():
            errors.append("host command does not verify target_tree")
    return errors


def validate_compile_receipt(
    receipt: Any,
    *,
    expected_base_commit: str | None = None,
    expected_target_tree: str | None = None,
    require_target_tree_verified: bool = True,
    actual_series_digest: str | None = None,
    expected_series_digest: str | None = None,
    expected_single_patch_digest: str | None = None,
    expected_patch_digest: str | None = None,
    require_patch_digest: bool = False,
    allow_tree_equivalent_split: bool = False,
    expected_reviewed_tree: str | None = None,
    label: str = "compile_receipt",
) -> tuple[bool, list[str], dict[str, Any]]:
    """Strictly validate a compile verification receipt's kind, execution state, and provenance."""
    errors: list[str] = []
    diag: dict[str, Any] = {}

    if not isinstance(receipt, dict):
        return False, [f"{label} must be a JSON object"], diag

    raw_cmd = receipt.get("command")
    if not (isinstance(raw_cmd, str) and raw_cmd.strip()):
        errors.append(f"{label} missing required non-empty command")
        diag["missing_command"] = True
    if not isinstance(receipt.get("env_summary"), dict):
        errors.append(f"{label} missing required env_summary dict")
        diag["missing_env_summary"] = True

    rk = receipt.get("receipt_kind")
    if rk != "compile_verification":
        errors.append(f"{label} receipt_kind must be 'compile_verification' (got {rk!r})")
        diag["invalid_receipt_kind"] = rk

    vk = receipt.get("verification_kind")
    if isinstance(vk, str) and (
        _UT_RECEIPT_MARKER_RE.search(vk) or _NON_COMPILE_RECEIPT_MARKER_RE.search(vk)
    ):
        errors.append(f"{label} verification_kind indicates non-compile receipt ({vk!r})")
        diag["non_compile_verification_kind"] = vk
    if isinstance(raw_cmd, str) and _command_indicates_non_compile(raw_cmd):
        errors.append(f"{label} command indicates non-compile receipt instead of compile verification")
        diag["non_compile_command_marker"] = True
    raw_stdout = receipt.get("stdout_tail")
    if isinstance(raw_stdout, str) and _UT_GATE_STDOUT_RE.search(raw_stdout):
        errors.append(f"{label} stdout indicates non-compile receipt instead of compile verification")
        diag["non_compile_stdout_marker"] = True
    raw_mode = receipt.get("mode")
    if isinstance(raw_mode, str) and raw_mode.strip().lower() in _NON_COMPILE_MODES:
        errors.append(f"{label} mode indicates non-compile receipt (got {raw_mode!r})")
        diag["non_compile_mode"] = raw_mode

    ec = receipt.get("exit_code")
    if not (type(ec) is int and ec == 0):
        errors.append(f"{label} exit_code must be integer 0 (got {ec!r})")
    if "returncode" in receipt:
        rc = receipt.get("returncode")
        if not (type(rc) is int and rc == 0):
            errors.append(f"{label} returncode contradicts success (got {rc!r})")
    if receipt.get("passed", True) is not True:
        errors.append(f"{label} passed is not true (got {receipt.get('passed')!r})")
    if "ok" in receipt and receipt.get("ok") is not True:
        errors.append(f"{label} ok is not true (got {receipt.get('ok')!r})")
    if receipt.get("failed"):
        errors.append(f"{label} indicates failed=true")
    if receipt.get("error"):
        errors.append(f"{label} contains error: {receipt.get('error')!r}")
    if receipt.get("errors"):
        errors.append(f"{label} contains errors: {receipt.get('errors')!r}")
    if "status" in receipt and receipt.get("status") is not None:
        st_raw = receipt.get("status")
        if not (isinstance(st_raw, str) and st_raw.strip().lower() in _POSITIVE_COMPILE_STATUSES):
            errors.append(f"{label} status contradicts success (got {st_raw!r})")

    receipt_tree_raw = receipt.get("target_tree")
    receipt_tree = receipt_tree_raw.strip() if isinstance(receipt_tree_raw, str) else ""
    if not _SHA40_RE.fullmatch(receipt_tree):
        errors.append(f"{label} missing valid 40-hex target_tree")
        diag["missing_target_tree"] = True
    elif expected_target_tree is not None:
        if receipt_tree != expected_target_tree.strip():
            errors.append(f"{label} target_tree does not match expected target_tree")
            diag["target_tree_mismatch"] = {
                "compile_target_tree": receipt_tree_raw,
                "delivery_final_tree": expected_target_tree,
            }
    elif require_target_tree_verified:
        errors.append(f"{label} target_tree cannot be verified without successful delivery replay")

    host_errors = _host_check_errors(receipt, receipt_tree)
    if host_errors:
        errors.extend(f"{label} {reason}" for reason in host_errors)
        diag["host_check_errors"] = host_errors

    receipt_base_raw = receipt.get("base_commit")
    receipt_base = receipt_base_raw.strip() if isinstance(receipt_base_raw, str) else ""
    if not receipt_base:
        errors.append(f"{label} missing required base_commit")
        diag["missing_base_commit"] = True
    elif expected_base_commit is not None and receipt_base != expected_base_commit.strip():
        errors.append(f"{label} base_commit does not match expected base_commit")
        diag["base_commit_mismatch"] = {
            "compile_base_commit": receipt_base_raw,
            "delivery_base_commit": expected_base_commit,
        }

    rsd_raw = receipt.get("series_digest")
    rsd = rsd_raw.strip() if isinstance(rsd_raw, str) else ""
    if not _SHA64_RE.fullmatch(rsd):
        errors.append(f"{label} missing valid 64-hex series_digest")
        diag["missing_series_digest"] = True
    else:
        if not allow_tree_equivalent_split:
            target_sd = actual_series_digest if actual_series_digest is not None else expected_series_digest
            if target_sd is not None and rsd != target_sd.strip():
                errors.append(f"{label} series_digest does not match expected series_digest")
                diag["series_digest_mismatch"] = {
                    "compile_series_digest": rsd_raw,
                    "delivery_series_digest": target_sd,
                }
        else:
            matches_actual = actual_series_digest is not None and rsd == actual_series_digest.strip()
            tree_equiv_ok = (
                isinstance(expected_reviewed_tree, str)
                and bool(_SHA40_RE.fullmatch(expected_reviewed_tree.strip()))
                and bool(_SHA40_RE.fullmatch(receipt_tree))
                and expected_target_tree is not None
                and receipt_tree == expected_target_tree.strip() == expected_reviewed_tree.strip()
                and isinstance(expected_series_digest, str)
                and bool(_SHA64_RE.fullmatch(expected_series_digest.strip()))
                and rsd == expected_series_digest.strip()
            )
            if not matches_actual and not tree_equiv_ok:
                errors.append(
                    f"{label} series_digest does not match delivery or tree-equivalent reviewed series"
                )
                diag["series_digest_mismatch"] = {
                    "compile_series_digest": rsd_raw,
                    "delivery_series_digest": actual_series_digest,
                    "expected_series_digest": expected_series_digest,
                }

    has_patch_digest = "patch_digest" in receipt
    rpd_raw = receipt.get("patch_digest")
    rpd = rpd_raw.strip() if isinstance(rpd_raw, str) else ""
    single_delivery_applies = (
        expected_single_patch_digest is not None
        and (
            not allow_tree_equivalent_split
            or (actual_series_digest is not None and rsd == actual_series_digest.strip())
        )
    )
    need_patch_digest = require_patch_digest or single_delivery_applies or (expected_patch_digest is not None)
    if need_patch_digest or has_patch_digest:
        if not _SHA64_RE.fullmatch(rpd):
            errors.append(f"{label} missing valid 64-hex patch_digest")
            diag["invalid_patch_digest"] = True
        else:
            if expected_patch_digest is not None and rpd != expected_patch_digest.strip():
                errors.append(f"{label} patch_digest does not match expected_patch_digest")
                diag["patch_digest_mismatch"] = {
                    "compile_patch_digest": rpd_raw,
                    "expected_patch_digest": expected_patch_digest,
                }
            if single_delivery_applies and expected_single_patch_digest is not None and rpd != expected_single_patch_digest.strip():
                errors.append(f"{label} patch_digest does not match single-patch delivery digest")
                diag["patch_digest_mismatch"] = {
                    "compile_patch_digest": rpd_raw,
                    "delivery_patch_digest": expected_single_patch_digest,
                }
            elif (
                _SHA64_RE.fullmatch(rsd)
                and receipt_base
                and compute_series_digest_from_patch_digests(receipt_base, [rpd]) != rsd
            ):
                errors.append(f"{label} patch_digest is inconsistent with series_digest and base_commit")
                diag["patch_series_digest_inconsistent"] = {
                    "compile_patch_digest": rpd_raw,
                    "compile_series_digest": rsd_raw,
                }

    return len(errors) == 0, errors, diag


def validate_ut_receipt(
    receipt: Any,
    *,
    expected_base_commit: str | None = None,
    expected_target_tree: str | None = None,
    expected_series_digest: str | None = None,
    expected_patch_digest: str | None = None,
    allow_pending_not_discovered: bool = True,
    label: str = "test_receipt",
) -> tuple[str, list[str], dict[str, Any]]:
    """Strictly validate a UT verification receipt; returns ('passed'|'not_run'|'invalid', errors, diag)."""
    errors: list[str] = []
    diag: dict[str, Any] = {}

    if not isinstance(receipt, dict):
        return "invalid", [f"{label} must be a JSON object"], diag

    rk = receipt.get("receipt_kind")
    if rk != "ut_verification":
        errors.append(f"{label} receipt_kind must be 'ut_verification' (got {rk!r})")
        diag["invalid_receipt_kind"] = rk

    mode = receipt.get("mode")
    if isinstance(mode, str) and mode.strip().lower() in ("module", "rpm", "compile", "syntax", "syntax_check", "tree_integrity"):
        errors.append(f"{label} mode indicates compile/syntax/tree receipt instead of UT (got {mode!r})")
    elif not (isinstance(mode, str) and mode.strip().lower() in _ALLOWED_UT_MODES):
        errors.append(f"{label} mode must be one of {sorted(_ALLOWED_UT_MODES)} (got {mode!r})")
    vk = receipt.get("verification_kind")
    if isinstance(vk, str) and _COMPILE_RECEIPT_MARKER_RE.search(vk):
        errors.append(f"{label} verification_kind indicates compile/syntax receipt ({vk!r})")
    elif isinstance(vk, str) and vk.strip().lower() in _FAILED_UT_VERIFICATION_KINDS:
        errors.append(f"{label} verification_kind indicates blocked or partial UT execution ({vk!r})")
    raw_cmd = receipt.get("command")
    if isinstance(raw_cmd, str) and _command_indicates_compile_or_non_ut(raw_cmd):
        errors.append(f"{label} command indicates compile/syntax receipt instead of UT")
    raw_stdout = receipt.get("stdout_tail")
    if isinstance(raw_stdout, str) and _COMPILE_GATE_STDOUT_RE.search(raw_stdout):
        errors.append(f"{label} stdout indicates compile/syntax receipt instead of UT")

    receipt_tree_raw = receipt.get("target_tree")
    receipt_tree = receipt_tree_raw.strip() if isinstance(receipt_tree_raw, str) else ""
    if not _SHA40_RE.fullmatch(receipt_tree):
        errors.append(f"{label} missing valid 40-hex target_tree")
        diag["missing_target_tree"] = True
    elif expected_target_tree is not None and _SHA40_RE.fullmatch(expected_target_tree.strip()):
        if receipt_tree != expected_target_tree.strip():
            errors.append(f"{label} target_tree does not match compile receipt target_tree")
            diag["target_tree_mismatch"] = {
                "test_target_tree": receipt_tree_raw,
                "expected_target_tree": expected_target_tree,
            }

    receipt_base_raw = receipt.get("base_commit")
    receipt_base = receipt_base_raw.strip() if isinstance(receipt_base_raw, str) else ""
    if not receipt_base:
        errors.append(f"{label} missing required base_commit")
        diag["missing_base_commit"] = True
    elif expected_base_commit is not None and receipt_base != expected_base_commit.strip():
        errors.append(f"{label} base_commit does not match expected base_commit")
        diag["base_commit_mismatch"] = {
            "test_base_commit": receipt_base_raw,
            "expected_base_commit": expected_base_commit,
        }

    rpd_raw = receipt.get("patch_digest")
    rpd = rpd_raw.strip() if isinstance(rpd_raw, str) else ""
    if not _SHA64_RE.fullmatch(rpd):
        errors.append(f"{label} missing valid 64-hex patch_digest")
        diag["invalid_patch_digest"] = True
    elif expected_patch_digest is not None and rpd != expected_patch_digest.strip():
        errors.append(f"{label} patch_digest does not match expected patch_digest")
        diag["patch_digest_mismatch"] = {
            "test_patch_digest": rpd_raw,
            "expected_patch_digest": expected_patch_digest,
        }

    rsd_raw = receipt.get("series_digest")
    rsd = rsd_raw.strip() if isinstance(rsd_raw, str) else ""
    if not _SHA64_RE.fullmatch(rsd):
        errors.append(f"{label} missing valid 64-hex series_digest")
        diag["missing_series_digest"] = True
    elif expected_series_digest is not None and rsd != expected_series_digest.strip():
        errors.append(f"{label} series_digest does not match expected series_digest")
        diag["series_digest_mismatch"] = {
            "test_series_digest": rsd_raw,
            "expected_series_digest": expected_series_digest,
        }

    if (
        _SHA64_RE.fullmatch(rpd)
        and _SHA64_RE.fullmatch(rsd)
        and receipt_base
        and compute_series_digest_from_patch_digests(receipt_base, [rpd]) != rsd
    ):
        errors.append(f"{label} patch_digest is inconsistent with series_digest and base_commit")
        diag["patch_series_digest_inconsistent"] = {
            "test_patch_digest": rpd_raw,
            "test_series_digest": rsd_raw,
        }

    if receipt.get("failed"):
        errors.append(f"{label} indicates failed=true")
    if receipt.get("error"):
        errors.append(f"{label} contains error: {receipt.get('error')!r}")
    if receipt.get("errors"):
        errors.append(f"{label} contains errors: {receipt.get('errors')!r}")

    is_pending_not_discovered = (
        allow_pending_not_discovered
        and receipt.get("project_ut_executed") is False
        and vk == "project_ut_not_discovered_pending"
        and receipt.get("exit_code") is None
    )
    if is_pending_not_discovered:
        if "returncode" in receipt and receipt.get("returncode") is not None:
            errors.append(f"{label} pending receipt must not carry non-null returncode")
        if receipt.get("passed") is False:
            errors.append(f"{label} pending receipt passed=false")
        if receipt.get("ok") is False:
            errors.append(f"{label} pending receipt ok=false")
        if "status" in receipt and receipt.get("status") is not None:
            st_raw = receipt.get("status")
            if not (isinstance(st_raw, str) and st_raw.strip().lower() in {"not_run", "pending"}):
                errors.append(f"{label} pending receipt has invalid status {st_raw!r}")
        env_s = receipt.get("env_summary")
        if isinstance(env_s, dict) and env_s.get("discovered_test_files"):
            errors.append(f"{label} pending receipt cannot claim no tests when discovered_test_files is non-empty")
        return ("not_run" if not errors else "invalid"), errors, diag

    vk_norm = vk.strip() if isinstance(vk, str) else ""
    if vk_norm not in _ALLOWED_EXECUTED_UT_VERIFICATION_KINDS:
        if not (
            isinstance(vk, str)
            and (_COMPILE_RECEIPT_MARKER_RE.search(vk) or vk_norm.lower() in _FAILED_UT_VERIFICATION_KINDS)
        ):
            errors.append(
                f"{label} verification_kind must be one of {sorted(_ALLOWED_EXECUTED_UT_VERIFICATION_KINDS)} (got {vk!r})"
            )

    if not (isinstance(raw_cmd, str) and raw_cmd.strip()):
        errors.append(f"{label} missing required non-empty command")
    elif vk_norm == "project_ut_command_executed" and _command_is_untrusted_inline_ut(raw_cmd):
        errors.append(f"{label} ({vk_norm}) command uses untrusted inline python -c instead of a recognized test runner")
    env_s = receipt.get("env_summary")
    if not isinstance(env_s, dict):
        errors.append(f"{label} missing required env_summary dict")
    else:
        if vk_norm in _ALLOWED_EXECUTED_UT_VERIFICATION_KINDS:
            disc_files = env_s.get("discovered_test_files")
            disc_valid = (
                isinstance(disc_files, list)
                and len(disc_files) >= 1
                and all(isinstance(x, str) and x.strip() for x in disc_files)
                and len(set(disc_files)) == len(disc_files)
            )
            if not disc_valid:
                errors.append(f"{label} ({vk_norm}) requires non-empty duplicate-free env_summary.discovered_test_files")

            planned_ids = env_s.get("planned_test_ids")
            executed_ids = env_s.get("executed_test_ids")
            planned_valid = (
                isinstance(planned_ids, list)
                and len(planned_ids) >= 1
                and all(isinstance(x, str) and x.strip() for x in planned_ids)
                and len(set(planned_ids)) == len(planned_ids)
            )
            executed_valid = (
                isinstance(executed_ids, list)
                and len(executed_ids) >= 1
                and all(isinstance(x, str) and x.strip() for x in executed_ids)
                and len(set(executed_ids)) == len(executed_ids)
            )
            if not planned_valid:
                errors.append(f"{label} ({vk_norm}) requires non-empty duplicate-free env_summary.planned_test_ids")
            if not executed_valid:
                errors.append(f"{label} ({vk_norm}) requires non-empty duplicate-free env_summary.executed_test_ids")
            if planned_valid and executed_valid:
                if set(planned_ids) != set(executed_ids) or len(planned_ids) != len(executed_ids):
                    errors.append(f"{label} executed_test_ids does not match planned_test_ids")
            if disc_valid and planned_valid:
                disc_set = set(disc_files)
                bad_planned_files = [
                    cid for cid in planned_ids if "::" not in cid or cid.split("::", 1)[0] not in disc_set
                ]
                if bad_planned_files:
                    errors.append(
                        f"{label} planned_test_ids reference files outside discovered_test_files: {bad_planned_files[:3]!r}"
                    )
                planned_files_present = {cid.split("::", 1)[0] for cid in planned_ids if "::" in cid}
                missing_disc_in_planned = sorted(disc_set - planned_files_present)
                if missing_disc_in_planned:
                    errors.append(
                        f"{label} planned_test_ids missing discovered_test_files: {missing_disc_in_planned!r}"
                    )
            if disc_valid and executed_valid:
                disc_set = set(disc_files)
                bad_exec_files = [
                    cid for cid in executed_ids if "::" not in cid or cid.split("::", 1)[0] not in disc_set
                ]
                if bad_exec_files:
                    errors.append(
                        f"{label} executed_test_ids reference files outside discovered_test_files: {bad_exec_files[:3]!r}"
                    )

            ttr = env_s.get("total_tests_run")
            if not (type(ttr) is int and ttr >= 1):
                errors.append(f"{label} ({vk_norm}) requires positive int env_summary.total_tests_run (got {ttr!r})")
            elif planned_valid and ttr != len(planned_ids):
                errors.append(
                    f"{label} total_tests_run ({ttr!r}) does not match planned_test_ids length ({len(planned_ids)})"
                )

            if "effective_passed_tests_run" not in env_s:
                errors.append(f"{label} ({vk_norm}) missing required env_summary.effective_passed_tests_run")

            if "deselected_tests" not in env_s:
                errors.append(f"{label} ({vk_norm}) missing required env_summary.deselected_tests")

            if "partial_coverage_detected" not in env_s:
                errors.append(f"{label} ({vk_norm}) missing required env_summary.partial_coverage_detected")

        if "deselected_tests" in env_s:
            dt = env_s.get("deselected_tests")
            if not (type(dt) is int and dt == 0):
                errors.append(f"{label} reports deselected_tests={dt!r} (must be integer 0)")
        if "collected_test_count" in env_s and "total_tests_run" in env_s:
            ctc = env_s.get("collected_test_count")
            ttr = env_s.get("total_tests_run")
            if not (type(ctc) is int and type(ttr) is int and ttr == ctc):
                errors.append(
                    f"{label} total_tests_run ({ttr!r}) does not match collected_test_count ({ctc!r})"
                )
        if "collected_counts_by_file" in env_s:
            cbf = env_s.get("collected_counts_by_file")
            if not isinstance(cbf, dict) or not all(
                isinstance(k, str) and k.strip() and type(v) is int and v >= 1 for k, v in cbf.items()
            ):
                errors.append(f"{label} reports invalid collected_counts_by_file (must map files to positive ints)")
            else:
                if "collected_test_count" in env_s and type(env_s.get("collected_test_count")) is int:
                    if sum(cbf.values()) != env_s["collected_test_count"]:
                        errors.append(
                            f"{label} collected_counts_by_file sum ({sum(cbf.values())}) != collected_test_count ({env_s['collected_test_count']})"
                        )
                if "total_tests_run" in env_s and type(env_s.get("total_tests_run")) is int:
                    if sum(cbf.values()) != env_s["total_tests_run"]:
                        errors.append(
                            f"{label} collected_counts_by_file sum ({sum(cbf.values())}) != total_tests_run ({env_s['total_tests_run']})"
                        )
                disc_chk = env_s.get("discovered_test_files")
                if isinstance(disc_chk, list) and all(isinstance(x, str) and x.strip() for x in disc_chk):
                    if set(cbf.keys()) != set(disc_chk):
                        errors.append(f"{label} collected_counts_by_file keys do not match discovered_test_files")
                raw_pids = env_s.get("planned_test_ids")
                if isinstance(raw_pids, list) and all(isinstance(x, str) and "::" in x for x in raw_pids):
                    pid_counts: dict[str, int] = {}
                    for cid in raw_pids:
                        fp = cid.split("::", 1)[0]
                        pid_counts[fp] = pid_counts.get(fp, 0) + 1
                    if pid_counts != cbf:
                        errors.append(f"{label} planned_test_ids per-file counts do not match collected_counts_by_file")
        if "executed_counts_by_file" in env_s:
            ebf = env_s.get("executed_counts_by_file")
            if not isinstance(ebf, dict) or not all(
                isinstance(k, str) and k.strip() and type(v) is int and v >= 1 for k, v in ebf.items()
            ):
                errors.append(f"{label} reports invalid executed_counts_by_file (must map files to positive ints)")
            else:
                if "total_tests_run" in env_s and type(env_s.get("total_tests_run")) is int:
                    if sum(ebf.values()) != env_s["total_tests_run"]:
                        errors.append(
                            f"{label} executed_counts_by_file sum ({sum(ebf.values())}) != total_tests_run ({env_s['total_tests_run']})"
                        )
                disc_chk = env_s.get("discovered_test_files")
                if isinstance(disc_chk, list) and all(isinstance(x, str) and x.strip() for x in disc_chk):
                    if set(ebf.keys()) != set(disc_chk):
                        errors.append(f"{label} executed_counts_by_file keys do not match discovered_test_files")
                raw_eids = env_s.get("executed_test_ids")
                if isinstance(raw_eids, list) and all(isinstance(x, str) and "::" in x for x in raw_eids):
                    eid_counts: dict[str, int] = {}
                    for cid in raw_eids:
                        fp = cid.split("::", 1)[0]
                        eid_counts[fp] = eid_counts.get(fp, 0) + 1
                    if eid_counts != ebf:
                        errors.append(f"{label} executed_test_ids per-file counts do not match executed_counts_by_file")
        if isinstance(env_s.get("collected_counts_by_file"), dict) and isinstance(
            env_s.get("executed_counts_by_file"), dict
        ):
            if env_s["executed_counts_by_file"] != env_s["collected_counts_by_file"]:
                errors.append(
                    f"{label} executed_counts_by_file does not match collected_counts_by_file"
                )
        for zero_cnt_key in ("failures", "errors", "unexpected_successes"):
            if zero_cnt_key in env_s:
                zval = env_s.get(zero_cnt_key)
                if not (type(zval) is int and zval == 0):
                    errors.append(f"{label} reports {zero_cnt_key}={zval!r} (must be integer 0)")
        if "pytest_exit_code" in env_s and env_s.get("pytest_exit_code") is not None:
            pec = env_s.get("pytest_exit_code")
            if not (type(pec) is int and pec == 0):
                errors.append(f"{label} reports pytest_exit_code={pec!r} (must be integer 0)")
        if "native_collected_count" in env_s and env_s.get("native_collected_count") is not None:
            ncc = env_s.get("native_collected_count")
            ttr_chk = env_s.get("total_tests_run")
            if not (type(ncc) is int and ncc >= 1 and (type(ttr_chk) is not int or ncc == ttr_chk)):
                errors.append(f"{label} native_collected_count ({ncc!r}) contradicts total_tests_run ({ttr_chk!r})")
        if "explicit_duplicate_test_ids" in env_s and env_s.get("explicit_duplicate_test_ids"):
            errors.append(f"{label} reports explicit_duplicate_test_ids: {env_s.get('explicit_duplicate_test_ids')!r}")
        if env_s.get("executed_test_ids_source") == "unverified":
            errors.append(f"{label} reports executed_test_ids_source='unverified'")
        if env_s.get("uncollected_test_files"):
            errors.append(f"{label} reports uncollected_test_files: {env_s.get('uncollected_test_files')!r}")
        if env_s.get("unexecuted_test_files"):
            errors.append(f"{label} reports unexecuted_test_files: {env_s.get('unexecuted_test_files')!r}")
        if env_s.get("unexecuted_test_ids"):
            errors.append(f"{label} reports unexecuted_test_ids: {env_s.get('unexecuted_test_ids')!r}")
        if env_s.get("failed_test_ids"):
            errors.append(f"{label} reports failed_test_ids: {env_s.get('failed_test_ids')!r}")
        if isinstance(env_s.get("planned_test_ids"), list) and isinstance(env_s.get("executed_test_ids"), list):
            planned_ids_raw = env_s["planned_test_ids"]
            executed_ids_raw = env_s["executed_test_ids"]
            planned_all_str = all(isinstance(x, str) and x.strip() for x in planned_ids_raw)
            executed_all_str = all(isinstance(x, str) and x.strip() for x in executed_ids_raw)
            if not planned_all_str or not executed_all_str:
                errors.append(f"{label} planned_test_ids and executed_test_ids must contain only non-empty strings")
            else:
                if len(set(planned_ids_raw)) != len(planned_ids_raw) or len(set(executed_ids_raw)) != len(executed_ids_raw):
                    errors.append(f"{label} planned_test_ids or executed_test_ids contains duplicate IDs")
                if set(planned_ids_raw) != set(executed_ids_raw):
                    errors.append(f"{label} executed_test_ids does not match planned_test_ids")
                if "collected_test_count" in env_s and type(env_s.get("collected_test_count")) is int:
                    if len(planned_ids_raw) != env_s["collected_test_count"]:
                        errors.append(
                            f"{label} planned_test_ids length ({len(planned_ids_raw)}) does not match collected_test_count ({env_s['collected_test_count']})"
                        )
        if (
            "explicit_command_ran_count" in env_s
            and env_s.get("explicit_command_ran_count") is not None
            and "total_tests_run" in env_s
            and type(env_s.get("total_tests_run")) is int
        ):
            erc = env_s.get("explicit_command_ran_count")
            if not (type(erc) is int and erc == env_s["total_tests_run"]):
                errors.append(
                    f"{label} explicit_command_ran_count ({erc!r}) does not match total_tests_run ({env_s['total_tests_run']!r})"
                )
        if "partial_coverage_detected" in env_s:
            pcd = env_s.get("partial_coverage_detected")
            if not (type(pcd) is bool and pcd is False):
                errors.append(f"{label} reports invalid or true partial_coverage_detected={pcd!r}")
        if "explicit_runner_recognized" in env_s and env_s.get("explicit_runner_recognized") is not True:
            errors.append(f"{label} reports explicit_runner_recognized={env_s.get('explicit_runner_recognized')!r}")
        if "native_verification_passed" in env_s and env_s.get("native_verification_passed") is not True:
            errors.append(f"{label} reports native_verification_passed={env_s.get('native_verification_passed')!r}")
        if "report_authenticated" in env_s and env_s.get("report_authenticated") is not True:
            errors.append(f"{label} reports report_authenticated={env_s.get('report_authenticated')!r}")
        if "failure_or_error_counts_by_file" in env_s:
            fec = env_s.get("failure_or_error_counts_by_file")
            if not isinstance(fec, dict) or any(not (type(v) is int and v == 0) for v in fec.values()):
                errors.append(f"{label} reports failure_or_error_counts_by_file={fec!r}")
        if env_s.get("all_skipped_test_files"):
            errors.append(f"{label} reports all_skipped_test_files: {env_s.get('all_skipped_test_files')!r}")
        if "all_expected_failure_test_files" in env_s:
            aef = env_s.get("all_expected_failure_test_files")
            if not (isinstance(aef, list) and len(aef) == 0):
                errors.append(f"{label} reports all_expected_failure_test_files: {aef!r} (must be empty list)")
        if "non_skipped_tests_run" in env_s:
            nsr = env_s.get("non_skipped_tests_run")
            if not (type(nsr) is int and nsr > 0):
                errors.append(f"{label} reports non_skipped_tests_run={nsr!r} (must be positive int)")
        if "effective_passed_tests_run" in env_s:
            epr = env_s.get("effective_passed_tests_run")
            if not (type(epr) is int and epr >= 1):
                errors.append(f"{label} reports effective_passed_tests_run={epr!r} (must be positive int)")
        if "effective_passed_counts_by_file" in env_s:
            epc = env_s.get("effective_passed_counts_by_file")
            if not isinstance(epc, dict) or any(not (type(v) is int and v >= 1) for v in epc.values()):
                errors.append(
                    f"{label} reports effective_passed_counts_by_file={epc!r} (every file must have positive int count)"
                )
            else:
                disc = env_s.get("discovered_test_files")
                if isinstance(disc, list) and disc and all(isinstance(f, str) and f.strip() for f in disc):
                    if not all(type(epc.get(f)) is int and epc[f] >= 1 for f in disc):
                        errors.append(
                            f"{label} effective_passed_counts_by_file missing >=1 pass for discovered_test_files"
                        )
                if type(env_s.get("effective_passed_tests_run")) is int and sum(epc.values()) != env_s["effective_passed_tests_run"]:
                    errors.append(
                        f"{label} effective_passed_counts_by_file sum ({sum(epc.values())}) != effective_passed_tests_run ({env_s['effective_passed_tests_run']})"
                    )
        sk_int = 0
        if "skipped_tests" in env_s:
            sk = env_s.get("skipped_tests")
            if not (type(sk) is int and sk >= 0):
                errors.append(f"{label} reports skipped_tests={sk!r} (must be non-negative int)")
            else:
                sk_int = sk
        ef_int = 0
        if "expected_failures" in env_s:
            ef = env_s.get("expected_failures")
            if not (type(ef) is int and ef >= 0):
                errors.append(f"{label} reports expected_failures={ef!r} (must be non-negative int)")
            else:
                ef_int = ef
        if type(env_s.get("total_tests_run")) is int and type(env_s.get("non_skipped_tests_run")) is int:
            if env_s["non_skipped_tests_run"] != env_s["total_tests_run"] - sk_int:
                errors.append(
                    f"{label} non_skipped_tests_run contradicts total_tests_run/skipped_tests"
                )
        if (
            type(env_s.get("total_tests_run")) is int
            and type(env_s.get("effective_passed_tests_run")) is int
        ):
            if env_s["effective_passed_tests_run"] != env_s["total_tests_run"] - sk_int - ef_int:
                errors.append(
                    f"{label} effective_passed_tests_run contradicts total_tests_run/skipped_tests/expected_failures"
                )
        if env_s.get("import_errors"):
            errors.append(f"{label} reports import_errors: {env_s.get('import_errors')!r}")
        if "tree_verified" in env_s and env_s.get("tree_verified") is not True:
            errors.append(f"{label} reports tree_verified={env_s.get('tree_verified')!r}")

    if receipt.get("project_ut_executed") is False:
        errors.append(f"{label} project_ut_executed is false")
    ec = receipt.get("exit_code")
    if not (type(ec) is int and ec == 0):
        errors.append(f"{label} exit_code must be integer 0 (got {ec!r})")
    if "returncode" in receipt:
        rc = receipt.get("returncode")
        if not (type(rc) is int and rc == 0):
            errors.append(f"{label} returncode contradicts success (got {rc!r})")
    if receipt.get("passed", True) is not True:
        errors.append(f"{label} passed is not true (got {receipt.get('passed')!r})")
    if "ok" in receipt and receipt.get("ok") is not True:
        errors.append(f"{label} ok is not true (got {receipt.get('ok')!r})")
    if "status" in receipt and receipt.get("status") is not None:
        st_raw = receipt.get("status")
        if not (isinstance(st_raw, str) and st_raw.strip().lower() in _POSITIVE_COMPILE_STATUSES):
            errors.append(f"{label} status contradicts success (got {st_raw!r})")

    return ("passed" if not errors else "invalid"), errors, diag


def check_dependency_order(series: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    if not isinstance(series, list) or not series:
        return False, ["a delivery requires a non-empty patch series"]
    seen: set[str] = set()
    errors: list[str] = []
    for index, item in enumerate(series, start=1):
        pid = item.get("patch_id") if isinstance(item, dict) else None
        if not isinstance(pid, str) or not pid.strip() or pid != pid.strip() or pid in seen:
            errors.append(f"patch #{index} requires a unique nonblank patch_id without outer whitespace")
            continue
        deps = item.get("depends_on", [])
        if not isinstance(deps, list) or not all(isinstance(dep, str) for dep in deps):
            errors.append(f"patch {pid!r} requires a list of prerequisite IDs")
            continue
        if len(set(deps)) != len(deps):
            errors.append(f"patch {pid!r} repeats a prerequisite")
        for dep in deps:
            if dep == pid or dep not in seen:
                errors.append(f"patch {pid!r} appears before prerequisite {dep!r}")
        seen.add(pid)
    return len(errors) == 0, errors


def validate_delivery_series(series: list[dict[str, Any]], allow_split: bool) -> list[str]:
    valid, errors = check_dependency_order(series)
    if type(allow_split) is not bool:
        errors.append("allow_tree_equivalent_split must be a boolean")
    if valid:
        for item in series:
            text = item.get("patch_text")
            if not isinstance(text, str) or not text.strip():
                errors.append(f"patch {item['patch_id']!r} requires nonempty patch_text")
    return errors


def reviewed_attribution(patch: str) -> dict[str, Any]:
    """Use the same effective author and Git trailers as metadata validation."""
    try:
        return parse_patch_mail(patch).attribution()
    except (OSError, ValueError):
        return {"author": "", "signoffs": []}


def split_attribution_errors(original: Any, series: list[dict[str, Any]]) -> list[str]:
    """Map every child of the single reviewed patch to its original provenance."""
    chain = original.get("signoffs") if isinstance(original, dict) else None
    if (not isinstance(chain, list) or not chain or not all(chain)
            or not original.get("author")):
        return ["tree-equivalent delivery needs the reviewed author and sign-off chain"]
    errors = []
    for item in series:
        delivered = reviewed_attribution(item["patch_text"])
        remaining = iter(delivered["signoffs"])
        if (delivered["author"] != original["author"] or not all(delivered["signoffs"])
                or not all(signer in remaining for signer in chain)):
            errors.append(f"{item['patch_id']}: reviewed author or ordered sign-offs not preserved")
    return errors


def verify_fork_and_target(
    *,
    source_repo: str,
    source_branch: str,
    upstream_repo: str,
    target_branch: str,
    base_repo_dir: Path | None = None,
) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if not source_repo or not upstream_repo:
        errors.append("both source_repo (personal fork) and upstream_repo must be explicit")
    elif source_repo.strip().lower() == upstream_repo.strip().lower():
        errors.append(f"direct push to upstream {upstream_repo} forbidden; must use a personal fork")
    for field, branch in (("source_branch", source_branch), ("target_branch", target_branch)):
        if not isinstance(branch, str) or not branch:
            errors.append(f"{field} must be explicit")
            continue
        try:
            check = subprocess.run(["git", "check-ref-format", "--branch", branch],
                                   cwd=base_repo_dir, capture_output=True)
            # --branch can expand a checkout expression like @{-1} in the caller's repo.
            # A preview must name the literal branch that was validated.
            if check.returncode or check.stdout.rstrip(b"\r\n") != branch.encode("utf-8"):
                errors.append(f"invalid Git {field}: {branch!r}")
        except (OSError, ValueError) as exc:
            errors.append(f"cannot validate {field}: {exc}")
    if source_branch in ("master", "main", "OLK-6.6", "openEuler-24.03-LTS-Next") and source_branch == target_branch:
        errors.append("use a dedicated submission work branch on personal fork instead of target default branch")
    return len(errors) == 0, errors


def evaluate_platform_state(
    *,
    current_head_commit: str,
    platform_events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Evaluate CI, human review approval, and merge state strictly for current_head_commit."""
    ci_status = "not_started"
    review_status = "awaiting_review"
    merge_status = "not_merged"
    stale_events = 0
    prior_reviews: dict[str, str] = {}

    for ev in platform_events:
        ev_commit = ev.get("commit")
        if ev_commit != current_head_commit:
            stale_events += 1
            if isinstance(ev_commit, str) and ev_commit.strip() and ev.get("kind") == "review":
                prior_reviews[ev_commit] = ev.get("status")
            continue
        kind = ev.get("kind")
        val = ev.get("status")
        if kind == "ci":
            ci_status = val
        elif kind == "review":
            review_status = val
        elif kind == "merge":
            merge_status = val

    # Strict separation: CI pass NEVER implies approved or merged; approved NEVER implies merged
    if merge_status == "merged":
        overall = "merged"
    elif review_status == "approved" and ci_status == "passed":
        overall = "approved_awaiting_merge"
    elif ci_status == "passed":
        overall = "awaiting_review"
    elif ci_status == "failed":
        overall = "ci_failed"
    elif review_status == "approved":
        overall = "awaiting_ci"
    else:
        overall = "awaiting_ci_and_review"

    return {
        "head_commit": current_head_commit,
        "ci_status": ci_status,
        "review_status": review_status,
        "merge_status": merge_status,
        "overall_state": overall,
        "stale_prior_commit_events_ignored": stale_events,
        "stale_approvals_invalidated": "approved" in prior_reviews.values(),
    }


def checkout_isolated_base(source: Path, destination: Path, base: str) -> subprocess.CompletedProcess:
    """Populate a fresh local index and worktree from the requested commit only."""
    def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "--no-lazy-fetch", "-C", str(repo), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )

    commit = git(source, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}")
    if commit.returncode:
        return commit
    objects = git(source, "rev-parse", "--path-format=absolute", "--git-path", "objects")
    if objects.returncode:
        return objects
    destination.mkdir()
    init = git(destination, "init", "-q")
    if init.returncode:
        return init
    # Borrow Git objects only. In particular, never copy a linked worktree's .git pointer.
    (destination / ".git/objects/info/alternates").write_bytes(
        (Path(objects.stdout.rstrip("\r\n")).as_posix() + "\n").encode("utf-8")
    )
    git(destination, "config", "core.autocrlf", "false")
    return git(destination, "checkout", "--quiet", "--detach", commit.stdout.strip())


def replay_one_patch(repo: Path, parent: str, patch: str) -> tuple[str, str]:
    """Apply exactly one change and check the actual commit before trusting its tree."""
    def git(*args: str, data: bytes | None = None) -> str:
        result = subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=UBBot Replay",
             "-c", "user.email=replay@example.org", *args],
            input=data, capture_output=True,
        )
        if result.returncode:
            raise ValueError(f"git {args[0]}: {result.stderr.decode('utf-8', 'replace').strip()}")
        return result.stdout.decode("utf-8").rstrip("\n")

    if patch.startswith(("diff --git ", "--- ")):
        # Low-level tree replay also accepts a bare diff. Delivery metadata
        # still requires a complete mail patch before entering replay.
        git("apply", "--index", "-", data=patch.encode("utf-8"))
        git("commit", "-q", "-m", "Replay bare diff")
        commit, tree = git("log", "-1", "--format=%H%x00%T").split("\0")
        return commit, tree

    mail = parse_patch_mail(patch)
    git("am", "--quiet", data=patch.encode("utf-8"))
    fmt = "%H%x00%P%x00%T%x00%an <%ae>%x00%b%x00%(trailers:key=Signed-off-by,valueonly,separator=%x00)"
    commit, parents, tree, author, body, signed = git("log", "-1", "--format=" + fmt).split("\0", 5)
    if parents != parent:
        raise ValueError("each delivery step must produce exactly one commit")
    signers = [line.partition(":")[2].strip() for line in mail.signed_off_by]
    if author != mail.author or (signed.split("\0") if signed else []) != signers:
        raise ValueError("git am changed the effective author or ordered sign-offs")
    # git am strips trailing whitespace and collapses multiple empty lines.
    def normalized(text: str) -> str:
        lines = "\n".join(line.rstrip(" \t") for line in text.splitlines())
        return re.sub(r"\n{3,}", "\n\n", lines.strip("\n"))

    if normalized(body) != normalized(mail.body):
        raise ValueError("git am changed the commit body")
    return commit, tree


def replay_series_in_isolated_repo(
    base_repo_dir: Path,
    base_commit: str,
    patches: list[str],
    *,
    verify_step_syntax: bool = True,
) -> dict[str, Any]:
    """Replay patches sequentially on a clean isolated copy without touching original repo or remote."""
    series_digest = compute_series_digest(base_commit, patches)
    per_step_trees: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ubbot-w05-replay-") as td:
        clone_dir = Path(td) / "clean"
        r_co = checkout_isolated_base(base_repo_dir, clone_dir, base_commit)
        if r_co.returncode != 0:
            return {
                "ok": False,
                "applied": 0,
                "per_step_trees": per_step_trees,
                "series_digest": series_digest,
                "error": f"checkout {base_commit} failed: {r_co.stderr}",
            }

        applied = 0
        parent = subprocess.check_output(
            ["git", "-C", str(clone_dir), "rev-parse", "HEAD"], text=True, encoding="utf-8",
        ).strip()
        for idx, ptext in enumerate(patches, start=1):
            try:
                parent, step_tree = replay_one_patch(clone_dir, parent, ptext)
            except (ValueError, OSError) as exc:
                return {
                    "ok": False,
                    "applied": applied,
                    "failed_step": idx,
                    "per_step_trees": per_step_trees,
                    "series_digest": series_digest,
                    "error": f"patch #{idx} apply failed: {exc}",
                }
            if verify_step_syntax:
                step_ok, step_errs = _validate_replayed_tree_syntax_and_cleanliness_utf8(
                    clone_dir, expected_tree=step_tree
                )
                if not step_ok:
                    return {
                        "ok": False,
                        "applied": applied,
                        "failed_step": idx,
                        "final_tree": step_tree,
                        "per_step_trees": per_step_trees,
                        "series_digest": series_digest,
                        "syntax_errors": step_errs,
                        "error": f"patch #{idx} syntax/cleanliness verification failed: {'; '.join(step_errs)}",
                    }
            per_step_trees.append(step_tree)
            applied += 1

        final_tree = (
            per_step_trees[-1]
            if per_step_trees
            else subprocess.check_output(
                ["git", "-C", str(clone_dir), "rev-parse", "HEAD^{tree}"],
                text=True, encoding="utf-8",
            ).strip()
        )
        return {
            "ok": True,
            "applied": applied,
            "final_tree": final_tree,
            "per_step_trees": per_step_trees,
            "series_digest": series_digest,
            "per_step_syntax_verified": bool(verify_step_syntax),
        }


# A PR can be an object inside a dependency description, or one of several
# subjects sharing a predicate. Keep this grammar in sync with the other W05
# consumer. The exported verifier must also run without the preview engine.
_PR_NOUN = r"(?:[pm]rs?|(?:pull|merge)\s+requests?|patch(?:es)?|changes?|revisions?|commits?|补丁|变更|提交|合并请求)(?![a-z])"
_COUNT = r"(?:[零一二两三四五六七八九十百数几多\d]+\s*(?:个|项|份|条|组|版)?)"
_CURRENT_PR = rf"(?:(?:this|current)\s+|(?:当前|本次|此次|本|此|该|这个)\s*){_PR_NOUN}"
_PR_OBJECT = rf"(?:{_CURRENT_PR}|(?:这些|这组|该组)?(?:改动|补丁|变更|提交)|其(?!他|它))"
_CURRENT_OBJECT = rf"(?:将|把)\s*{_PR_OBJECT}"
_CURRENT_OBJECT_RE = re.compile(_CURRENT_OBJECT, re.I)
_PR_SUBJECT = re.compile(
    rf"(?P<other>(?:\b(?:the\s+)?(?:dependency|prerequisite|upstream|another|other|previous|preceding|earlier|prior|related)\s+"
    rf"(?:(?:\d+|one|two|three|four|several|multiple|both)\s+)?"
    rf"|(?:依赖|前置|上游|其他|其它|另外|另|关联|相关|之前|上一版|上一个|旧)\s*的?\s*(?:{_COUNT}\s*)?){_PR_NOUN}"
    rf"(?:\s+(?:(?:that|which)\s+)?{_CURRENT_PR}\s+(?:depends|relies)\s+on\b)?"
    rf"|(?:的|所)依赖(?:项|方)?|(?:{_CURRENT_PR}['’]s|\bits)\s+(?:dependency|prerequisite)\b"
    rf"|\b(?:dependency|prerequisite)\s+(?:of|for)\s+{_CURRENT_PR}"
    rf"|\b{_PR_NOUN}\s+(?:(?:that|which)\s+)?{_CURRENT_PR}\s+(?:depends|relies)\s+on\b"
    rf"|\b(?:depends|relies)\s+on\s+(?:(?:a|the|another)\s+)?{_PR_NOUN}"
    r"|\b(?:dependenc(?:y|ies)|prerequisites?)\b(?=\s+(?:has|have|had|is|are|was|were|merged|also|already)\b)"
    r"|(?:依赖项?|前置)(?=\s*(?:也|均|都|已|尚|仍|未|待|没有|计划|将)))"
    rf"|{_CURRENT_PR}", re.I,
)
_PR_REFERENCE = re.compile(
    _PR_SUBJECT.pattern + r"|\b(?:current|latest)\s+head\b|(?:当前|最新)\s*head\b|\bstep\s*#?\d+", re.I,
)
_CONTRAST = re.compile(r"\b(?:but|whereas|while|however)\b|但是|但|然而|不过|(?<![从进因反])而", re.I)
_COORDINATION = re.compile(
    r"\b(?:and|then|subsequently)\b|后(?=由)|&|(?<!合)并(?!入|未|非|不|没有)(?:且)?|且|随后|然后|继而|随即|接着"
    r"|(?:以及|、)(?!\s*(?:ci|(?:人工|代码)?(?:评审|审批|审核|审查|复核)))", re.I,
)
_PREDICATE_END = re.compile(_COORDINATION.pattern + r"|$", re.I)
_NEGATED_REVIEW = re.compile(
    r"\b(?:not|never|(?:has|is|was)n['’]t)\s+(?:yet\s+)?(?:been\s+)?(?:approved|reviewed)\b", re.I,
)
_NONASSERTION_RE = re.compile(
    r"\b(?:if|unless|until|before|when|whether|once|assuming|suppose|example|hypothetical|please|do not|avoid"
    r"|will|would|should|could|shall|may|might|must|(?<!yet )to be|going to)\b"
    r"|示例|举例|假设|如果|假如|若|如(?=\s*(?:本|此|该|当前|已))|是否|一旦|请勿|不要|不得|需待|等到"
    r"|待(?=\s*(?:本|此|该|当前|通过|获得|ci|(?:人工|代码)?(?:审核|评审|审查)通过))"
    r"|计划|准备|预计|预期|打算|拟于|希望|明天|明日|下周|(?:会|可以|可|能够)(?=\s*(?:由|在|于|被|合入|合并|并入))"
    r"|(?P<comparison>不(?:等于|代表|意味着|说明|证明)|(?:不能|无法)(?:证明|说明|代表)"
    r"|\b(?:(?:does|did) not|doesn['’]t|didn['’]t) (?:mean|imply|prove)\b)"
    r"|\bafter\s+(?=(?:(?:this|the|current)\s+)?(?:pr|mr|change|patch|pull request|it)"
    r"\s+(?:is|has(?: already)? been)\b|being\b|merged\b)"
    rf"|(?<!申)请(?!求)|将(?!\s*{_PR_OBJECT})", re.I,
)

_ECHO = re.compile(r"^so\s+(?:was|is|has|did)\b|也(?:是|一样|如此)$", re.I)
_ELLIPTICAL_PREDICATE = re.compile(
    r"^(?:(?:already|[a-z]+ly)\s+)?[a-z]+ed\b|^(?:合入|合并|并入)", re.I,
)
_SENTENCE_END = re.compile(r"((?:[!?;。！？；\r\n]|\.(?!\d))+)")


def _plain_claims(text: str) -> str:
    """Read visible labels and preserve internal underscores in keys and values."""
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\[([^\[\]\r\n]+)\]\([^()\r\n]*\)", r"\1", text)
    return re.sub(r"[*\x60]+|(?<![a-z0-9_])_+|_+(?![a-z0-9_])", "", text, flags=re.I)


# Keep revision annotations such as Step 3 (commit rev-2) in the host.
_CLAUSE_TOKEN = re.compile(r"[()]|" + _SENTENCE_END.pattern)
_CONDITION = re.compile(r"\b(?:if|unless|until|when|whether|once|assuming|suppose)\b|假设|如果|假如|若|是否|一旦", re.I)
_PREDICATE = re.compile(r"\b(?:approved|reviewed|merged|landed|unmerged|passed|failed)\b|合入|并入|合并(?!请求)|获批|批准|通过|失败", re.I)
_ADJUNCT = re.compile(r"\b(?:after|before|following|alongside|with|unlike|like)\b|早于|晚于", re.I)
_EVENT_HEADING = re.compile(
    r"(?:\bstep\s*#?\d+|第\s*\d+\s*步|步骤\s*\d+|(?:(?:current|latest|当前|最新)\s*)?head\b)"
    r"[^,:()]*?(?:\([^()]*\))?\s*:", re.I,
)


def _claim_frames(text: str) -> Iterator[tuple[str, list[tuple[int, str]]]]:
    """Return a sentence and its immediate children at their original offsets."""
    host, children = [], []
    depth = pos = start = 0
    for token in _CLAUSE_TOKEN.finditer(text + "\n"):
        mark = token.group()
        if mark == "(":
            if not depth:
                opening = token.start()
            depth += 1
        elif mark == ")" and depth:
            depth -= 1
            if depth:
                continue
            inner = text[opening + 1:token.start()]
            if _PR_SUBJECT.search(inner) or _PREDICATE.search(inner) or _EVENT_HEADING.search(inner):
                host.append(text[pos:opening])
                children.append((opening - start, inner))
                # Preserve positions while rejoining an interrupted subject and verb.
                host.append(" " * (token.end() - opening))
                pos = token.end()
        elif not depth and mark != ")":
            host.append(text[pos:token.start()])
            if "?" not in mark:
                yield "".join(host), children
            host, children = [], []
            pos = start = token.end()
    if depth:
        yield from _claim_frames(text[start:].replace("(", " "))


# A time adjunct has its own subject and predicate. Remove only that span,
# leaving the main clause (including its own auxiliary or negation) intact.
_TIME_LINK = re.compile(
    r"(?:在|于|自从|自|\b(?P<english>after|before|once|when|following)\b"
    r"(?:\s+(?P<nominal>(?:the\s+)?(?:merge|approval)\s+of))?(?:\s+the)?)\s*$", re.I,
)
_EN_TIME_END = re.compile(
    r"\b(?:merged|landed|approved|reviewed)\b(?!\s+(?:and|then)\s+(?:merged|landed|approved|reviewed)\b)"
    r"(?:\s+(?:into|to|on)\s+[\w./-]+)?", re.I,
)


def _separate_time_clauses(text: str, children: list[tuple[int, str]]) -> str:
    """Keep the outer predicate and place temporal dependents in their own scope."""
    spans = []
    previous = None
    for subject in _PR_SUBJECT.finditer(text):
        parent, previous = previous, subject
        link = _TIME_LINK.search(text, 0, subject.start())
        if not link or not (subject["other"] or (parent and parent["other"])):
            continue
        left, right = link.start(), subject.end()
        if not link["nominal"]:
            end = _EN_TIME_END if link["english"] else _ZH_TIME_END
            predicate = end.search(text, right)
            if not predicate or re.search(r"[,;:]", text[right:predicate.start()]):
                continue
            if _PR_REFERENCE.search(text, right, predicate.start()):
                continue
            right = predicate.end()
        # An explicit past fact inside an adjunct still belongs to its own PR.
        # Keep a prospective "once ... is merged" as a condition.
        body = text[subject.start():right]
        if not link["nominal"] and (subject["other"] or not link["english"]
                                    or re.search(r"\b(?:was|were|had)\b", body, re.I)):
            children.append((subject.start(), body))
        # Paired commas delimit a medial adjunct, not three unrelated claims.
        before = text[:left].rstrip()
        after = text[right:].lstrip()
        if before.endswith(",") and after.startswith(","):
            left, right = len(before) - 1, len(text) - len(after) + 1
        spans.append((left, right))
    if not spans:
        return text
    children.sort(key=lambda child: child[0])
    for left, right in reversed(spans):
        text = text[:left] + " " * (right - left) + text[right:]
    return text


def _predicate_scope(clause: str) -> str:
    """A reference in a trailing adjunct does not own the preceding verb."""
    predicate = _PREDICATE.search(clause)
    if predicate:
        adjunct = _ADJUNCT.search(clause, predicate.end())
        if adjunct and _PR_SUBJECT.search(clause, adjunct.end()):
            return clause[:adjunct.start()].rstrip()
    return clause


def _other_pr(clause: str, external: bool) -> bool:
    previous = None
    for ref in _PR_REFERENCE.finditer(clause):
        other = ref["other"] is not None
        if previous and clause[previous.end():ref.start()].strip().lower() in {"和", "与", "及", "以及", "、", "and", "&"}:
            external = external and other
        else:
            external = other
        previous = ref
    return external


def _claim_clauses(host: str, children: list[tuple[int, str]], path: tuple = (),
                   external: bool = False) -> Iterator[tuple[tuple, str, bool, bool, bool]]:
    """Emit assertions in source order. Each parenthesis has local subject and event state."""
    # Keep a heading before its children even when its only assertion is inside them.
    host = _separate_time_clauses(host, children)
    boundaries = {0, len(host)}
    for comma in re.finditer(",", host):
        boundaries.add(comma.end())
    for heading in _EVENT_HEADING.finditer(host):
        boundaries.update(heading.span())
    cuts = sorted(boundaries)
    subs = [host[a:b].rstrip(",") for a, b in zip(cuts, cuts[1:])]
    pending = iter(children)
    child = next(pending, None)

    def children_until(limit):
        nonlocal child
        while child and child[0] < limit:
            position, text = child
            child = next(pending, None)
            prefix = host[host.rfind(",", 0, position) + 1:position]
            if _CONDITION.search(prefix):
                continue
            subject = _other_pr(prefix, external)
            for index, (inner, nested) in enumerate(_claim_frames(text)):
                yield from _claim_clauses(inner, nested, path + ((position, index),), subject)

    for i, offset, part, other, continuation, observed in _host_predicates(subs, external):
        yield from children_until(cuts[i] + offset)
        yield path, part, other, continuation, observed
        external = other
    yield from children_until(len(host))


def _host_predicates(subs: list[str], external: bool) -> Iterator[tuple[int, int, str, bool, bool, bool]]:
    conditional = False
    previous = ""
    for i, sub in enumerate(subs):
        cursor = 0
        following = subs[i + 1].strip() if i + 1 < len(subs) else ""
        for index, group in enumerate(_CONTRAST.split(sub)):
            contrast = index > 0
            group = group.strip()
            if not group:
                continue
            if contrast or not (_COORDINATION.match(group) or _ELLIPTICAL_PREDICATE.match(group)):
                conditional = False
            if i and not index and re.match(r"^(?:再|方可|才能|届时)", group):
                timing = _MERGE_TIME.search(subs[i - 1].rstrip())
                if timing and timing.end() == len(subs[i - 1].rstrip()):
                    conditional = True
            cursor = sub.index(group, cursor)
            group_start = cursor
            cursor += len(group)
            start = 0
            for boundary in _PREDICATE_END.finditer(group):
                # A shared subject list is not a predicate boundary.
                fragment = group[start:boundary.start()]
                clause = fragment.strip()
                if (boundary.group() and re.search(_PR_NOUN + r"$", clause, re.I)
                        and _PR_REFERENCE.match(group[boundary.end():].lstrip())):
                    continue
                offset = group_start + start + len(fragment) - len(fragment.lstrip())
                start = boundary.end()
                if not clause:
                    continue
                predicate = _PREDICATE.search(clause)
                offset += predicate.start() if predicate else len(clause)
                clause = _predicate_scope(" ".join(clause.split()))
                external = _other_pr(clause, external)
                # A condition governs the coordinated verbs, but a later
                # modal must not erase a fact already stated to its left.
                marker = _NONASSERTION_RE.search(clause)
                clause, observed = _timed_merge(clause, following)
                factual = clause[:marker.start()].rstrip() if marker else clause
                if conditional or (marker and marker["comparison"]):
                    factual = ""
                # An explicit echo repeats the last predicate on a new subject.
                if previous and factual and _ECHO.search(factual) and _PR_REFERENCE.search(factual):
                    factual = previous
                previous = factual
                continuation = not contrast and (not _PR_REFERENCE.search(clause) or _CURRENT_OBJECT_RE.match(clause))
                yield i, offset, factual, external, bool(continuation), observed and not marker
                conditional |= bool(marker or _NEGATED_REVIEW.search(clause))
                contrast = False


_STATUS_KEY = (
    r"(?<![a-z0-9_])(?:(?:current\s+|final\s+|terminal\s+)?"
    r"(?:pr|mr|pull\s+request|merge\s+request|platform|merge)[ _-]+(?:status|state)|"
    r"(?:current|final|terminal)\s+(?:status|state)|(?:^|(?<=:)\s*)(?:status|state)|"
    r"pr|mr|pull\s+request|"
    r"(?:平台|当前|合入|合并|[pm]r\s*)?状态|终态)"
    r"\s*[\x22'”’]?\s*(?:[:=]+|[–—]|is\b|为|是)\s*(?:(?:now|currently)\s+)?[\x22'“‘「『]?\s*"
)
_MERGE_VERB = rf"(?:合入|合并(?!请求|了?\s*{_COUNT})|并入)"
# Perfective 了 can follow the verb itself or the destination.
_AFTER_MERGE = re.compile(
    r"\s*(?:(?:到|至|进)\s*)?(?:(?:上游|目标|稳定|主)?分支|主线|主干|上游|[a-z0-9_./-]+)?"
    r"\s*(?:之|以)?[前后]", re.I,
)
_MERGE_TIME = re.compile(rf"{_MERGE_VERB}(?:完成|成功)?{_AFTER_MERGE.pattern}", re.I)
_ZH_TIME_END = re.compile(rf"(?:{_MERGE_VERB}|获批|通过|批准)(?:完成|成功|了)?{_AFTER_MERGE.pattern}", re.I)
_ACTION_TENSE = re.compile(
    r"(?P<past>已|昨天|此前|刚才|了(?!解))|"
    r"请|将|会|再|待|计划|记得|务必|需|须|应|可|方能|才能"
)


def _timed_merge(clause: str, following: str) -> tuple[str, bool]:
    """Read the action governed by 前/后 before a request or modal is clipped."""
    timing = _MERGE_TIME.search(clause)
    if not timing:
        return clause, False
    prefix = clause[:timing.start()]
    # Keep explicit completion and denial independent of later instructions.
    if re.search(r"(?:已|未|没|昨日|昨天|此前|曾经)[^,，。]{0,24}$", prefix):
        return clause, False
    action = clause[timing.end():].strip() or following
    tense = _ACTION_TENSE.search(action)
    # An observed consequence can establish completion. A different PR or
    # event in the next clause cannot supply evidence for this predicate.
    if (timing.group().endswith("后") and tense and tense["past"]
            and not _PR_REFERENCE.search(action)):
        return clause, True
    return prefix.rstrip(), False


_MERGE_RESULT = (
    r"(?:\s*了|(?:到|至|进)?\s*(?:主线|主干|上游|(?:目标|稳定|主)?分支|[a-z0-9_./-]+)\s*了"
    r"|(?:已(?:经)?)?(?:完成|成功))"
)
# With an inherited auxiliary, the participle itself supplies the predicate.
# Keep the stricter standalone form for ambiguous fragments (e.g. "merged files").
_EN_PARTICIPLE = re.compile(
    r"^(?:(?:also|later|already|now|just|[a-z]+ly)\s+)*"
    rf"(?P<verb>merged|landed|approved)\b(?!\s*[:=]|\s+(?:{_PR_NOUN}|files?|branches|code)\b)", re.I,
)
# Intermediate participles (e.g. "reviewed, tested and ...") can share
# the auxiliary without themselves asserting a platform state.
_EN_COORDINATED = re.compile(r"^(?:[a-z]+ly\s+)*[a-z]+ed$", re.I)
_EN_REVIEW_DONE = re.compile(
    r"\b(?:(?:has|have|had|is|are|was|were|been)\s+(?:(?:already|just|now|[a-z]+ly)\s+)*"
    r"(?:approved|reviewed)|passed\s+(?:(?:code|manual|human)\s+)?review)\b", re.I,
)
_EN_PAST = re.compile(
    r"^(?:(?:also|later|finally|already|now|successfully|officially|just)\s+)*"
    r"(?P<verb>merged|landed|approved)(?=\s+(?:to|into|in|on|by|at|upstream|yesterday|successfully|today|after)\b|$)", re.I,
)
_CI = r"(?<![a-z])ci(?![a-z])(?:\s*(?:checks?|tests?|检查|检测|测试|流水线|构建))?"
_REVIEW = r"(?:人工|代码)?(?:评审|审批|审核|审查)"
_CHECK = rf"(?:{_CI}|{_REVIEW})"
_TIME = (r"(?:于|在)?\s*(?:[今昨前当][天日]|昨晚|近日|日前|刚刚|此前|(?:本|上)周[一二三四五六日]?|"
         r"(?:\d{4}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*日|\d{4}[-/]\d{1,2}[-/]\d{1,2})"
         r"(?:凌晨|上午|中午|下午|晚上)?(?:\s*\d{1,2}[:点时]\d{0,2}分?)?")
_AGENT = rf"(?:(?!批准|等待|[未没待]|{_MERGE_VERB}|通过)[\w .@-]){{1,32}}?"
_ASPECT = re.compile(rf"(?P<pending>未|没(?:有)?|等待|待)|(?P<done>已(?:经)?|此前|先前|曾经|{_TIME})")
_CHECK_LIST = rf"{_CHECK}(?:\s*(?:和|与|及|以及|、)\s*{_CHECK})*"
# All three predicates accept the same time, actor, object and polarity.
_ZH_CLAIM = re.compile(
    rf"(?:{_ASPECT.pattern})?\s*"
    rf"(?:{_TIME}\s*)?(?:(?:由|被)\s*{_AGENT}\s*)?(?:{_CURRENT_OBJECT}\s*)?"
    r"(?:(?:被|成功|完成|正式|最终|顺利)\s*){0,2}"
    rf"(?:(?P<merge>{_MERGE_VERB})(?P<result>{_MERGE_RESULT})?"
    rf"|(?P<review>获(?:得)?(?P<obtained>了)?\s*(?:{_AGENT})?批准?|批准)"
    rf"|通过(?P<perfect>了)?\s*(?P<checks>{_CHECK_LIST}))(?P<suffix>了)?"
)
_CHECK_RESULT = re.compile(
    rf"(?:(?P<ci>{_CI})|(?P<review>{_REVIEW}))\s*:?\s*"
    rf"(?:(?:has|have|is|was|were|already)\s+)*(?:均|全部|都)?\s*"
    rf"(?:已(?:经)?\s*)?(?:{_TIME}\s*)?(?:均|全部|都|成功)?\s*"
    r"(?P<result>passed\b|green\b|succeeded\b|failed\b|red\b|not (?:yet )?passed\b|通过|失败|(?:尚|还)?未通过|不通过)"
)
_PENDING_MERGE = re.compile(
    r"\b(?:(?:not|never|(?:has|have|had|is|was|were|are)n['’]t) (?:yet )?(?:been )?merged|"
    r"(?:awaiting|pending|waiting for) (?:a )?merge|"
    r"unmerged|yet to be merged)\b"
)
_PENDING_REVIEW = re.compile(
    rf"\b(?:not (?:yet )?(?:been )?approved|awaiting review|changes requested)\b"
    rf"|(?:未|没(?:有)?|等待|待)(?:获|通过)?{_REVIEW}|(?:等待|待){_AGENT}批准|要求修改"
)
_EN_COMPLETED = re.compile(
    rf"(?:\b(?:{_PR_NOUN}|it|this|review)\s+|^(?=has |was |is |already |been |just ))"
    r"(?:(?:has|have|is|are|was|were|been|now|already|also|since|successfully|just|yesterday)\s+)*(merged|landed|approved)\b"
    r"|\breview(?:[ _-](?:status|state))?\s*[:=]\s*(approved|merged)\b"
    rf"|\b(merged|approved) (?:this |the |the current ){_PR_NOUN}\b"
)
_MERGE_STATUS = re.compile(
    _STATUS_KEY + r"(merged|not[ _-](?:yet[ _-])?merged|unmerged|open|pending|blocked|"
    r"approved_unmerged|approved_awaiting_merge|pending_merge|awaiting_merge)(?![a-z0-9_])"
    r"|\b(?:is_)?merged\s*[\x22']?\s*[:=]\s*(true|false)\b"
)


def _platform_claims(text: str) -> Iterator[tuple[str, bool]]:
    """Read each asserted status independently, including shared completed tense."""
    normalized = _plain_claims(text).casefold()
    for host, children in _claim_frames(normalized):
        completed_in = {}
        for path, part, external, continuation, observed in _claim_clauses(host, children):
            inherited = completed_in.pop(path, False) and continuation
            completed = False
            if external or not part:
                continue
            part = " ".join(part.split())
            # "PR is [not yet] merged" is both a status label and a verbal
            # predicate. Emit its value once, without hiding separate claims.
            status_values = set()
            for status in _MERGE_STATUS.finditer(part):
                yield "merge", status[1] == "merged" or status[2] == "true"
                if status[1]:
                    status_values.add(status.span(1))
            # A completed review can lend its tense without implying approval.
            for marker in _ASPECT.finditer(part):
                completed = bool(marker["done"])
            for result in _CHECK_RESULT.finditer(part):
                if part[result.end():].startswith(("后", "前")):
                    continue
                completed = result["result"] in {"passed", "green", "succeeded", "通过"}
                yield "CI" if result["ci"] else "review", completed
            for claim in _ZH_CLAIM.finditer(part):
                timed = _AFTER_MERGE.match(part[claim.end():])
                if timed and not (claim["merge"] and (observed or claim["done"])):
                    continue
                if not (claim["pending"] or claim["done"] or claim["perfect"] or claim["obtained"]
                        or claim["suffix"] or claim["result"]
                        or (timed and observed) or (inherited and claim.start() == 0)):
                    continue
                completed = not claim["pending"]
                if claim["checks"]:
                    if re.search(_CI, claim["checks"]):
                        yield "CI", completed
                    if re.search(_REVIEW, claim["checks"]):
                        yield "review", completed
                else:
                    yield "merge" if claim["merge"] else "review", completed
            for pending in _PENDING_MERGE.finditer(part):
                completed = False
                if pending.span() not in status_values:
                    yield "merge", False
            if _PENDING_REVIEW.search(part):
                completed = False
                yield "review", False
            for claim in _EN_COMPLETED.finditer(part):
                completed = True
                if claim.span(1) in status_values:
                    continue
                verb = next(group for group in claim.groups() if group)
                yield "review" if verb == "approved" else "merge", True
            if _EN_REVIEW_DONE.search(part) or (inherited and _EN_COORDINATED.match(part)):
                completed = True
            past = (_EN_PARTICIPLE if inherited else _EN_PAST).match(part)
            if past:
                completed = True
                yield "review" if past["verb"] == "approved" else "merge", True
            completed_in[path] = completed


def _merge_claim_conflict(text: str, merged: bool) -> bool:
    return any(kind == "merge" and value != merged for kind, value in _platform_claims(text))


def _platform_claim_conflict(text: str, state: dict[str, Any] | None) -> str | None:
    merged = bool(state and state["merge_status"] == "merged")
    for kind, value in _platform_claims(text):
        if kind == "merge" and value != merged:
            return kind
        if not state:
            continue
        if kind == "CI" and state["ci_status"] != ("passed" if value else "failed"):
            return kind
        if kind == "review" and (state["review_status"] == "approved") != value:
            return kind
    return None


def build_delivery_preview(
    *,
    change_id: str,
    base_repo_dir: Path,
    base_commit: str,
    series: list[dict[str, Any]],
    source_repo: str,
    source_branch: str,
    upstream_repo: str,
    target_branch: str,
    pr_title: str,
    pr_purpose: str,
    compile_receipt: dict[str, Any] | None = None,
    platform_events: list[dict[str, Any]] | None = None,
    current_pr_head: str | None = None,
    require_ai_attribution: bool = False,
    expected_reviewed_tree: str | None = None,
    expected_series_digest: str | None = None,
    expected_patch_digest: str | None = None,
    allow_tree_equivalent_split: bool = False,
) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    license_audit: list[dict[str, Any]] = []
    all_errors: list[str] = []
    resolved_base_commit = _resolve_base_commit(base_repo_dir, base_commit)

    # 1. Fork & target branch check
    fork_ok, fork_errs = verify_fork_and_target(
        source_repo=source_repo, source_branch=source_branch,
        upstream_repo=upstream_repo, target_branch=target_branch, base_repo_dir=base_repo_dir,
    )
    if fork_ok:
        steps.append(make_step_record(
            "fork_and_branch_check", "passed",
            receipt={"command": "delivery_preview.verify_fork_and_target", "exit_code": 0, "env_summary": {"source": f"{source_repo}:{source_branch}", "target": f"{upstream_repo}:{target_branch}"}},
        ))
    else:
        all_errors.extend(fork_errs)
        steps.append(make_step_record("fork_and_branch_check", "blocked", recovery_condition="; ".join(fork_errs)))

    # 2. Dependency order check
    order_errs = validate_delivery_series(series, allow_tree_equivalent_split)
    if not order_errs:
        steps.append(make_step_record(
            "dependency_order_check", "passed",
            receipt={"command": "delivery_preview.check_dependency_order", "exit_code": 0, "env_summary": {"count": len(series)}},
        ))
    else:
        all_errors.extend(order_errs)
        steps.append(make_step_record("dependency_order_check", "blocked", recovery_condition="; ".join(order_errs)))
        series = []

    # 3. Per-patch metadata & target-project license checks
    patch_errs: list[str] = []
    for item in series:
        repo_for_patch = item.get("target_repo", upstream_repo)
        vres = validate_patch(
            item["patch_text"],
            target_repo=repo_for_patch,
            require_signoff=True,
            require_ai_attribution=require_ai_attribution,
        )
        license_audit.extend(vres["license_audit"])
        if not vres["ok"]:
            patch_errs.extend(f"{item['patch_id']}: {e}" for e in vres["errors"])

    if order_errs:
        steps.append(make_step_record("patch_metadata_and_license", "not_run", required=False,
                                      reason="invalid delivery series"))
    elif not patch_errs:
        steps.append(make_step_record(
            "patch_metadata_and_license", "passed",
            receipt={"command": "patch_engine.validate_patch", "exit_code": 0, "env_summary": {"patches": len(series), "licenses_checked": len(license_audit)}},
        ))
    else:
        all_errors.extend(patch_errs)
        steps.append(make_step_record("patch_metadata_and_license", "blocked", recovery_condition="; ".join(patch_errs)))

    # 4. Clean-baseline replay (only if prior structural gates passed)
    replay_res = None
    if not all_errors:
        replay_res = replay_series_in_isolated_repo(base_repo_dir, resolved_base_commit, [x["patch_text"] for x in series])
        if replay_res["ok"]:
            steps.append(make_step_record(
                "clean_baseline_replay", "passed",
                receipt={"command": "git am (isolated)", "exit_code": 0, "env_summary": replay_res},
            ))
            binding_errors: list[str] = []
            if allow_tree_equivalent_split is True:
                provenance = compile_receipt if isinstance(compile_receipt, dict) else {}
                reviewed_digest = expected_series_digest or provenance.get("series_digest")
                if reviewed_digest != replay_res["series_digest"]:
                    binding_errors.extend(split_attribution_errors(provenance.get("reviewed_attribution"), series))
            if allow_tree_equivalent_split and not (
                isinstance(expected_reviewed_tree, str) and expected_reviewed_tree.strip()
            ):
                binding_errors.append(
                    "allow_tree_equivalent_split requires explicit expected_reviewed_tree to verify tree equivalence"
                )
            if expected_reviewed_tree is not None and replay_res["final_tree"] != expected_reviewed_tree:
                binding_errors.append("delivery replay final_tree does not match reviewed target tree")
            if (
                expected_series_digest is not None
                and not allow_tree_equivalent_split
                and replay_res["series_digest"] != expected_series_digest
            ):
                binding_errors.append("delivery patch series digest differs from reviewed patch digest")
            if binding_errors:
                all_errors.extend(binding_errors)
                steps.append(make_step_record(
                    "delivery_review_tree_binding",
                    "blocked",
                    recovery_condition="; ".join(binding_errors),
                    receipt={
                        "command": "delivery_preview.verify_review_binding",
                        "exit_code": 1,
                        "env_summary": {
                            "expected_reviewed_tree": expected_reviewed_tree,
                            "actual_final_tree": replay_res["final_tree"],
                            "expected_series_digest": expected_series_digest,
                            "actual_series_digest": replay_res["series_digest"],
                            "allow_tree_equivalent_split": allow_tree_equivalent_split,
                        },
                    },
                ))
            elif (
                expected_reviewed_tree is not None
                or expected_series_digest is not None
                or allow_tree_equivalent_split
            ):
                steps.append(make_step_record(
                    "delivery_review_tree_binding",
                    "passed",
                    receipt={
                        "command": "delivery_preview.verify_review_binding",
                        "exit_code": 0,
                        "env_summary": {
                            "expected_reviewed_tree": expected_reviewed_tree,
                            "actual_final_tree": replay_res["final_tree"],
                            "expected_series_digest": expected_series_digest,
                            "actual_series_digest": replay_res["series_digest"],
                            "allow_tree_equivalent_split": allow_tree_equivalent_split,
                        },
                    },
                ))
        else:
            all_errors.append(replay_res["error"])
            steps.append(make_step_record(
                "clean_baseline_replay", "failed",
                receipt={"command": "git am (isolated)", "exit_code": 1, "env_summary": replay_res},
            ))
    else:
        steps.append(make_step_record("clean_baseline_replay", "not_run", required=False, reason="blocked by earlier metadata/fork/order checks"))

    # 5. Compile receipt binding (unified strict provenance & kind validation)
    if order_errs:
        steps.append(make_step_record("delivery_compile", "not_run", required=False,
                                      reason="invalid delivery series"))
    elif compile_receipt is not None:
        compile_receipt_out: dict[str, Any] = dict(compile_receipt) if isinstance(compile_receipt, dict) else {}
        raw_env = compile_receipt_out.get("env_summary")
        env_sum: dict[str, Any] = dict(raw_env) if isinstance(raw_env, dict) else ({"raw_env_summary": raw_env} if raw_env is not None else {})

        replay_ok = isinstance(replay_res, dict) and bool(replay_res.get("ok"))
        actual_final_tree = replay_res.get("final_tree") if replay_ok else None
        actual_series_digest = replay_res.get("series_digest") if replay_ok else None
        single_patch_digest = (
            compute_patch_digest(series[0]["patch_text"])
            if len(series) == 1
            else None
        )
        _, compile_errors, compile_diag = validate_compile_receipt(
            compile_receipt,
            expected_base_commit=resolved_base_commit,
            expected_target_tree=actual_final_tree,
            require_target_tree_verified=True,
            actual_series_digest=actual_series_digest,
            expected_series_digest=expected_series_digest,
            expected_single_patch_digest=single_patch_digest,
            expected_patch_digest=expected_patch_digest,
            require_patch_digest=(len(series) == 1 and not allow_tree_equivalent_split),
            allow_tree_equivalent_split=allow_tree_equivalent_split,
            expected_reviewed_tree=expected_reviewed_tree,
            label="compile_receipt",
        )
        env_sum.update(compile_diag)

        if compile_errors:
            all_errors.extend(compile_errors)
            env_sum["compile_receipt_validation_errors"] = list(compile_errors)
            if not isinstance(compile_receipt_out.get("command"), str) or not compile_receipt_out["command"].strip():
                compile_receipt_out["command"] = "delivery_preview.verify_compile_receipt"
            orig_ec = compile_receipt_out.get("exit_code")
            if not (type(orig_ec) is int and orig_ec != 0):
                env_sum["original_exit_code"] = orig_ec
                compile_receipt_out["exit_code"] = 1
            compile_receipt_out["env_summary"] = env_sum
            steps.append(make_step_record("delivery_compile", "failed", receipt=compile_receipt_out))
        else:
            compile_receipt_out["exit_code"] = 0
            compile_receipt_out["env_summary"] = env_sum
            steps.append(make_step_record("delivery_compile", "passed", receipt=compile_receipt_out))
    else:
        steps.append(make_step_record("delivery_compile", "not_run", required=False, reason="offline preview without target build execution"))

    # 6. Platform state evaluation (optional)
    plat_state = None
    platform_errors = []
    if platform_events and not (isinstance(current_pr_head, str) and current_pr_head.strip()):
        platform_errors.append("platform events require the current PR head")
    elif platform_events is not None and current_pr_head:
        plat_state = evaluate_platform_state(current_head_commit=current_pr_head, platform_events=platform_events)

    is_merged = bool(isinstance(plat_state, dict) and plat_state.get("merge_status") == "merged")
    merge_status = "merged" if is_merged else "not_merged"
    stale_invalidated = bool(plat_state and plat_state["stale_approvals_invalidated"])
    title_conflict = _platform_claim_conflict(pr_title, plat_state)
    summary_conflict = _platform_claim_conflict(pr_purpose, plat_state)
    if title_conflict:
        platform_errors.append(f"PR title contradicts the verified {title_conflict} state")
        pr_title = f"[title withheld pending {title_conflict}-state verification]"
    if summary_conflict:
        platform_errors.append(f"PR purpose contradicts the verified {summary_conflict} state")
        pr_purpose = f"[summary withheld pending {summary_conflict}-state verification]"
    if platform_errors:
        all_errors.extend(platform_errors)
        steps.append(make_step_record("platform_state_check", "blocked", recovery_condition="; ".join(platform_errors)))
    pr_preview_structured: dict[str, Any] = {
        "title": pr_title,
        "summary": pr_purpose,
        "target_branch": target_branch,
        "merged": is_merged,
        "merge_status": merge_status,
    }
    if stale_invalidated:
        pr_preview_structured["stale_approvals_invalidated"] = True

    pr_preview_md = "\n".join([
        f"# {pr_title}",
        "",
        f"- **Source (Personal Fork)**: `{source_repo}` @ `{source_branch}`",
        f"- **Target (Upstream)**: `{upstream_repo}` @ `{target_branch}`",
        f"- **Base Commit**: `{resolved_base_commit}`",
        f"- **Merge Status**: `{merge_status}` (merged=`{str(is_merged).lower()}`)",
        f"- **Remote Push Performed**: `false` (local preview only)",
        "",
        "## Purpose & Scope",
        pr_purpose,
        "",
        "## Patches",
        *[f"- `{x['patch_id']}` (depends_on={x.get('depends_on') or []})" for x in series],
    ])

    return build_report(
        workflow_id="community-delivery",
        assessment_id="W05",
        change_id=change_id,
        repo_commits={upstream_repo: resolved_base_commit},
        steps=steps,
        findings=[{"error": e} for e in all_errors],
        license_audit=license_audit,
        metadata={
            "remote_write": False,
            "pr_preview": pr_preview_structured,
            "pr_preview_markdown": pr_preview_md,
            "replay": replay_res,
            "per_step_trees": replay_res.get("per_step_trees", []) if isinstance(replay_res, dict) else [],
            "series_digest": (
                replay_res["series_digest"]
                if isinstance(replay_res, dict) and "series_digest" in replay_res
                else compute_series_digest(resolved_base_commit, [x["patch_text"] for x in series])
            ),
            "expected_reviewed_tree": expected_reviewed_tree,
            "expected_series_digest": expected_series_digest,
            "allow_tree_equivalent_split": allow_tree_equivalent_split,
            "platform_state": plat_state,
        },
    )
