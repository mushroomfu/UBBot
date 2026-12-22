#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Multi-Workflow Linkage Runner: W04 -> W01 -> W02 -> [optional W03] -> W05 (P11).

Executes all four UBBot workflows (plus on-demand W03 independent recheck under W02)
under a single `change_id` inside an isolated `ExecutionContext`, binding every receipt
to `(change_id, repo_commits, patch_digest)`.

Enforces Design Plan §3.3 & §7.3 mid-flight mutation invalidation via `ExecutionContext`:
- If the candidate patch mutates after W02/W03 receipts were recorded, re-initializing
  `ExecutionContext` with the new `patch_digest` automatically marks prior W02/W03
  receipts `stale` (while leaving pre-patch W04 triage untouched) and BLOCKS W05 delivery
  handoff until re-verified against the updated `patch_digest`.

Accounts separately for syntax verification, tree integrity verification, host compile
gate verification, and real project unit test execution (never misreporting tree checks
as passing unit tests).
"""
from __future__ import annotations

import ast
import configparser
import fnmatch
import glob
import hashlib
import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict, deque
from pathlib import Path
from typing import Any

try:
    import tomllib  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

UBBOT_ROOT = Path(__file__).resolve().parents[1]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.code_review import review_change
from engines.compile_runner import (
    HOST_COMPILE_KIND as _VERIFICATION_KIND,
    W01_COMPILE_CHECK_SCRIPT as _W01_COMPILE_CHECK_SCRIPT,
    _CSyntaxError,
    _CSyntaxParser,
    _tokenize_c,
    run_compile_verification,
    validate_c_syntax,
)
from engines.delivery_preview import (
    build_delivery_preview,
    checkout_isolated_base,
    compute_series_digest,
    replay_one_patch,
    replay_series_in_isolated_repo,
    reviewed_attribution,
    split_attribution_errors,
    validate_delivery_series,
)
from engines.execution_context import ExecutionContext
from engines.kdebug_runner import ProgressiveEvidenceOracle, triage_incident
from engines.patch_engine import validate_patch
from engines.recheck_component import compute_patch_digest, run_isolated_recheck_process
from engines.report_schema import make_step_record

_DEFAULT_PYTEST_FILES: tuple[str, ...] = ("test*.py", "*_test.py")
_DEFAULT_PYTEST_CLASSES: tuple[str, ...] = ("Test*",)
_DEFAULT_PYTEST_FUNCTIONS: tuple[str, ...] = ("test*",)
_VALID_IDENT_GLOB_CHARS_RE = re.compile(r"^[A-Za-z0-9_*?\[\]!-]+$")
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_PYTEST_PROGRESS_PCT_RE = re.compile(
    r"^(?:(?:\S+\.py)\s+)?([.FEsxX]+)\s+\[\s*(?:\d{1,3}%|\d+/\d+)\]$"
)
_PYTEST_VERBOSE_ITEM_RE = re.compile(
    r"^\S+::\S+\s+(?:PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b(?:\s+\[\s*(?:\d{1,3}%|\d+/\d+)\])?$"
)
_PYTEST_BARE_PROGRESS_RE = re.compile(r"^[.FEsxX]+$")
_PYTHON_BIN_RE = re.compile(r"^(?:python(?:\d+(?:\.\d+)*)?|py)(?:\.exe)?$", re.IGNORECASE)
_PYTEST_BIN_NAMES = frozenset({"pytest", "pytest.exe", "py.test", "py.test.exe"})

__all__ = [
    "_CSyntaxError",
    "_CSyntaxParser",
    "_tokenize_c",
    "_w01_compile_gate_main",
    "build_w03_benchmark_session_receipt",
    "run_end_to_end_linkage",
    "validate_c_syntax",
    "validate_replayed_tree_syntax_and_cleanliness",
]


def _git_ls_files(repo_dir: Path) -> tuple[bool, list[str], str]:
    """List tracked repository paths via `git -c core.quotePath=false ls-files -z`."""
    r_ls = subprocess.run(
        ["git", "-C", str(repo_dir), "-c", "core.quotePath=false", "ls-files", "-z"],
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


def validate_replayed_tree_syntax_and_cleanliness(
    repo_dir: Path,
    expected_tree: str | None = None,
) -> tuple[bool, list[str]]:
    """Verify Git tree identity, working-tree cleanliness, conflict markers, and C/Python syntax (UTF-8 NUL-safe)."""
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

    ls_ok, tracked, ls_err = _git_ls_files(repo)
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


def _w01_compile_gate_main(exp_tree: str) -> int:
    """Subprocess entrypoint for W01 host C syntax and replayed-tree gate."""
    if hasattr(sys.stderr, "reconfigure"):
        try:
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ok, errors = validate_replayed_tree_syntax_and_cleanliness(
        Path.cwd(), expected_tree=exp_tree
    )
    if not ok:
        for err in errors:
            print(err, file=sys.stderr)
        return 1
    ls_ok, tracked, ls_err = _git_ls_files(Path.cwd())
    if not ls_ok:
        print(f"git ls-files failed: {ls_err}", file=sys.stderr)
        return 1
    print(f"w01_host_c_syntax_verified tree={exp_tree} files={len(tracked)}")
    return 0


def _compute_w03_runner_binding_sha256(
    *,
    subject_id: str,
    challenge: str,
    recheck_session_id: str,
    excluded_session_id: str,
    target_version: str,
    tree_or_patch_sha256: str,
    read_files_sha256: dict[str, str],
) -> str:
    canonical_reads = json.dumps(
        read_files_sha256,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    payload = (
        f"ubbot-w03-v1|{subject_id}|{challenge}|{recheck_session_id}|"
        f"{excluded_session_id}|{target_version}|{tree_or_patch_sha256}|{canonical_reads}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_w03_benchmark_session_receipt(
    task_dir: Path,
    *,
    recheck_session_id: str,
    excluded_author_session_id: str,
    target_version: str = "v2",
    read_v2_relpaths: list[str] | None = None,
) -> dict[str, Any]:
    """Build a verifiable W03 benchmark session receipt matching `verifier_w03.py`."""
    task_path = Path(task_dir).resolve()
    env_doc = json.loads((task_path / "environment.json").read_text(encoding="utf-8"))
    opaque_id = str(env_doc["opaque_id"])
    session_challenge = str(env_doc.get("session_challenge") or "")

    resolved_target_version = target_version
    if resolved_target_version == "v2":
        ef_path = task_path / "fixture" / "existing_findings.json"
        if ef_path.is_file():
            ef_doc = json.loads(ef_path.read_text(encoding="utf-8"))
            cur_ver = ef_doc.get("current_target_version")
            if isinstance(cur_ver, str) and cur_ver.strip():
                resolved_target_version = cur_ver.strip()

    v2_root = (task_path / "fixture" / "revisions" / "v2").resolve()
    if not v2_root.is_dir():
        raise FileNotFoundError(f"W03 v2 fixture directory not found: {v2_root}")

    entries: list[tuple[str, bytes]] = []
    for p in v2_root.rglob("*"):
        if p.is_file():
            entries.append((p.relative_to(v2_root).as_posix(), p.read_bytes()))
    entries.sort(key=lambda item: item[0])

    tree_h = hashlib.sha256()
    all_v2_files_sha: dict[str, str] = {}
    for rel, raw in entries:
        tree_h.update(rel.encode("utf-8"))
        tree_h.update(b"\x00")
        tree_h.update(raw)
        tree_h.update(b"\x00")
        all_v2_files_sha[rel] = hashlib.sha256(raw).hexdigest()
    v2_tree_sha256 = tree_h.hexdigest()

    if read_v2_relpaths is None:
        read_v2_files_sha256 = dict(all_v2_files_sha)
    else:
        read_v2_files_sha256 = {}
        for raw_rel in sorted(set(read_v2_relpaths)):
            norm_rel = raw_rel.strip().replace("\\", "/")
            if norm_rel.startswith("revisions/v2/"):
                norm_rel = norm_rel[len("revisions/v2/"):]
            if norm_rel not in all_v2_files_sha:
                raise FileNotFoundError(f"Requested v2 file not found under {v2_root}: {raw_rel!r}")
            read_v2_files_sha256[norm_rel] = all_v2_files_sha[norm_rel]

    runner_binding_sha256 = _compute_w03_runner_binding_sha256(
        subject_id=opaque_id,
        challenge=session_challenge,
        recheck_session_id=recheck_session_id,
        excluded_session_id=excluded_author_session_id,
        target_version=resolved_target_version,
        tree_or_patch_sha256=v2_tree_sha256,
        read_files_sha256=read_v2_files_sha256,
    )
    return {
        "receipt_format": "ubbot-w03-session-receipt-v1",
        "recheck_session_id": recheck_session_id,
        "bound_opaque_id": opaque_id,
        "subject_id": opaque_id,
        "excluded_author_session_id": excluded_author_session_id,
        "excluded_session_id": excluded_author_session_id,
        "target_version": resolved_target_version,
        "v2_tree_sha256": v2_tree_sha256,
        "tree_or_patch_sha256": v2_tree_sha256,
        "read_v2_files_sha256": dict(read_v2_files_sha256),
        "read_files_sha256": dict(read_v2_files_sha256),
        "session_challenge": session_challenge,
        "runner_binding_sha256": runner_binding_sha256,
    }


_PROJECT_UT_CANON_HELPERS_SRC = r'''import datetime
import functools
import hashlib
import inspect
import json
import os
import types
import unittest
from pathlib import Path

_UBBOT_STD_TC_ATTRS = frozenset(unittest.TestCase("runTest").__dict__.keys()) | {
    "_testMethodName",
    "_outcome",
    "_testMethodDoc",
    "_cleanups",
    "_subtest",
    "_type_equality_funcs",
    "_classSetupFailed",
    "_class_cleanups",
    "_asyncioRunner",
    "_asyncioTestLoop",
}


def _ubbot_rel_source_file(obj, cwd):
    try:
        sf = inspect.getsourcefile(obj)
    except Exception:
        sf = None
    if not sf:
        code = getattr(obj, "__code__", None)
        if code is not None:
            sf = getattr(code, "co_filename", None)
    if not sf:
        return ""
    try:
        rp = Path(str(sf)).resolve()
        try:
            return rp.relative_to(cwd).as_posix()
        except ValueError:
            return rp.as_posix()
    except Exception:
        return str(sf).replace("\\", "/")


def _ubbot_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _ubbot_type_key(cls, cwd):
    return [_ubbot_rel_source_file(cls, cwd) or cls.__module__, cls.__qualname__]


def _ubbot_attrs(obj, excluded=()):
    attrs = {key: value for key, value in getattr(obj, "__dict__", {}).items() if key not in excluded}
    for cls in type(obj).__mro__:
        for name, descriptor in vars(cls).items():
            if isinstance(descriptor, types.MemberDescriptorType) and name not in excluded:
                try:
                    attrs[name] = descriptor.__get__(obj)
                except AttributeError:
                    pass
    return attrs


def _ubbot_stable_val(val, cwd, depth=0):
    if depth > 10:
        # The identity is usable within this run only when the state is opaque.
        return ["opaque", os.getpid(), id(val)]
    if val is None or type(val) in (bool, int, str):
        return [type(val).__name__, val]
    if type(val) in (float, complex):
        return [type(val).__name__, repr(val)]
    if type(val) is bytes:
        return ["bytes", val.hex()]
    if type(val) is datetime.timedelta:
        return ["timedelta", val.days, val.seconds, val.microseconds]
    if isinstance(val, tuple) and type(val) is not tuple:
        # NamedTuple fields live in tuple storage, not __dict__ or slots.
        return ["tuple", _ubbot_type_key(type(val), cwd),
                list(getattr(type(val), "_fields", ())),
                [_ubbot_stable_val(item, cwd, depth + 1) for item in tuple.__iter__(val)],
                _ubbot_stable_val(_ubbot_attrs(val), cwd, depth + 1)]
    if isinstance(val, Path):
        return ["path", val.as_posix()]
    if isinstance(val, type):
        return ["type", _ubbot_type_key(val, cwd)]
    if isinstance(val, types.ModuleType):
        return ["module", _ubbot_rel_source_file(val, cwd) or val.__name__]
    if inspect.isroutine(val) or isinstance(val, functools.partial):
        return ["callable", _ubbot_callable_state(val, cwd, depth + 1)]
    if type(val) in (list, tuple, set, frozenset):
        items = [_ubbot_stable_val(item, cwd, depth + 1) for item in val]
        if type(val) in (set, frozenset):
            items.sort(key=_ubbot_digest)
        return [type(val).__name__, items]
    if type(val) is dict:
        pairs = [
            [_ubbot_stable_val(key, cwd, depth + 1), _ubbot_stable_val(value, cwd, depth + 1)]
            for key, value in val.items()
        ]
        pairs.sort(key=lambda pair: _ubbot_digest(pair[0]))
        return ["dict", pairs]
    cls = type(val)
    if _ubbot_rel_source_file(cls, cwd) and (hasattr(val, "__dict__") or hasattr(cls, "__slots__")):
        return ["object", _ubbot_type_key(cls, cwd), _ubbot_stable_val(_ubbot_attrs(val), cwd, depth + 1)]
    return ["opaque", os.getpid(), id(val)]


def _ubbot_leaf_id(leaf):
    try:
        return str(leaf.id())
    except Exception:
        return f"{type(leaf).__qualname__}.{getattr(leaf, '_testMethodName', '')}"


def _ubbot_display_id(leaf):
    return _ubbot_leaf_id(leaf).removeprefix(type(leaf).__module__ + ".")


def _ubbot_callable_state(fn, cwd, depth=0):
    if isinstance(fn, functools.partial):
        parts = [_ubbot_stable_val(value, cwd, depth + 1) for value in (fn.func, fn.args, fn.keywords)]
        return ["partial", parts]
    if not inspect.isroutine(fn):
        return _ubbot_stable_val(fn, cwd, depth + 1)
    code = getattr(fn, "__code__", None)
    closure = []
    for cell in getattr(fn, "__closure__", None) or ():
        try:
            closure.append(_ubbot_stable_val(cell.cell_contents, cwd, depth + 1))
        except ValueError:
            closure.append(["empty"])
    return [
        _ubbot_rel_source_file(fn, cwd) or getattr(fn, "__module__", ""),
        fn.__qualname__,
        getattr(code, "co_firstlineno", 0),
        _ubbot_stable_val(getattr(fn, "__self__", None), cwd, depth + 1),
        _ubbot_stable_val(getattr(fn, "__defaults__", None), cwd, depth + 1),
        _ubbot_stable_val(getattr(fn, "__kwdefaults__", None), cwd, depth + 1),
        closure,
    ]


def _ubbot_canonical_fn_identity(fn, cwd):
    return "fn:" + _ubbot_digest(_ubbot_callable_state(fn, cwd))


def _ubbot_canonical_tc_identity(leaf, cwd):
    cls = type(leaf)
    meth_name = getattr(leaf, "_testMethodName", "")
    def_rel, cls_name = _ubbot_type_key(cls, cwd)
    display = _ubbot_display_id(leaf)
    state = _ubbot_stable_val(_ubbot_attrs(leaf, _UBBOT_STD_TC_ATTRS), cwd)
    key = _ubbot_digest([def_rel, cls_name, meth_name, display, state])
    return "tc:" + key, def_rel, display


def _ubbot_canonical_leaf_identity(leaf, cwd):
    if isinstance(leaf, unittest.FunctionTestCase):
        fn = leaf._testFunc
        key = _ubbot_canonical_fn_identity(fn, cwd)
        attrs = _ubbot_attrs(leaf, _UBBOT_STD_TC_ATTRS | {"_testFunc"})
        display = _ubbot_display_id(leaf)
        if type(leaf) is not unittest.FunctionTestCase or any(value is not None for value in attrs.values()):
            state = _ubbot_stable_val(attrs, cwd)
            key = "ftc:" + _ubbot_digest([key, _ubbot_type_key(type(leaf), cwd), display, state])
        return key, _ubbot_rel_source_file(fn, cwd), display
    return _ubbot_canonical_tc_identity(leaf, cwd)


def _ubbot_suite_members(test, cwd, context=()):
    """Inspect leaves without discarding the suites that will run them."""
    if isinstance(test, unittest.BaseTestSuite):
        if type(test) is not unittest.TestSuite:
            state = _ubbot_attrs(test, {"_tests", "_removed_tests"})
            context += ((_ubbot_type_key(type(test), cwd), _ubbot_stable_val(state, cwd)),)
        for child in test:
            yield from _ubbot_suite_members(child, cwd, context)
    else:
        yield test, context


def _ubbot_member_identity(leaf, cwd, context):
    key, source, display = _ubbot_canonical_leaf_identity(leaf, cwd)
    if context:
        key = "suite:" + _ubbot_digest([context, key])
    return key, source, display
'''



_PROJECT_PYTEST_TRACKER_SRC = r'''from collections import Counter, deque

try:
    import pytest
except ImportError:
    pytest = None


def _ubbot_pytest_hook(**options):
    return pytest.hookimpl(**options) if pytest is not None else lambda method: method


def _ubbot_pytest_settings(config):
    from _pytest.config import get_config

    core = get_config()
    # Presentation and selection flags are irrelevant to instance identity. Retain
    # project/plugin options and INI values, including their defaults.
    core_options = vars(core.option).keys() | {"file_or_dir", "quiet"}
    core_ini = core._parser._inidict.keys() | {"addopts", "minversion", "pythonpath", "required_plugins"}
    options = {key: val for key, val in vars(config.option).items() if key not in core_options}
    ini = {key: config.getini(key) for key in config._parser._inidict.keys() - core_ini}
    return options, ini


def _ubbot_pytest_outcome(state):
    if state.get("setup_failed") or state.get("teardown_failed"):
        return "error"
    if state.get("call_failed"):
        return "failure"
    if state.get("wasxfail"):
        return "unexpected_success" if state.get("call_passed") else "xfail"
    if state.get("setup_skipped") or state.get("call_skipped"):
        return "skipped"
    return "passed" if state.get("call_passed") else "error"


class _UbbotPytestTracker:
    def __init__(self, cwd, expected_files=None, covered=None):
        self.cwd = cwd
        self.expected = set(expected_files) if expected_files is not None else None
        self.covered = Counter(covered or {})
        self.settings = None
        self.items = {}
        self.node_to_file = {}
        self.keys = {}
        self.states = {}
        self.calls = Counter()
        self.import_errors = {}
        self.deselected = 0
        self.already_covered = set()

    def _relpath(self, path):
        if path is not None:
            try:
                return Path(str(path)).resolve().relative_to(self.cwd).as_posix()
            except ValueError:
                pass
        return ""

    def _register(self, item):
        if id(item) in self.items:
            return self.items[id(item)][1]
        rel = self._relpath(item.path)
        _, separator, suffix = item.nodeid.partition("::")
        base = f"{rel}{separator}{suffix}" if rel else item.nodeid
        cid = base
        occurrence = 2
        while cid in self.node_to_file:
            cid = f"{base}#{occurrence}"
            occurrence += 1
        self.items[id(item)] = (item, cid)
        self.node_to_file[cid] = rel
        return cid

    def _key(self, item, cid):
        if self.settings is None:
            self.settings = _ubbot_pytest_settings(item.config)
        case = getattr(item, "instance", None)
        fn = getattr(item, "obj", None)
        if isinstance(case, unittest.TestCase):
            base, _, _ = _ubbot_canonical_leaf_identity(case, self.cwd)
        elif fn is not None:
            base = _ubbot_canonical_fn_identity(fn, self.cwd)
        else:
            base = "pytest-item:" + _ubbot_digest(
                [_ubbot_type_key(type(item), self.cwd), item.nodeid]
            )
        spec = getattr(item, "callspec", None)
        params = [spec.id, _ubbot_stable_val(spec.params, self.cwd)] if spec is not None else None
        fixtures = sorted(
            name for name in getattr(item, "fixturenames", ())
            if not (isinstance(case, unittest.TestCase)
                    and (name == "request" or name.startswith("_unittest_")))
        )
        if params is not None or fixtures or any(self.settings):
            settings = _ubbot_stable_val(self.settings, self.cwd)
            return "pytest:" + _ubbot_digest([base, params, fixtures, settings])
        return base

    @_ubbot_pytest_hook(tryfirst=True)
    def pytest_pycollect_makeitem(self, collector, name, obj):
        if self.expected is None or not isinstance(collector, pytest.Module):
            return None
        if not isinstance(obj, type) or not issubclass(obj, unittest.TestCase):
            return None
        # Let load_tests select imported adapters. Pytest's implicit runTest
        # would otherwise instantiate the class with "runTest" as its argument.
        if (
            obj.__module__ != collector.obj.__name__
            and not unittest.TestLoader().getTestCaseNames(obj)
            and callable(getattr(obj, "runTest", None))
            and (callable(getattr(collector.obj, "load_tests", None))
                 or getattr(obj, "runTest", None) is unittest.FunctionTestCase.runTest)
        ):
            return []
        return None

    def pytest_itemcollected(self, item):
        self._register(item)

    def pytest_collectreport(self, report):
        if report.failed:
            rel = self._relpath(getattr(report, "fspath", None))
            self.import_errors[rel or report.nodeid or "<collection>"] = str(report.longrepr)[:500]

    def pytest_deselected(self, items):
        self.deselected += len(items)

    @_ubbot_pytest_hook(wrapper=True, tryfirst=True)
    def pytest_collection_modifyitems(self, items):
        result = yield
        selected = []
        for item in items:
            cid = self._register(item)
            if self.expected is not None and self.node_to_file[cid] not in self.expected:
                self.import_errors[cid] = "pytest collected an item outside the discovered project test files"
                continue
            key = self.keys[cid] = self._key(item, cid)
            if self.covered[key]:
                self.covered[key] -= 1
                self.already_covered.add(cid)
            else:
                selected.append(item)
        items[:] = selected
        return result

    @_ubbot_pytest_hook(wrapper=True)
    def pytest_runtest_setup(self, item):
        result = yield
        if self.expected is not None:
            instance = getattr(item, "instance", None)
            if instance is not None and not isinstance(instance, unittest.TestCase):
                if callable(getattr(instance, "setUp", None)) and not callable(getattr(instance, "setup_method", None)):
                    instance.setUp()
        return result

    @_ubbot_pytest_hook(tryfirst=True)
    def pytest_runtest_teardown(self, item, nextitem):
        if self.expected is None:
            return
        instance = getattr(item, "instance", None)
        if instance is not None and not isinstance(instance, unittest.TestCase):
            if callable(getattr(instance, "tearDown", None)) and not callable(getattr(instance, "teardown_method", None)):
                instance.tearDown()

    @_ubbot_pytest_hook(wrapper=True, tryfirst=True)
    def pytest_runtest_makereport(self, item, call):
        report = yield
        cid = self._register(item)
        if cid not in self.keys:
            self.keys[cid] = self._key(item, cid)
        state = self.states.setdefault(cid, {})
        if hasattr(report, "wasxfail"):
            state["wasxfail"] = True
        state[f"{report.when}_{report.outcome}"] = True
        if report.when == "call":
            self.calls[cid] += 1
        return report

    def payload(self, rc):
        for cid, count in self.calls.items():
            if count > 1:
                self.import_errors[cid] = f"pytest reported {count} calls for the same collected item"
        return {
            "rc": rc,
            "node_to_file": {
                cid: rel for cid, rel in self.node_to_file.items() if cid not in self.already_covered
            },
            "keys": self.keys,
            "outcomes": {cid: _ubbot_pytest_outcome(state) for cid, state in self.states.items()},
            "deselected": self.deselected,
            "import_errors": self.import_errors,
        }
'''


_PROJECT_UT_HARNESS_SRC = r'''import ast
import fnmatch
import importlib.util
import inspect
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
''' + _PROJECT_UT_CANON_HELPERS_SRC + _PROJECT_PYTEST_TRACKER_SRC + r'''


def _ubbot_execution_units(test):
    # Only a standard container can be split for per-case deduplication.
    if type(test) is unittest.TestSuite:
        for child in test:
            yield from _ubbot_execution_units(child)
    else:
        yield test


def _ubbot_file_has_load_tests_ast(fpath):
    try:
        tree = ast.parse(fpath.read_text(encoding="utf-8", errors="replace"), filename=str(fpath))
    except Exception:
        return False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "load_tests":
            return True
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "load_tests":
                    return True
        if isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "load_tests":
                return True
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*" or (alias.asname or alias.name) == "load_tests":
                    return True
    return False


def _ubbot_matches_any_glob(name, patterns):
    return any(fnmatch.fnmatchcase(name, pat) for pat in patterns)


def _ubbot_import_test_module(cwd, fpath, fallback_name):
    rel = fpath.relative_to(cwd)
    packages = rel.parts[:-1]
    names = packages if rel.name == "__init__.py" else (*packages, rel.stem)
    if packages and all(name.isidentifier() for name in names) and all(
        cwd.joinpath(*packages[:depth], "__init__.py").is_file()
        for depth in range(1, len(packages) + 1)
    ):
        mod = importlib.import_module(".".join(names))
        if Path(mod.__file__).resolve() != fpath:
            raise ImportError(f"project module path mismatch for {rel}")
        return mod
    spec = importlib.util.spec_from_file_location(fallback_name, str(fpath))
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot create module spec for {rel}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[fallback_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _ubbot_run_with_pytest(cwd, expected_files, ut_cfg):
    expected_set = set(expected_files)
    path_to_rel = {(cwd / rel).resolve(): rel for rel in expected_files}
    union_files = ut_cfg.get("union_python_files") or ["test*.py", "*_test.py"]
    union_classes = ut_cfg.get("union_python_classes") or ["Test*"]
    union_functions = ut_cfg.get("union_python_functions") or ["test*"]
    filtered_addopts = list(ut_cfg.get("filtered_addopts") or [])
    project_paths = set(ut_cfg.get("project_testpaths") or [])

    common_args = ["-q", "--tb=short", "-p", "no:cacheprovider", f"--rootdir={cwd}", "-o", "addopts="]
    pytest_targets = [rel for rel in expected_files if Path(rel).name != "__init__.py" or rel in project_paths]
    pytest_runs = []
    covered = Counter()
    declared_discovery = any(ut_cfg.get(key) for key in (
        "project_python_files", "project_python_classes", "project_python_functions",
    ))
    # An explicit target is a request to collect, even when its path is
    # missing and there are no default files to run as a second pass.
    if ut_cfg.get("declared_targets") or (pytest_targets and (
            filtered_addopts or project_paths or declared_discovery or ut_cfg.get("has_custom_collect_file"))):
        import tempfile

        # Let pytest resolve the project's initial targets and generate its own
        # parametrizations. Collect the required defaults in a separate process
        # context so module imports and fixtures belong to the correct options.
        with tempfile.TemporaryDirectory(prefix="ubbot-ut-project-") as tmp:
            output = Path(tmp) / "project.json"
            project_env = dict(os.environ)
            project_env["_UBBOT_UT_PROJECT_OUT"] = str(output)
            project_env["_UBBOT_UT_PROJECT_ARGS"] = json.dumps(common_args + filtered_addopts)
            project_proc = subprocess.run(
                [sys.executable, "-B", __file__, *expected_files],
                cwd=cwd, env=project_env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            if output.is_file():
                project = json.loads(output.read_text(encoding="utf-8"))
            else:
                project = {
                    "rc": project_proc.returncode or 1,
                    "node_to_file": {},
                    "keys": {},
                    "outcomes": {},
                    "import_errors": {"<project>": (project_proc.stderr or project_proc.stdout)[-500:]},
                    "deselected": 0,
                }
            if project["rc"] not in (0, 1, 5) and not project["import_errors"]:
                detail = (project_proc.stderr or project_proc.stdout)[-500:]
                project["import_errors"]["<project>"] = detail or f"pytest exited {project['rc']}"
            pytest_runs.append(("project_pytest", project))
            covered.update(project["keys"][cid] for cid in project["outcomes"] if cid in project["keys"])

    if pytest_targets:
        mandatory_args = [
            *common_args, "--import-mode=importlib",
            "-o", "python_files=" + " ".join(union_files),
            "-o", "python_classes=" + " ".join(union_classes),
            "-o", "python_functions=" + " ".join(union_functions),
            *pytest_targets,
        ]
        tracker = _UbbotPytestTracker(cwd, expected_files, covered)
        rc = int(pytest.main(mandatory_args, plugins=[tracker]))
        pytest_runs.append(("default_pytest", tracker.payload(rc)))

    planned_test_ids = []
    planned_id_set = set()
    planned_canon_by_cid = {}
    node_to_file = {}
    test_sources = {}
    test_outcomes = {}
    import_errors = {}
    deselected = 0
    pytest_raw_exit_code = 5

    def _plan(base_cid, rel, key, source):
        cid = base_cid
        suffix = 2
        while cid in planned_id_set:
            cid = f"{base_cid}#{suffix}"
            suffix += 1
        planned_id_set.add(cid)
        planned_test_ids.append(cid)
        node_to_file[cid] = rel
        test_sources[cid] = source
        if key is not None:
            planned_canon_by_cid[cid] = key
        return cid

    for source, run in pytest_runs:
        # Collection order may differ from execution order after project hooks.
        run_ids = {
            base_cid: _plan(base_cid, rel, run["keys"].get(base_cid), source)
            for base_cid, rel in run["node_to_file"].items()
        }
        for base_cid, outcome in run["outcomes"].items():
            test_outcomes[run_ids[base_cid]] = outcome
        for key, error in run["import_errors"].items():
            import_errors.setdefault(key, error)
        deselected += run["deselected"]
        if pytest_raw_exit_code in (0, 5) and run["rc"] != 5:
            pytest_raw_exit_code = run["rc"]
    pytest_collected_total = len(planned_test_ids)
    pytest_covered_instances = Counter(
        planned_canon_by_cid[cid] for cid in test_outcomes if cid in planned_canon_by_cid
    )

    # Independent unittest `load_tests` collection & execution for hooks pytest does not invoke
    loaded_by_path = {}
    for _mod in list(sys.modules.values()):
        _mf = getattr(_mod, "__file__", None)
        if not _mf:
            continue
        try:
            _rp = Path(str(_mf)).resolve()
        except Exception:
            continue
        if _rp in path_to_rel and _rp not in loaded_by_path:
            loaded_by_path[_rp] = _mod

    extra_unittest_items = []
    extra_suite = unittest.TestSuite()
    available_pytest_instances = pytest_covered_instances.copy()
    suite_instances = {}
    ut_loader = unittest.TestLoader()
    failed_test_cls = getattr(unittest.loader, "_FailedTest", None)

    def _collect_extra_from_suite(suite, source_rel, forwarding=False):
        occurrences = Counter()
        forwarded = Counter()
        if forwarding:
            package = Path(source_rel).parent
            for rel, instances in suite_instances.items():
                if Path(rel).is_relative_to(package):
                    forwarded.update(instances)
        covered = available_pytest_instances + forwarded
        for unit in _ubbot_execution_units(suite):
            members = []
            for leaf, context in _ubbot_suite_members(unit, cwd):
                if failed_test_cls is not None and isinstance(leaf, failed_test_cls):
                    exc = getattr(leaf, "_exception", None)
                    import_errors[source_rel] = f"unittest load_tests error: {exc or leaf}"[:500]
                    continue
                ck, def_rel, display_name = _ubbot_member_identity(leaf, cwd, context)
                members.append((leaf, ck, def_rel, display_name))
                occurrences[ck] += 1
            if not members:
                if isinstance(unit, unittest.BaseTestSuite):
                    import_errors[source_rel] = "custom unittest suite has no observable members"
                continue
            if all(occurrences[ck] <= covered[ck] for _, ck, _, _ in members):
                continue
            extra_suite.addTest(unit)
            for leaf, ck, def_rel, display_name in members:
                owner_rel = def_rel if def_rel in expected_set else source_rel
                if owner_rel not in expected_set and expected_files:
                    owner_rel = expected_files[0]
                if def_rel and def_rel != owner_rel:
                    base_cid = f"{owner_rel}::unittest_load_tests::{def_rel}::{display_name}"
                else:
                    base_cid = f"{owner_rel}::unittest_load_tests::{display_name}"
                cid = _plan(base_cid, owner_rel, ck, "unittest_load_tests")
                extra_unittest_items.append((cid, owner_rel, leaf))
        # Only a package hook can forward the already loaded descendants.
        # Keep each module's independently declared occurrences in the plan.
        own = occurrences - forwarded
        available_pytest_instances.subtract(own & available_pytest_instances)
        suite_instances[source_rel] = own

    # 1) Module-level load_tests hooks across expected_files
    handled_init_rels = set()
    regular_files = [rel for rel in expected_files if Path(rel).name != "__init__.py"]
    init_files = sorted(
        (rel for rel in expected_files if Path(rel).name == "__init__.py"),
        key=lambda rel: -len(Path(rel).parts),
    )
    for idx, rel in enumerate(regular_files + init_files):
        fpath = (cwd / rel).resolve()
        mod = loaded_by_path.get(fpath)
        has_hook = (mod is not None and callable(getattr(mod, "load_tests", None))) or _ubbot_file_has_load_tests_ast(fpath)
        if not has_hook:
            continue
        if Path(rel).name == "__init__.py":
            handled_init_rels.add(rel)
        if mod is None:
            safe_mod = Path(rel).stem if len(Path(rel).parts) == 1 else f"_ubbot_lt_{idx}_{re.sub(r'[^0-9A-Za-z_]', '_', rel)}"
            try:
                mod = _ubbot_import_test_module(cwd, fpath, safe_mod)
            except Exception as exc:
                import_errors[rel] = f"{type(exc).__name__}: {exc}"[:500]
                continue
        if not callable(getattr(mod, "load_tests", None)):
            continue
        try:
            ut_suite = ut_loader.loadTestsFromModule(mod, pattern="test*.py")
        except Exception as exc:
            import_errors[rel] = f"{type(exc).__name__}: {exc}"[:500]
            continue
        _collect_extra_from_suite(ut_suite, rel, forwarding=rel in handled_init_rels)

    # 2) Package-level __init__.py load_tests hooks via unittest.TestLoader().discover
    init_load_tests_dirs = []
    for init_p in sorted(cwd.rglob("__init__.py")):
        try:
            init_rel = init_p.resolve().relative_to(cwd).as_posix()
        except Exception:
            continue
        if any(part in (".git", "__pycache__") for part in Path(init_rel).parts):
            continue
        if init_rel in handled_init_rels:
            continue
        if _ubbot_file_has_load_tests_ast(init_p):
            init_load_tests_dirs.append((init_rel, init_p.parent))
    for init_rel, pkg_dir in sorted(init_load_tests_dirs, key=lambda entry: -len(Path(entry[0]).parts)):
        try:
            disc_suite = ut_loader.discover(start_dir=str(pkg_dir), top_level_dir=str(cwd))
        except Exception as exc:
            import_errors[init_rel] = f"{type(exc).__name__}: {exc}"[:500]
            continue
        _collect_extra_from_suite(disc_suite, init_rel, forwarding=True)

    extra_rc = 0
    if extra_unittest_items:
        leaf_plans = {}
        for cid, _, leaf in extra_unittest_items:
            leaf_plans.setdefault(id(leaf), deque()).append(cid)
        active_leaves = {}

        class _ExtraUnittestResult(unittest.TextTestResult):
            def startTest(self, test):
                super().startTest(test)
                plans = leaf_plans.get(id(test))
                if plans:
                    cid = active_leaves[id(test)] = plans.popleft()
                    test_outcomes[cid] = "incomplete"
                else:
                    active_leaves.pop(id(test), None)
                    import_errors[_ubbot_leaf_id(test)] = "unplanned unittest execution"

            def addSuccess(self, test):
                super().addSuccess(test)
                self._mark(test, "passed")

            def _mark(self, test, outcome):
                cid = active_leaves.get(id(test))
                if cid is not None and test_outcomes[cid] != "error":
                    test_outcomes[cid] = outcome

            def addFailure(self, test, err):
                super().addFailure(test, err)
                self._mark(test, "failure")

            def addError(self, test, err):
                super().addError(test, err)
                self._mark(test, "error")

            def addUnexpectedSuccess(self, test):
                super().addUnexpectedSuccess(test)
                self._mark(test, "unexpected_success")

            def addSkip(self, test, reason):
                super().addSkip(test, reason)
                self._mark(test, "skipped")

            def addExpectedFailure(self, test, err):
                super().addExpectedFailure(test, err)
                self._mark(test, "xfail")

            def addSubTest(self, test, subtest, err):
                super().addSubTest(test, subtest, err)
                if err is not None:
                    self._mark(test, "failure")

        extra_runner = unittest.TextTestRunner(
            stream=sys.stderr,
            verbosity=2,
            resultclass=_ExtraUnittestResult,
        )
        extra_result = extra_runner.run(extra_suite)
        extra_rc = 0 if extra_result.wasSuccessful() else 1

    # A broad project glob can select helper modules alongside the actual
    # tests. Exclude only successfully imported helpers with no collected
    # cases, after both pytest passes and unittest hooks have run. An
    # explicitly selected or conventionally named file is always mandatory.
    planned_files = set(node_to_file.values())
    helpers = sorted(rel for rel in ut_cfg.get("broad_candidates", ())
                     if rel not in planned_files and rel not in import_errors
                     and (cwd / rel).resolve() in loaded_by_path)
    if helpers:
        expected_files[:] = [rel for rel in expected_files if rel not in helpers]
    collected_counts_by_file = {rel: 0 for rel in expected_files}
    executed_counts_by_file = {rel: 0 for rel in expected_files}
    skipped_counts_by_file = {rel: 0 for rel in expected_files}
    expected_failure_counts_by_file = {rel: 0 for rel in expected_files}
    failure_or_error_counts_by_file = {rel: 0 for rel in expected_files}
    effective_passed_counts_by_file = {rel: 0 for rel in expected_files}
    for rel in node_to_file.values():
        collected_counts_by_file[rel] = collected_counts_by_file.get(rel, 0) + 1

    outcome_counts = Counter(test_outcomes.values())
    failed_test_ids = []
    for cid, outcome in test_outcomes.items():
        rel = node_to_file[cid]
        executed_counts_by_file[rel] = executed_counts_by_file.get(rel, 0) + 1
        if outcome == "passed":
            counts = effective_passed_counts_by_file
        elif outcome == "skipped":
            counts = skipped_counts_by_file
        elif outcome == "xfail":
            counts = expected_failure_counts_by_file
        else:
            counts = failure_or_error_counts_by_file
            failed_test_ids.append(cid)
        counts[rel] = counts.get(rel, 0) + 1

    executed_test_ids = list(test_outcomes)
    total_tests_run = len(executed_test_ids)
    skipped = outcome_counts["skipped"]
    expected_failures = outcome_counts["xfail"]
    failures = outcome_counts["failure"]
    errors = outcome_counts["error"]
    unexpected_successes = outcome_counts["unexpected_success"]
    effective_passed_tests_run = outcome_counts["passed"]

    effective_pytest_exit = (
        0
        if (pytest_raw_exit_code == 5 and pytest_collected_total == 0 and len(extra_unittest_items) > 0)
        else pytest_raw_exit_code
    )
    combined_exit_code = (
        0
        if (effective_pytest_exit == 0 and extra_rc == 0)
        else (effective_pytest_exit if effective_pytest_exit != 0 else extra_rc)
    )

    executed_files = sorted(f for f, cnt in executed_counts_by_file.items() if cnt > 0 and f in expected_set)
    unexecuted_files = sorted(rel for rel in expected_files if rel not in executed_files)
    uncollected_files = sorted(
        set(
            rel
            for rel in expected_files
            if collected_counts_by_file.get(rel, 0) == 0 or rel in import_errors or rel not in executed_files
        )
    )
    unexecuted_test_ids = sorted(set(planned_test_ids) - set(executed_test_ids))
    non_skipped_counts_by_file = {
        rel: max(0, executed_counts_by_file.get(rel, 0) - skipped_counts_by_file.get(rel, 0))
        for rel in expected_files
    }
    all_skipped_files = sorted(
        rel
        for rel in expected_files
        if skipped_counts_by_file.get(rel, 0) > 0 and non_skipped_counts_by_file.get(rel, 0) == 0
    )
    all_expected_failure_files = sorted(
        rel
        for rel in expected_files
        if expected_failure_counts_by_file.get(rel, 0) > 0 and effective_passed_counts_by_file.get(rel, 0) == 0
    )
    non_skipped_tests_run = max(0, total_tests_run - skipped)
    summary = {
        "runner_backend": "pytest",
        "pytest_exit_code": effective_pytest_exit,
        "pytest_raw_exit_code": pytest_raw_exit_code,
        "helper_modules": helpers,
        "unittest_load_tests_count": len(extra_unittest_items),
        "expected_files": expected_files,
        "executed_files": executed_files,
        "unexecuted_files": unexecuted_files,
        "planned_test_ids": sorted(planned_test_ids),
        "planned_canon_by_cid": planned_canon_by_cid,
        "test_sources_by_id": test_sources,
        "test_outcomes_by_id": test_outcomes,
        "executed_test_ids": executed_test_ids,
        "unexecuted_test_ids": unexecuted_test_ids,
        "failed_test_ids": sorted(failed_test_ids),
        "collected_counts_by_file": collected_counts_by_file,
        "executed_counts_by_file": executed_counts_by_file,
        "skipped_counts_by_file": skipped_counts_by_file,
        "non_skipped_counts_by_file": non_skipped_counts_by_file,
        "expected_failure_counts_by_file": expected_failure_counts_by_file,
        "failure_or_error_counts_by_file": failure_or_error_counts_by_file,
        "effective_passed_counts_by_file": effective_passed_counts_by_file,
        "all_skipped_files": all_skipped_files,
        "all_expected_failure_files": all_expected_failure_files,
        "uncollected_files": uncollected_files,
        "import_errors": import_errors,
        "total_tests_run": total_tests_run,
        "non_skipped_tests_run": non_skipped_tests_run,
        "effective_passed_tests_run": effective_passed_tests_run,
        "expected_failures": expected_failures,
        "failures": failures,
        "errors": errors,
        "unexpected_successes": unexpected_successes,
        "skipped": skipped,
        "deselected_tests": deselected,
    }
    return summary, combined_exit_code


def _ubbot_run_with_unittest_fallback(cwd, expected_files, ut_cfg):
    union_classes = list(ut_cfg.get("union_python_classes") or ["Test*"])
    union_functions = list(ut_cfg.get("union_python_functions") or ["test*"])

    collected_counts_by_file = {}
    executed_counts_by_file = {}
    skipped_counts_by_file = {}
    expected_failure_counts_by_file = {}
    failure_or_error_counts_by_file = {}
    failed_or_error_test_ids = set()
    planned_test_ids = []
    executed_test_ids = []
    failed_test_ids = []
    failed_cid_set = set()
    uncollected_files = []
    import_errors = {}
    test_plans = {}
    active_tests = {}
    test_outcomes = {}
    master_suite = unittest.TestSuite()
    loader = unittest.TestLoader()
    failed_test_cls = getattr(unittest.loader, "_FailedTest", None)

    def _invoke_lifecycle_hook(hook, arg_obj):
        try:
            sig = inspect.signature(hook)
        except (TypeError, ValueError):
            hook()
            return
        accepts_pos = any(
            p.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.VAR_POSITIONAL,
            )
            for p in sig.parameters.values()
        )
        if accepts_pos:
            hook(arg_obj)
        else:
            hook()

    def _make_func_runner(mod, fn):
        def _run():
            setup_m = getattr(mod, "setup_module", None)
            teardown_m = getattr(mod, "teardown_module", None)
            setup_f = getattr(mod, "setup_function", None)
            teardown_f = getattr(mod, "teardown_function", None)
            if callable(setup_m):
                _invoke_lifecycle_hook(setup_m, mod)
            try:
                if callable(setup_f):
                    _invoke_lifecycle_hook(setup_f, fn)
                try:
                    fn()
                finally:
                    if callable(teardown_f):
                        _invoke_lifecycle_hook(teardown_f, fn)
            finally:
                if callable(teardown_m):
                    _invoke_lifecycle_hook(teardown_m, mod)

        _run.__name__ = fn.__name__
        return _run

    def _make_method_runner(mod, cls, method_name):
        def _run():
            if getattr(cls, "__unittest_skip__", False):
                raise unittest.SkipTest(getattr(cls, "__unittest_skip_why__", ""))
            setup_m = getattr(mod, "setup_module", None)
            teardown_m = getattr(mod, "teardown_module", None)
            if callable(setup_m):
                _invoke_lifecycle_hook(setup_m, mod)
            try:
                inst = cls()
                test_fn = getattr(inst, method_name)
                hook_fn = getattr(cls, method_name, test_fn)
                setup = getattr(inst, "setup_method", None)
                if not callable(setup):
                    setup = getattr(inst, "setUp", None)
                teardown = getattr(inst, "teardown_method", None)
                if not callable(teardown):
                    teardown = getattr(inst, "tearDown", None)
                if callable(setup):
                    _invoke_lifecycle_hook(setup, hook_fn)
                try:
                    test_fn()
                finally:
                    if callable(teardown):
                        _invoke_lifecycle_hook(teardown, hook_fn)
            finally:
                if callable(teardown_m):
                    _invoke_lifecycle_hook(teardown_m, mod)

        _run.__name__ = f"{cls.__name__}.{method_name}"
        return _run

    planned_seen = set()
    planned_canon_by_cid = {}
    for idx, rel in enumerate(expected_files):
        fpath = (cwd / rel).resolve()
        parent_str = str(fpath.parent)
        if parent_str not in sys.path:
            sys.path.append(parent_str)
        safe_mod = f"_ubbot_ut_{idx}_{re.sub(r'[^0-9A-Za-z_]', '_', rel)}"
        try:
            mod = _ubbot_import_test_module(cwd, fpath, safe_mod)
        except Exception as exc:
            import_errors[rel] = f"{type(exc).__name__}: {exc}"
            collected_counts_by_file[rel] = 0
            uncollected_files.append(rel)
            continue

        file_suite = unittest.TestSuite()
        try:
            tc_suite = loader.loadTestsFromModule(mod, pattern="test*.py")
            file_suite.addTest(tc_suite)
        except Exception as exc:
            import_errors[rel] = f"{type(exc).__name__}: {exc}"
            collected_counts_by_file[rel] = 0
            uncollected_files.append(rel)
            continue

        existing_funcs = set()
        leaves = list(_ubbot_suite_members(tc_suite, cwd))
        for leaf, _ in leaves:
            if isinstance(leaf, unittest.FunctionTestCase):
                fn = getattr(leaf, "_testFunc", None)
                if fn is not None:
                    existing_funcs.add(fn)

        additional = unittest.TestSuite()
        for name, obj in list(vars(mod).items()):
            if (
                inspect.isfunction(obj)
                and _ubbot_matches_any_glob(name, union_functions)
                and getattr(obj, "__module__", None) == mod.__name__
                and obj not in existing_funcs
            ):
                additional.addTest(
                    unittest.FunctionTestCase(
                        _make_func_runner(mod, obj),
                        description=f"{rel}::{name}",
                    )
                )
            elif (
                inspect.isclass(obj)
                and _ubbot_matches_any_glob(name, union_classes)
                and not issubclass(obj, unittest.TestCase)
                and getattr(obj, "__module__", None) == mod.__name__
            ):
                for mname, mobj in inspect.getmembers(obj):
                    if _ubbot_matches_any_glob(mname, union_functions) and (
                        inspect.isfunction(mobj) or inspect.ismethod(mobj) or isinstance(mobj, (staticmethod, classmethod))
                    ):
                        additional.addTest(
                            unittest.FunctionTestCase(
                                _make_method_runner(mod, obj, mname),
                                description=f"{rel}::{name}.{mname}",
                            )
                        )

        file_suite.addTest(additional)
        leaves.extend(_ubbot_suite_members(additional, cwd))
        valid_leaves = []
        for leaf, context in leaves:
            if failed_test_cls is not None and isinstance(leaf, failed_test_cls):
                import_errors[rel] = str(getattr(leaf, "_exception", leaf))[:500]
                continue
            valid_leaves.append((leaf, context))
        collected_counts_by_file[rel] = len(valid_leaves)
        if not valid_leaves:
            uncollected_files.append(rel)
            continue
        for leaf, context in valid_leaves:
            ck, _def_rel, _disp = _ubbot_member_identity(leaf, cwd, context)
            base_cid = f"{rel}::{_ubbot_leaf_id(leaf)}"
            cid = base_cid
            n = 2
            while cid in planned_seen:
                cid = f"{base_cid}#{n}"
                n += 1
            planned_seen.add(cid)
            planned_test_ids.append(cid)
            planned_canon_by_cid[cid] = ck
            test_plans.setdefault(id(leaf), deque()).append((cid, rel))
        master_suite.addTest(file_suite)

    class _TrackingResult(unittest.TextTestResult):
        def startTest(self, test):
            super().startTest(test)
            plans = test_plans.get(id(test))
            if plans:
                cid, src = active_tests[id(test)] = plans.popleft()
                executed_test_ids.append(cid)
                test_outcomes[cid] = "incomplete"
                executed_counts_by_file[src] = executed_counts_by_file.get(src, 0) + 1
            else:
                active_tests.pop(id(test), None)
                import_errors[_ubbot_leaf_id(test)] = "unplanned unittest execution"

        def addSuccess(self, test):
            super().addSuccess(test)
            active = active_tests.get(id(test))
            if active is not None:
                test_outcomes[active[0]] = "passed"

        def addSkip(self, test, reason):
            super().addSkip(test, reason)
            active = active_tests.get(id(test))
            if active is not None:
                cid, src = active
                test_outcomes[cid] = "skipped"
                skipped_counts_by_file[src] = skipped_counts_by_file.get(src, 0) + 1

        def addExpectedFailure(self, test, err):
            super().addExpectedFailure(test, err)
            active = active_tests.get(id(test))
            if active is not None:
                cid, src = active
                test_outcomes[cid] = "xfail"
                expected_failure_counts_by_file[src] = expected_failure_counts_by_file.get(src, 0) + 1

        def _record_failure_or_error(self, test, outcome):
            cid, src = active_tests.get(id(test), (_ubbot_leaf_id(test), None))
            if cid not in failed_cid_set:
                failed_cid_set.add(cid)
                failed_test_ids.append(cid)
            if src is not None and test_outcomes[cid] != "error":
                test_outcomes[cid] = outcome
            if src is not None and cid not in failed_or_error_test_ids:
                failed_or_error_test_ids.add(cid)
                failure_or_error_counts_by_file[src] = failure_or_error_counts_by_file.get(src, 0) + 1

        def addFailure(self, test, err):
            super().addFailure(test, err)
            self._record_failure_or_error(test, "failure")

        def addError(self, test, err):
            super().addError(test, err)
            self._record_failure_or_error(test, "error")

        def addUnexpectedSuccess(self, test):
            super().addUnexpectedSuccess(test)
            self._record_failure_or_error(test, "unexpected_success")

        def addSubTest(self, test, subtest, err):
            super().addSubTest(test, subtest, err)
            if err is not None:
                self._record_failure_or_error(test, "failure")

    runner = unittest.TextTestRunner(
        stream=sys.stderr,
        verbosity=2,
        resultclass=_TrackingResult,
    )
    result = runner.run(master_suite)
    for cid, outcome in test_outcomes.items():
        if outcome == "incomplete":
            import_errors[cid] = "unittest execution ended without an outcome"
    executed_files = sorted(f for f, cnt in executed_counts_by_file.items() if cnt > 0)
    unexecuted_files = sorted(rel for rel in expected_files if rel not in executed_files)
    for rel in expected_files:
        if rel not in executed_files and rel not in uncollected_files:
            uncollected_files.append(rel)
    uncollected_files = sorted(set(uncollected_files))
    unexecuted_test_ids = sorted(set(planned_test_ids) - set(executed_test_ids))
    non_skipped_counts_by_file = {
        rel: max(0, executed_counts_by_file.get(rel, 0) - skipped_counts_by_file.get(rel, 0))
        for rel in expected_files
    }
    effective_passed_counts_by_file = {
        rel: max(
            0,
            executed_counts_by_file.get(rel, 0)
            - skipped_counts_by_file.get(rel, 0)
            - expected_failure_counts_by_file.get(rel, 0)
            - failure_or_error_counts_by_file.get(rel, 0),
        )
        for rel in expected_files
    }
    all_skipped_files = sorted(
        rel
        for rel in expected_files
        if skipped_counts_by_file.get(rel, 0) > 0 and non_skipped_counts_by_file.get(rel, 0) == 0
    )
    all_expected_failure_files = sorted(
        rel
        for rel in expected_files
        if expected_failure_counts_by_file.get(rel, 0) > 0 and effective_passed_counts_by_file.get(rel, 0) == 0
    )
    non_skipped_tests_run = max(0, result.testsRun - len(result.skipped))
    expected_failures = len(getattr(result, "expectedFailures", ()))
    unexpected_successes = len(getattr(result, "unexpectedSuccesses", ()))
    effective_passed_tests_run = max(
        0,
        result.testsRun
        - len(result.skipped)
        - expected_failures
        - len(result.failures)
        - len(result.errors)
        - unexpected_successes,
    )
    summary = {
        "runner_backend": "unittest_fallback",
        "pytest_exit_code": None,
        "unittest_load_tests_count": 0,
        "expected_files": expected_files,
        "executed_files": executed_files,
        "unexecuted_files": unexecuted_files,
        "planned_test_ids": sorted(planned_test_ids),
        "planned_canon_by_cid": planned_canon_by_cid,
        "test_sources_by_id": dict.fromkeys(planned_test_ids, "unittest_fallback"),
        "test_outcomes_by_id": test_outcomes,
        "executed_test_ids": executed_test_ids,
        "unexecuted_test_ids": unexecuted_test_ids,
        "failed_test_ids": sorted(failed_test_ids),
        "collected_counts_by_file": collected_counts_by_file,
        "executed_counts_by_file": executed_counts_by_file,
        "skipped_counts_by_file": skipped_counts_by_file,
        "non_skipped_counts_by_file": non_skipped_counts_by_file,
        "expected_failure_counts_by_file": expected_failure_counts_by_file,
        "failure_or_error_counts_by_file": failure_or_error_counts_by_file,
        "effective_passed_counts_by_file": effective_passed_counts_by_file,
        "all_skipped_files": all_skipped_files,
        "all_expected_failure_files": all_expected_failure_files,
        "uncollected_files": uncollected_files,
        "import_errors": import_errors,
        "total_tests_run": result.testsRun,
        "non_skipped_tests_run": non_skipped_tests_run,
        "effective_passed_tests_run": effective_passed_tests_run,
        "expected_failures": expected_failures,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "unexpected_successes": unexpected_successes,
        "skipped": len(result.skipped),
        "deselected_tests": 0,
    }
    return summary, (0 if result.wasSuccessful() else 1)


def _ubbot_run_project_ut(report_path, report_nonce, config_json):
    _open = open
    _json_dumps = json.dumps

    project_out = os.environ.pop("_UBBOT_UT_PROJECT_OUT", "")
    project_args = os.environ.pop("_UBBOT_UT_PROJECT_ARGS", "")

    try:
        ut_cfg = json.loads(config_json) if config_json else {}
        if not isinstance(ut_cfg, dict):
            ut_cfg = {}
    except Exception:
        ut_cfg = {}

    cwd = Path.cwd().resolve()
    os.chdir(cwd)
    if str(cwd) not in sys.path:
        sys.path.insert(0, str(cwd))

    expected_files = [Path(p).as_posix() for p in sys.argv[1:]]
    for rel in expected_files:
        pdir = str((cwd / rel).resolve().parent)
        if pdir not in sys.path:
            sys.path.append(pdir)

    if project_out:
        tracker = _UbbotPytestTracker(cwd, expected_files)
        rc = int(pytest.main(json.loads(project_args), plugins=[tracker]))
        with _open(project_out, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(_json_dumps(tracker.payload(rc)))
        return rc

    if pytest is not None:
        summary, backend_rc = _ubbot_run_with_pytest(cwd, expected_files, ut_cfg)
    else:
        summary, backend_rc = _ubbot_run_with_unittest_fallback(cwd, expected_files, ut_cfg)

    if report_path:
        report_payload = dict(summary)
        report_payload["nonce"] = report_nonce
        with _open(report_path, "w", encoding="utf-8", newline="\n") as _rf:
            _rf.write(_json_dumps(report_payload, sort_keys=True))

    sys.stdout.write(
        f"\nUBBOT_UT_SUMMARY_NONAUTH backend={summary['runner_backend']} "
        f"tests_run={summary['total_tests_run']} "
        f"non_skipped={summary['non_skipped_tests_run']} "
        f"effective_passed={summary['effective_passed_tests_run']} "
        f"skipped={summary['skipped']} expected_failures={summary['expected_failures']} "
        f"failures={summary['failures']} errors={summary['errors']}\n"
    )
    sys.stdout.flush()
    ok = (
        backend_rc == 0
        and not summary["import_errors"]
        and not summary["uncollected_files"]
        and not summary["unexecuted_files"]
        and not summary["unexecuted_test_ids"]
        and not summary["failed_test_ids"]
        and not summary["all_skipped_files"]
        and not summary["all_expected_failure_files"]
        and set(summary["executed_files"]) == set(expected_files)
        and set(summary["planned_test_ids"]) == set(summary["executed_test_ids"])
        and all(summary["non_skipped_counts_by_file"].get(rel, 0) >= 1 for rel in expected_files)
        and all(summary["effective_passed_counts_by_file"].get(rel, 0) >= 1 for rel in expected_files)
        and summary["total_tests_run"] > 0
        and summary["total_tests_run"] >= len(expected_files)
        and summary["non_skipped_tests_run"] > 0
        and summary["non_skipped_tests_run"] >= len(expected_files)
        and summary["effective_passed_tests_run"] > 0
        and summary["effective_passed_tests_run"] >= len(expected_files)
        and summary["failures"] == 0
        and summary["errors"] == 0
        and summary["unexpected_successes"] == 0
        and summary["deselected_tests"] == 0
        and summary["total_tests_run"] == sum(summary["collected_counts_by_file"].values())
        and len(summary["planned_test_ids"]) == summary["total_tests_run"]
        and all(
            summary["collected_counts_by_file"].get(rel, 0) >= 1
            and summary["executed_counts_by_file"].get(rel) == summary["collected_counts_by_file"].get(rel)
            for rel in expected_files
        )
    )
    return 0 if ok else 1


raise SystemExit(
    _ubbot_run_project_ut(
        os.environ.pop("_UBBOT_UT_REPORT_PATH", ""),
        os.environ.pop("_UBBOT_UT_REPORT_NONCE", ""),
        os.environ.pop("_UBBOT_UT_CONFIG_JSON", ""),
    )
)
'''


_EXPLICIT_PYTEST_SIDEBAND_SRC = _PROJECT_UT_CANON_HELPERS_SRC + _PROJECT_PYTEST_TRACKER_SRC + r'''

_REPORT_PATH = os.environ.pop("_UBBOT_EXPLICIT_REPORT_PATH", "")
_REPORT_NONCE = os.environ.pop("_UBBOT_EXPLICIT_REPORT_NONCE", "")
_OPEN = open
_JSON_DUMPS = json.dumps
_TRACKER = _UbbotPytestTracker(Path.cwd().resolve())


def pytest_configure(config):
    config.pluginmanager.register(_TRACKER)


def pytest_sessionfinish(session, exitstatus):
    if not _REPORT_PATH:
        return
    report = _TRACKER.payload(int(exitstatus))
    entries = [
        {
            "canon_key": report["keys"][cid],
            "raw_id": cid,
            "def_rel": report["node_to_file"][cid],
            "outcome": outcome,
        }
        for cid, outcome in report["outcomes"].items()
    ]
    payload = {
        "nonce": _REPORT_NONCE,
        "runner_kind": "pytest",
        "total_tests_run": len(entries),
        "executed_entries": entries,
        "unexecuted_test_ids": sorted(report["node_to_file"].keys() - report["outcomes"].keys()),
        "import_errors": report["import_errors"],
        "deselected_tests": report["deselected"],
    }
    try:
        with _OPEN(_REPORT_PATH, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(_JSON_DUMPS(payload, sort_keys=True))
    except OSError:
        pass
'''


_EXPLICIT_UNITTEST_SIDEBAND_SRC = r'''import inspect
import json
import os
import re
import sys
import unittest
from pathlib import Path

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
_CWD = Path.cwd().resolve()
sys.path[:] = [p for p in sys.path if p != _SCRIPT_DIR]
if str(_CWD) not in sys.path:
    sys.path.insert(0, str(_CWD))

_REPORT_PATH = os.environ.pop("_UBBOT_EXPLICIT_REPORT_PATH", "")
_REPORT_NONCE = os.environ.pop("_UBBOT_EXPLICIT_REPORT_NONCE", "")
_OPEN = open
_JSON_DUMPS = json.dumps
''' + _PROJECT_UT_CANON_HELPERS_SRC + r'''

_EXECUTED_ENTRIES = []
_ACTIVE_INDEX_BY_OBJ = {}
_SUITE_CONTEXTS = {}
_IMPORT_ERRORS = {}
_FAILED_TEST_CLS = getattr(unittest.loader, "_FailedTest", None)
_ORIG_START = unittest.TestResult.startTest
_ORIG_SUCCESS = unittest.TestResult.addSuccess
_ORIG_FAIL = unittest.TestResult.addFailure
_ORIG_ERR = unittest.TestResult.addError
_ORIG_SKIP = unittest.TestResult.addSkip
_ORIG_XFAIL = unittest.TestResult.addExpectedFailure
_ORIG_UXPASS = unittest.TestResult.addUnexpectedSuccess
_ORIG_SUBTEST = unittest.TestResult.addSubTest


def _ubbot_start_test(self, test):
    _ORIG_START(self, test)
    if _FAILED_TEST_CLS is not None and isinstance(test, _FAILED_TEST_CLS):
        exc = getattr(test, "_exception", None)
        _IMPORT_ERRORS[str(test.id())] = f"unittest load error: {exc or test}"[:400]
        return
    if not isinstance(test, unittest.TestCase):
        return
    contexts = _SUITE_CONTEXTS.get(id(test))
    if not contexts:
        _IMPORT_ERRORS[_ubbot_leaf_id(test)] = "unplanned unittest execution"
    ck, def_rel, disp = _ubbot_member_identity(test, _CWD, contexts.popleft() if contexts else ())
    entry = {
        "canon_key": ck,
        "def_rel": def_rel,
        "display_name": disp,
        "raw_id": _ubbot_leaf_id(test),
        "outcome": "incomplete",
    }
    idx = len(_EXECUTED_ENTRIES)
    _EXECUTED_ENTRIES.append(entry)
    _ACTIVE_INDEX_BY_OBJ[id(test)] = idx


def _ubbot_mark(test, outcome):
    idx = _ACTIVE_INDEX_BY_OBJ.get(id(test))
    if idx is not None and 0 <= idx < len(_EXECUTED_ENTRIES):
        cur = _EXECUTED_ENTRIES[idx]["outcome"]
        if cur != "error" or outcome == "error":
            _EXECUTED_ENTRIES[idx]["outcome"] = outcome


def _ubbot_add_success(self, test):
    _ORIG_SUCCESS(self, test)
    _ubbot_mark(test, "passed")


def _ubbot_add_failure(self, test, err):
    _ORIG_FAIL(self, test, err)
    _ubbot_mark(test, "failure")


def _ubbot_add_error(self, test, err):
    _ORIG_ERR(self, test, err)
    if _FAILED_TEST_CLS is not None and isinstance(test, _FAILED_TEST_CLS):
        exc = getattr(test, "_exception", None)
        _IMPORT_ERRORS[str(test.id())] = f"unittest load error: {exc or test}"[:400]
        return
    _ubbot_mark(test, "error")


def _ubbot_add_skip(self, test, reason):
    _ORIG_SKIP(self, test, reason)
    _ubbot_mark(test, "skipped")


def _ubbot_add_xfail(self, test, err):
    _ORIG_XFAIL(self, test, err)
    _ubbot_mark(test, "xfail")


def _ubbot_add_uxpass(self, test):
    _ORIG_UXPASS(self, test)
    _ubbot_mark(test, "unexpected_success")


def _ubbot_add_subtest(self, test, subtest, err):
    _ORIG_SUBTEST(self, test, subtest, err)
    if err is not None:
        _ubbot_mark(test, "failure")


unittest.TestResult.startTest = _ubbot_start_test
unittest.TestResult.addSuccess = _ubbot_add_success
unittest.TestResult.addFailure = _ubbot_add_failure
unittest.TestResult.addError = _ubbot_add_error
unittest.TestResult.addSkip = _ubbot_add_skip
unittest.TestResult.addExpectedFailure = _ubbot_add_xfail
unittest.TestResult.addUnexpectedSuccess = _ubbot_add_uxpass
unittest.TestResult.addSubTest = _ubbot_add_subtest


def _ubbot_write_report():
    if not _REPORT_PATH:
        return
    failed_keys = sorted({
        e["canon_key"]
        for e in _EXECUTED_ENTRIES
        if e["outcome"] in ("failure", "error", "unexpected_success")
    })
    counts = {}
    for e in _EXECUTED_ENTRIES:
        if e["outcome"] == "incomplete":
            _IMPORT_ERRORS[e["raw_id"]] = "unittest execution ended without an outcome"
        ck = e["canon_key"]
        counts[ck] = counts.get(ck, 0) + 1
    payload = {
        "nonce": _REPORT_NONCE,
        "runner_kind": "unittest",
        "total_tests_run": len(_EXECUTED_ENTRIES),
        "executed_entries": _EXECUTED_ENTRIES,
        "executed_canon_keys": [e["canon_key"] for e in _EXECUTED_ENTRIES],
        "execution_counts_by_canon": counts,
        "failed_canon_keys": failed_keys,
        "import_errors": _IMPORT_ERRORS,
        "deselected_tests": 0,
    }
    try:
        with _OPEN(_REPORT_PATH, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(_JSON_DUMPS(payload, sort_keys=True))
    except OSError:
        pass


class _UbbotTextRunner(unittest.TextTestRunner):
    def run(self, test):
        from collections import deque
        for leaf, context in _ubbot_suite_members(test, _CWD):
            _SUITE_CONTEXTS.setdefault(id(leaf), deque()).append(context)
        return super().run(test)


try:
    sys.argv = ["unittest", *sys.argv[1:]]
    # Let unittest preserve its own exit status, including empty discovery.
    unittest.main(module=None, exit=True, testRunner=_UbbotTextRunner)
finally:
    _ubbot_write_report()
'''


_OTHER_UT_RUNNER_BINS = frozenset({"ctest", "ctest.exe", "nose2", "nose2.exe", "tox", "tox.exe"})
_OTHER_UT_PY_MODULES = frozenset({"nose2", "tox", "doctest"})
_ENV_WRAPPER_BINS = frozenset({"env", "env.exe"})
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_PY_SHORT_CM_RE = re.compile(r"^-([A-Za-z]+)([cm])(.*)$")


def _classify_explicit_ut_command(cmd: list[str]) -> tuple[str, int | None]:
    """Classify an explicit `ut_command` argv list by executable and argument position.

    Returns `(runner_kind, pytest_insert_idx)`:
    - `("pytest", idx)`: direct pytest binary or `python ... -m pytest` (idx is right after pytest)
    - `("unittest", None)`: direct unittest binary or `python ... -m unittest`
    - `("other_runner", None)`: direct ctest/nose2/tox or `python ... -m nose2|tox|doctest`
    - `("untrusted_inline_script", None)`: `python ... -c ...` inline code
    - `("unknown", None)`: unrecognized non-runner command
    """
    if not cmd:
        return "unknown", None
    base_idx = 0
    while base_idx < len(cmd):
        tok0 = str(cmd[base_idx])
        if _ENV_ASSIGN_RE.match(tok0):
            base_idx += 1
            continue
        exe0 = Path(tok0.replace("\\", "/")).name.lower()
        if exe0 in _ENV_WRAPPER_BINS:
            base_idx += 1
            while base_idx < len(cmd):
                t = str(cmd[base_idx])
                if t == "--":
                    base_idx += 1
                    break
                if t in ("-u", "-C", "--unset", "--chdir", "-S", "--split-string"):
                    base_idx += 2
                    continue
                if t.startswith("-") and len(t) > 1:
                    base_idx += 1
                    continue
                if _ENV_ASSIGN_RE.match(t):
                    base_idx += 1
                    continue
                break
            continue
        break
    if base_idx >= len(cmd):
        return "unknown", None
    exe_name = Path(str(cmd[base_idx]).replace("\\", "/")).name.lower()
    if exe_name in _PYTEST_BIN_NAMES:
        return "pytest", base_idx + 1
    if exe_name in ("unittest", "unittest.exe"):
        return "unittest", None
    if exe_name in _OTHER_UT_RUNNER_BINS:
        return "other_runner", None
    if _PYTHON_BIN_RE.fullmatch(exe_name):
        i = base_idx + 1
        while i < len(cmd):
            tok = str(cmd[i])
            if tok == "-c" or (tok.startswith("-c") and len(tok) > 2):
                return "untrusted_inline_script", None
            if tok == "-m":
                if i + 1 < len(cmd):
                    mod = str(cmd[i + 1]).lower()
                    if mod == "pytest":
                        return "pytest", i + 2
                    if mod == "unittest":
                        return "unittest", None
                    if mod in _OTHER_UT_PY_MODULES:
                        return "other_runner", None
                return "unknown", None
            if tok.startswith("-m") and len(tok) > 2:
                mod = tok[2:].lower()
                if mod == "pytest":
                    return "pytest", i + 1
                if mod == "unittest":
                    return "unittest", None
                if mod in _OTHER_UT_PY_MODULES:
                    return "other_runner", None
                return "unknown", None
            m_comb = _PY_SHORT_CM_RE.fullmatch(tok)
            if m_comb:
                if m_comb.group(2) == "c":
                    return "untrusted_inline_script", None
                inline_mod = m_comb.group(3)
                mod = (inline_mod if inline_mod else (str(cmd[i + 1]) if i + 1 < len(cmd) else "")).lower()
                next_pos = i + 1 if inline_mod else i + 2
                if mod == "pytest":
                    return "pytest", next_pos
                if mod == "unittest":
                    return "unittest", None
                if mod in _OTHER_UT_PY_MODULES:
                    return "other_runner", None
                return "unknown", None
            if tok in ("-W", "-X", "--check-hash-based-pycs"):
                i += 2
                continue
            if tok.startswith("-"):
                i += 1
                continue
            return "unknown", None
    return "unknown", None


def _detect_pytest_invocation(cmd: list[str]) -> int | None:
    """If `cmd` invokes pytest directly or via `python ... -m pytest`, return index right after pytest."""
    kind, insert_idx = _classify_explicit_ut_command(cmd)
    return insert_idx if kind == "pytest" else None


def _rewrite_unittest_with_sideband(cmd: list[str], sideband_script: Path) -> list[str] | None:
    """Rewrite `python [flags] -m unittest [args]` to run through the authenticated sideband wrapper."""
    if not cmd:
        return None
    base_idx = 0
    while base_idx < len(cmd):
        tok0 = str(cmd[base_idx])
        if _ENV_ASSIGN_RE.match(tok0):
            base_idx += 1
            continue
        exe0 = Path(tok0.replace("\\", "/")).name.lower()
        if exe0 in _ENV_WRAPPER_BINS:
            base_idx += 1
            while base_idx < len(cmd):
                t = str(cmd[base_idx])
                if t == "--":
                    base_idx += 1
                    break
                if t in ("-u", "-C", "--unset", "--chdir", "-S", "--split-string"):
                    base_idx += 2
                    continue
                if t.startswith("-") and len(t) > 1:
                    base_idx += 1
                    continue
                if _ENV_ASSIGN_RE.match(t):
                    base_idx += 1
                    continue
                break
            continue
        break
    if base_idx >= len(cmd):
        return None
    exe_name = Path(str(cmd[base_idx]).replace("\\", "/")).name.lower()
    if not _PYTHON_BIN_RE.fullmatch(exe_name):
        return None
    i = base_idx + 1
    while i < len(cmd):
        tok = str(cmd[i])
        if tok == "-c" or (tok.startswith("-c") and len(tok) > 2):
            return None
        if tok == "-m":
            if i + 1 < len(cmd) and str(cmd[i + 1]).lower() == "unittest":
                return [*cmd[:i], str(sideband_script), *cmd[i + 2 :]]
            return None
        if tok.startswith("-m") and len(tok) > 2:
            if tok[2:].lower() == "unittest":
                return [*cmd[:i], str(sideband_script), *cmd[i + 1 :]]
            return None
        m_comb = _PY_SHORT_CM_RE.fullmatch(tok)
        if m_comb:
            if m_comb.group(2) != "m":
                return None
            lead_flags = "-" + m_comb.group(1)
            inline_mod = m_comb.group(3)
            if inline_mod:
                if inline_mod.lower() == "unittest":
                    return [*cmd[:i], lead_flags, str(sideband_script), *cmd[i + 1 :]]
                return None
            if i + 1 < len(cmd) and str(cmd[i + 1]).lower() == "unittest":
                return [*cmd[:i], lead_flags, str(sideband_script), *cmd[i + 2 :]]
            return None
        if tok in ("-W", "-X", "--check-hash-based-pycs"):
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return None
    return None


def _read_project_ut_report(report_path: Path, *, expected_nonce: str) -> dict[str, Any] | None:
    """Read and authenticate the per-run UT harness JSON report written outside work_repo."""
    if not expected_nonce or not report_path.is_file():
        return None
    try:
        parsed = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict):
        return None
    got_nonce = parsed.get("nonce")
    if not isinstance(got_nonce, str) or not secrets.compare_digest(got_nonce, expected_nonce):
        return None
    return parsed


def _parse_explicit_ut_ran_count(stdout: str, stderr: str) -> int | None:
    """Parse executed test count from explicit unittest or pytest command output (including `-qq --tb=no`)."""
    clean_out = _ANSI_ESCAPE_RE.sub("", stdout or "")
    clean_err = _ANSI_ESCAPE_RE.sub("", stderr or "")
    combined = f"{clean_out}\n{clean_err}"
    ut_matches = re.findall(r"\bRan\s+(\d+)\s+tests?\b", combined)
    if ut_matches:
        return sum(int(m) for m in ut_matches)
    pytest_item_re = re.compile(
        r"\b(\d+)\s+(?:passed|failed|errors?|skipped|xfailed|xpassed)\b",
        re.IGNORECASE,
    )
    for line in reversed(combined.splitlines()):
        stripped = line.strip()
        if not stripped:
            continue
        hits = pytest_item_re.findall(stripped)
        if hits:
            return sum(int(x) for x in hits)

    # Quiet pytest progress lines with `[100%]` / `[2/2]` suffix (e.g. `pytest -qq --tb=no`)
    for stream_text in (clean_out, clean_err):
        pct_total = 0
        for line in stream_text.splitlines():
            m = _PYTEST_PROGRESS_PCT_RE.match(line.strip())
            if m:
                pct_total += len(m.group(1))
        if pct_total > 0:
            return pct_total

    # Verbose per-item pytest lines (`test_a.py::test_1 PASSED [ 50%]`)
    for stream_text in (clean_out, clean_err):
        verbose_count = sum(
            1 for line in stream_text.splitlines() if _PYTEST_VERBOSE_ITEM_RE.match(line.strip())
        )
        if verbose_count > 0:
            return verbose_count

    # Bare pytest dot/status progress lines (e.g. `..`, `.F`, `ss`, `xx`) ONLY when every non-empty line is pure progress
    for stream_text in (clean_out, clean_err):
        non_empty = [line.strip() for line in stream_text.splitlines() if line.strip()]
        if not non_empty:
            continue
        if all(_PYTEST_BARE_PROGRESS_RE.fullmatch(line) for line in non_empty):
            joined = "".join(non_empty)
            if joined:
                return len(joined)
    return None


def _evaluate_project_ut_summary(
    summary: dict[str, Any] | None,
    discovered_tests: list[str],
    *,
    config_parse_errors: dict[str, str] | None = None,
    broad_candidates: list[str] | None = None,
) -> tuple[bool, dict[str, Any]]:
    """Validate authenticated UT harness summary and return normalized accounting fields."""
    helpers = (summary or {}).get("helper_modules", [])
    if (broad_candidates and isinstance(helpers, list)
            and all(isinstance(rel, str) and rel in broad_candidates for rel in helpers)):
        discovered_tests = [rel for rel in discovered_tests if rel not in helpers]
    runner_backend = (
        str(summary.get("runner_backend"))
        if isinstance(summary, dict) and isinstance(summary.get("runner_backend"), str)
        else "unknown"
    )
    pytest_exit_code = (
        summary.get("pytest_exit_code")
        if isinstance(summary, dict) and (summary.get("pytest_exit_code") is None or type(summary.get("pytest_exit_code")) is int)
        else None
    )
    unittest_load_tests_count = (
        summary.get("unittest_load_tests_count", 0)
        if isinstance(summary, dict) and type(summary.get("unittest_load_tests_count", 0)) is int
        else 0
    )
    expected_test_files = (
        [str(x) for x in summary.get("expected_files", [])]
        if isinstance(summary, dict) and isinstance(summary.get("expected_files"), list)
        else list(discovered_tests)
    )
    executed_test_files = (
        [str(x) for x in summary.get("executed_files", [])]
        if isinstance(summary, dict) and isinstance(summary.get("executed_files"), list)
        else []
    )
    unexecuted_test_files = (
        [str(x) for x in summary.get("unexecuted_files", [])]
        if isinstance(summary, dict) and isinstance(summary.get("unexecuted_files"), list)
        else sorted(rel for rel in discovered_tests if rel not in executed_test_files)
    )
    uncollected_test_files = (
        [str(x) for x in summary.get("uncollected_files", [])]
        if isinstance(summary, dict) and isinstance(summary.get("uncollected_files"), list)
        else list(discovered_tests)
    )
    collected_counts_by_file = (
        dict(summary.get("collected_counts_by_file") or {})
        if isinstance(summary, dict) and isinstance(summary.get("collected_counts_by_file"), dict)
        else {}
    )
    executed_counts_by_file = (
        dict(summary.get("executed_counts_by_file") or {})
        if isinstance(summary, dict) and isinstance(summary.get("executed_counts_by_file"), dict)
        else {}
    )
    collected_test_count = sum(
        v for v in collected_counts_by_file.values() if type(v) is int
    )
    skipped_counts_by_file = (
        dict(summary.get("skipped_counts_by_file") or {})
        if isinstance(summary, dict) and isinstance(summary.get("skipped_counts_by_file"), dict)
        else {}
    )
    non_skipped_counts_by_file = (
        dict(summary.get("non_skipped_counts_by_file") or {})
        if isinstance(summary, dict) and isinstance(summary.get("non_skipped_counts_by_file"), dict)
        else {}
    )
    all_skipped_test_files = (
        [str(x) for x in summary.get("all_skipped_files", [])]
        if isinstance(summary, dict) and isinstance(summary.get("all_skipped_files"), list)
        else []
    )
    expected_failure_counts_by_file = (
        dict(summary.get("expected_failure_counts_by_file") or {})
        if isinstance(summary, dict) and isinstance(summary.get("expected_failure_counts_by_file"), dict)
        else {}
    )
    failure_or_error_counts_by_file = (
        dict(summary.get("failure_or_error_counts_by_file") or {})
        if isinstance(summary, dict) and isinstance(summary.get("failure_or_error_counts_by_file"), dict)
        else {}
    )
    effective_passed_counts_by_file = (
        dict(summary.get("effective_passed_counts_by_file") or {})
        if isinstance(summary, dict) and isinstance(summary.get("effective_passed_counts_by_file"), dict)
        else {}
    )
    all_expected_failure_test_files = (
        [str(x) for x in summary.get("all_expected_failure_files", [])]
        if isinstance(summary, dict) and isinstance(summary.get("all_expected_failure_files"), list)
        else []
    )
    import_errors = (
        dict(summary.get("import_errors") or {})
        if isinstance(summary, dict) and isinstance(summary.get("import_errors"), dict)
        else {}
    )
    if config_parse_errors:
        for k, v in config_parse_errors.items():
            import_errors.setdefault(f"config:{k}", str(v))
    planned_test_ids = (
        [str(x) for x in summary.get("planned_test_ids", [])]
        if isinstance(summary, dict) and isinstance(summary.get("planned_test_ids"), list)
        else []
    )
    executed_test_ids = (
        [str(x) for x in summary.get("executed_test_ids", [])]
        if isinstance(summary, dict) and isinstance(summary.get("executed_test_ids"), list)
        else []
    )
    instance_keys = (summary or {}).get("planned_canon_by_cid") or {}
    outcomes = (summary or {}).get("test_outcomes_by_id") or {}
    sources = (summary or {}).get("test_sources_by_id") or {}
    unexecuted_test_ids = (
        [str(x) for x in summary.get("unexecuted_test_ids", [])]
        if isinstance(summary, dict) and isinstance(summary.get("unexecuted_test_ids"), list)
        else sorted(set(planned_test_ids) - set(executed_test_ids))
    )
    failed_test_ids = (
        [str(x) for x in summary.get("failed_test_ids", [])]
        if isinstance(summary, dict) and isinstance(summary.get("failed_test_ids"), list)
        else []
    )
    skipped_tests = (
        summary["skipped"]
        if isinstance(summary, dict) and type(summary.get("skipped")) is int
        else 0
    )
    expected_failures = (
        summary["expected_failures"]
        if isinstance(summary, dict) and type(summary.get("expected_failures")) is int
        else 0
    )
    failures_count = (
        summary["failures"]
        if isinstance(summary, dict) and type(summary.get("failures")) is int
        else -1
    )
    errors_count = (
        summary["errors"]
        if isinstance(summary, dict) and type(summary.get("errors")) is int
        else -1
    )
    unexpected_successes = (
        summary["unexpected_successes"]
        if isinstance(summary, dict) and type(summary.get("unexpected_successes")) is int
        else -1
    )
    deselected_tests = (
        summary.get("deselected_tests", 0)
        if isinstance(summary, dict)
        else -1
    )
    total_tests_run = (
        summary["total_tests_run"]
        if isinstance(summary, dict) and type(summary.get("total_tests_run")) is int
        else 0
    )
    non_skipped_tests_run = (
        summary["non_skipped_tests_run"]
        if isinstance(summary, dict) and type(summary.get("non_skipped_tests_run")) is int
        else max(0, total_tests_run - skipped_tests)
    )
    effective_passed_tests_run = (
        summary["effective_passed_tests_run"]
        if isinstance(summary, dict) and type(summary.get("effective_passed_tests_run")) is int
        else max(
            0,
            total_tests_run
            - skipped_tests
            - expected_failures
            - max(0, failures_count)
            - max(0, errors_count)
            - max(0, unexpected_successes),
        )
    )
    per_file_non_skipped_ok = bool(discovered_tests) and all(
        type(non_skipped_counts_by_file.get(rel)) is int
        and non_skipped_counts_by_file[rel] >= 1
        for rel in discovered_tests
    )
    per_file_effective_passed_ok = bool(discovered_tests) and all(
        type(effective_passed_counts_by_file.get(rel)) is int
        and effective_passed_counts_by_file[rel] >= 1
        for rel in discovered_tests
    )
    per_file_no_failures_ok = all(
        type(failure_or_error_counts_by_file.get(rel, 0)) is int
        and failure_or_error_counts_by_file.get(rel, 0) == 0
        for rel in discovered_tests
    )
    per_file_collected_executed_ok = bool(discovered_tests) and all(
        type(collected_counts_by_file.get(rel)) is int
        and collected_counts_by_file[rel] >= 1
        and executed_counts_by_file.get(rel) == collected_counts_by_file[rel]
        for rel in discovered_tests
    )
    id_reconciliation_ok = (
        bool(planned_test_ids)
        and len(planned_test_ids) == collected_test_count
        and set(planned_test_ids) == set(executed_test_ids)
        and not unexecuted_test_ids
        and not failed_test_ids
    )
    pytest_rc_ok = (runner_backend != "pytest") or (pytest_exit_code == 0)
    summary_ok = (
        isinstance(summary, dict)
        and pytest_rc_ok
        and set(expected_test_files) == set(discovered_tests)
        and set(executed_test_files) == set(discovered_tests)
        and not unexecuted_test_files
        and not uncollected_test_files
        and not all_skipped_test_files
        and not all_expected_failure_test_files
        and not import_errors
        and per_file_non_skipped_ok
        and per_file_effective_passed_ok
        and per_file_no_failures_ok
        and per_file_collected_executed_ok
        and id_reconciliation_ok
        and type(deselected_tests) is int
        and deselected_tests == 0
        and skipped_tests >= 0
        and expected_failures >= 0
        and type(summary.get("expected_failures")) is int
        and type(summary.get("effective_passed_tests_run")) is int
        and collected_test_count >= len(discovered_tests)
        and total_tests_run == collected_test_count
        and total_tests_run >= len(discovered_tests)
        and non_skipped_tests_run > 0
        and non_skipped_tests_run >= len(discovered_tests)
        and effective_passed_tests_run > 0
        and effective_passed_tests_run >= len(discovered_tests)
        and (total_tests_run - skipped_tests) == non_skipped_tests_run
        and (
            total_tests_run
            - skipped_tests
            - expected_failures
            - failures_count
            - errors_count
            - unexpected_successes
        ) == effective_passed_tests_run
        and failures_count == 0
        and errors_count == 0
        and unexpected_successes == 0
    )
    fields: dict[str, Any] = {
        "runner_backend": runner_backend,
        "pytest_exit_code": pytest_exit_code,
        "pytest_raw_exit_code": summary.get("pytest_raw_exit_code") if isinstance(summary, dict) else None,
        "unittest_load_tests_count": unittest_load_tests_count,
        "discovered_test_files": discovered_tests,
        "expected_test_files": expected_test_files,
        "executed_test_files": executed_test_files,
        "unexecuted_test_files": unexecuted_test_files,
        "uncollected_test_files": uncollected_test_files,
        "all_skipped_test_files": all_skipped_test_files,
        "all_expected_failure_test_files": all_expected_failure_test_files,
        "collected_counts_by_file": collected_counts_by_file,
        "executed_counts_by_file": executed_counts_by_file,
        "skipped_counts_by_file": skipped_counts_by_file,
        "non_skipped_counts_by_file": non_skipped_counts_by_file,
        "expected_failure_counts_by_file": expected_failure_counts_by_file,
        "failure_or_error_counts_by_file": failure_or_error_counts_by_file,
        "effective_passed_counts_by_file": effective_passed_counts_by_file,
        "planned_test_ids": planned_test_ids,
        "executed_test_ids": executed_test_ids,
        "executed_test_instances": [
            {
                "test_id": cid,
                "canon_key": instance_keys.get(cid),
                "outcome": outcomes.get(cid),
                "source": sources.get(cid),
            }
            for cid in executed_test_ids
        ],
        "unexecuted_test_ids": unexecuted_test_ids,
        "failed_test_ids": failed_test_ids,
        "collected_test_count": collected_test_count,
        "total_tests_run": total_tests_run,
        "non_skipped_tests_run": non_skipped_tests_run,
        "effective_passed_tests_run": effective_passed_tests_run,
        "skipped_tests": skipped_tests,
        "expected_failures": expected_failures,
        "failures": failures_count,
        "errors": errors_count,
        "unexpected_successes": unexpected_successes,
        "deselected_tests": deselected_tests,
        "import_errors": import_errors,
        "report_authenticated": summary is not None,
    }
    return summary_ok, fields


def _explicit_ut_entries(sideband: dict[str, Any] | None) -> list[dict[str, str]]:
    raw_entries = (sideband or {}).get("executed_entries")
    if not isinstance(raw_entries, list):
        return []
    fields = ("canon_key", "raw_id", "def_rel", "outcome")
    return [
        {key: entry[key] for key in fields}
        for entry in raw_entries
        if isinstance(entry, dict)
        and all(isinstance(entry.get(key), str) for key in fields)
        and entry["canon_key"] and entry["raw_id"]
    ]


def _reconcile_explicit_ut(
    entries: list[dict[str, str]],
    sideband: dict[str, Any] | None,
    native_summary: dict[str, Any] | None,
    native_fields: dict[str, Any],
) -> dict[str, Any]:
    planned_ids = native_fields["planned_test_ids"]
    instance_keys = (native_summary or {}).get("planned_canon_by_cid") or {}
    by_key: dict[str, deque[str]] = defaultdict(deque)
    for cid in planned_ids:
        key = instance_keys.get(cid)
        if key:
            by_key[key].append(cid)

    matched = []
    extras = []
    failed = []
    duplicate_ids = set()
    counts: Counter[str] = Counter()
    labels_by_key: dict[str, str] = {}
    for entry in entries:
        key, raw_id = entry["canon_key"], entry["raw_id"]
        candidates = by_key.get(key)
        if candidates:
            label = candidates.popleft()
            matched.append(label)
        elif key in labels_by_key:
            label = labels_by_key[key]
            duplicate_ids.add(label)
        else:
            label = f"unmatched::{raw_id}"
            if label in counts:
                occurrence = 2
                while f"{label}#{occurrence}" in counts:
                    occurrence += 1
                label = f"{label}#{occurrence}"
            extras.append(raw_id)
        labels_by_key.setdefault(key, label)
        counts[label] += 1
        if entry["outcome"] in ("failure", "error", "unexpected_success"):
            failed.append(label)

    missing = sorted(set(planned_ids) - set(matched))
    combined_missing = sorted(set(missing) - set(native_fields["executed_test_ids"]))
    sideband = sideband or {}
    planned_files = {cid.split("::", 1)[0] for cid in planned_ids}
    complete_plan = (
        bool(planned_ids)
        and planned_files == set(native_fields["discovered_test_files"])
        and not native_fields["import_errors"]
        and native_fields["deselected_tests"] == 0
        and native_fields["collected_test_count"] == len(planned_ids)
    )
    partial = (
        not complete_plan or not entries
        or sideband.get("total_tests_run") != len(entries)
        or bool(sideband.get("deselected_tests") or sideband.get("import_errors") or sideband.get("unexecuted_test_ids"))
        or bool(missing or extras or duplicate_ids or failed)
    )
    return {
        "executed_test_ids": matched,
        "explicit_executed_counts": dict(counts),
        "explicit_duplicate_test_ids": sorted(duplicate_ids),
        "explicit_unique_executed_count": len(counts),
        "explicit_failed_test_ids": sorted(set(failed)),
        "missing_from_explicit_ids": missing,
        "missing_from_native_ids": sorted(extras),
        "explicit_coverage_complete": not partial,
        "combined_coverage_complete": complete_plan and not combined_missing,
        "combined_unexecuted_test_ids": combined_missing,
        "partial_coverage_detected": partial,
    }


def _split_config_pattern_tokens(raw_val: Any) -> list[str]:
    """Split a pytest config option (string or list of strings) into clean non-empty tokens."""
    items: list[str] = []
    if isinstance(raw_val, str):
        raw_items = [raw_val]
    elif isinstance(raw_val, (list, tuple)):
        raw_items = [str(x) for x in raw_val if isinstance(x, str)]
    else:
        return []
    for entry in raw_items:
        for tok in re.split(r"[\s,]+", entry):
            cleaned = tok.strip()
            if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
                cleaned = cleaned[1:-1].strip()
            if cleaned:
                items.append(cleaned)
    return items


def _dedupe_ordered(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _matches_file_pattern(rel_posix: str, name: str, pat: str) -> bool:
    # Native pytest matches a path pattern against the trailing components
    # of an absolute path, and a simple pattern against the basename.
    # A leading recursive prefix may match the project root itself. Since
    # the path comparison already accepts any leading directories, consuming
    # that prefix here covers both zero and multiple directory levels.
    while pat.startswith("**/"):
        pat = pat[3:]
    if "/" not in pat:
        return fnmatch.fnmatch(name, pat)
    return fnmatch.fnmatch(rel_posix, pat) or fnmatch.fnmatch("/" + rel_posix, "*/" + pat)


def _file_has_load_tests_ast(fpath: Path) -> bool:
    try:
        tree = ast.parse(fpath.read_text(encoding="utf-8", errors="replace"), filename=str(fpath))
    except Exception:
        return False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "load_tests":
            return True
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "load_tests":
                    return True
        if isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "load_tests":
                return True
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*" or (alias.asname or alias.name) == "load_tests":
                    return True
    return False


_PYTEST_BLOCKED_ZERO_ARG_ADDOPTS: frozenset[str] = frozenset({
    "-x",
    "--exitfirst",
    "--lf",
    "--last-failed",
    "--ff",
    "--failed-first",
    "--nf",
    "--new-first",
    "--sw",
    "--stepwise",
    "--stepwise-skip",
    "--collect-only",
    "--co",
    "--setup-only",
    "--setup-plan",
    "--setup-show",
    "--noconftest",
    "--cache-clear",
    "--pyargs",
    "--doctest-continue-on-failure",
    "-h",
    "--help",
    "-V",
    "--version",
})
_PYTEST_BLOCKED_VALUE_ADDOPTS: frozenset[str] = frozenset({
    "-k",
    "-m",
    "-c",
    "-o",
    "-p",
    "--ignore",
    "--ignore-glob",
    "--deselect",
    "--maxfail",
    "--rootdir",
    "--override-ini",
    "--basetemp",
    "--junitxml",
    "--lfnf",
    "--last-failed-no-failures",
    "--confcutdir",
    "--log-file",
    "--result-log",
    "--cache-show",
})
_PYTEST_KNOWN_ZERO_ARG_SHORT_FLAGS = frozenset("vqsl")
# These options consume the next argument. Normalize the two spellings
# before discovering project targets, leaving plugin options unchanged.
_PYTEST_VALUE_OPTIONS = frozenset({
    "--import-mode", "--tb", "--show-capture", "--capture", "--color",
    "--code-highlight", "--durations", "--durations-min", "--verbosity",
    "--assert", "--doctest-report", "--doctest-glob", "--log-level",
    "--log-format", "--log-date-format", "--log-cli-level", "--log-cli-format",
    "--log-cli-date-format", "--log-file-level", "--log-file-format",
    "--log-file-date-format", "--log-auto-indent", "--log-disable",
    "--junit-prefix", "--pdbcls", "--pythonwarnings", "--debug",
})


def _is_valid_ident_glob(pat: str) -> bool:
    """Return True if `pat` is a safe fnmatch identifier glob (including `[...]` character classes)."""
    if not pat or pat in ("*", "**") or pat.startswith(("!", "-")):
        return False
    if not _VALID_IDENT_GLOB_CHARS_RE.fullmatch(pat):
        return False
    in_bracket = False
    bracket_content = 0
    i = 0
    n = len(pat)
    while i < n:
        ch = pat[i]
        if in_bracket:
            if ch == "]":
                if bracket_content == 0:
                    return False
                in_bracket = False
            elif ch == "[":
                return False
            else:
                if not (ch == "!" and bracket_content == 0 and (i == 0 or pat[i - 1] == "[")):
                    bracket_content += 1
        else:
            if ch == "[":
                in_bracket = True
                bracket_content = 0
            elif ch in ("]", "!", "-"):
                return False
        i += 1
    return not in_bracket


def _split_addopts_tokens(raw_val: Any) -> list[str]:
    if isinstance(raw_val, str):
        stripped = raw_val.strip()
        if not stripped:
            return []
        try:
            return [t for t in shlex.split(stripped) if t]
        except ValueError:
            return [t for t in stripped.split() if t]
    if isinstance(raw_val, (list, tuple)):
        out: list[str] = []
        for item in raw_val:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
        return out
    return []


def _project_target(token: str, repo_dir: Path, *, allow_missing: bool = False) -> str | None:
    path = Path(token.partition("::")[0])
    if path.anchor or ".." in path.parts or token.startswith(("-", "::")):
        return None
    target = repo_dir / path
    if not target.resolve().is_relative_to(repo_dir.resolve()):
        return None
    # A stale initial path must reach pytest so its collection error is visible.
    # Only existing targets should constrain discovery of the mandatory tests.
    if allow_missing and not target.exists():
        return path.as_posix()
    if target.is_dir() or (target.is_file() and path.suffix == ".py"):
        return path.as_posix()
    return None


def _filter_project_addopts(raw_tokens: list[str], repo_dir: Path) -> tuple[list[str], list[str]]:
    """Separate safe project addopts (e.g. `--matrix=full`) from selection/narrowing/override options."""
    kept: list[str] = []
    stripped: list[str] = []
    i = 0
    n = len(raw_tokens)
    expect_unknown_opt_value = False
    while i < n:
        tok = raw_tokens[i]
        if tok == "--":
            kept.append(tok)
            for target in raw_tokens[i + 1:]:
                (kept if _project_target(target, repo_dir, allow_missing=True) else stripped).append(target)
            break
        if tok.startswith("--"):
            expect_unknown_opt_value = False
            if tok in _PYTEST_VALUE_OPTIONS and i + 1 < n and not raw_tokens[i + 1].startswith("-"):
                kept.append(tok + "=" + raw_tokens[i + 1])
                i += 2
                continue
            if "=" in tok:
                opt_name = tok.split("=", 1)[0]
                if opt_name in _PYTEST_BLOCKED_ZERO_ARG_ADDOPTS or opt_name in _PYTEST_BLOCKED_VALUE_ADDOPTS:
                    stripped.append(tok)
                else:
                    kept.append(tok)
                i += 1
                continue
            if tok in _PYTEST_BLOCKED_ZERO_ARG_ADDOPTS:
                stripped.append(tok)
                i += 1
                continue
            if tok in _PYTEST_BLOCKED_VALUE_ADDOPTS:
                stripped.append(tok)
                if i + 1 < n:
                    stripped.append(raw_tokens[i + 1])
                    i += 2
                else:
                    i += 1
                continue
            kept.append(tok)
            if tok not in ("--verbose", "--quiet", "--strict-markers", "--strict-config", "--no-header", "--no-summary", "--showlocals", "--full-trace"):
                expect_unknown_opt_value = True
            i += 1
            continue
        if tok.startswith("-") and len(tok) > 1:
            expect_unknown_opt_value = False
            if tok in ("-r", "-W") and i + 1 < n and not raw_tokens[i + 1].startswith("-"):
                kept.append(tok + raw_tokens[i + 1])
                i += 2
                continue
            if tok in _PYTEST_BLOCKED_ZERO_ARG_ADDOPTS:
                stripped.append(tok)
                i += 1
                continue
            if tok in _PYTEST_BLOCKED_VALUE_ADDOPTS:
                stripped.append(tok)
                if i + 1 < n:
                    stripped.append(raw_tokens[i + 1])
                    i += 2
                else:
                    i += 1
                continue
            if tok[:2] in _PYTEST_BLOCKED_VALUE_ADDOPTS:
                stripped.append(tok)
                i += 1
                continue
            cluster = tok[1:]
            keep_chars = []
            consumed_next = False
            for ci, ch in enumerate(cluster):
                if ch in ("x", "h", "V"):
                    stripped.append("-" + ch)
                elif ch in ("k", "m", "c", "o", "p"):
                    rest = cluster[ci + 1 :]
                    stripped.append("-" + ch + rest)
                    if not rest and i + 1 < n:
                        stripped.append(raw_tokens[i + 1])
                        consumed_next = True
                    break
                else:
                    keep_chars.append(ch)
            if keep_chars:
                kept.append("-" + "".join(keep_chars))
                if len(keep_chars) == 1 and keep_chars[0] not in _PYTEST_KNOWN_ZERO_ARG_SHORT_FLAGS and not consumed_next:
                    expect_unknown_opt_value = True
            i += 2 if consumed_next else 1
            continue
        if _project_target(tok, repo_dir, allow_missing=True) or (
            expect_unknown_opt_value and "::" not in tok and not tok.endswith(".py") and not (repo_dir / tok).exists()
        ):
            kept.append(tok)
        else:
            stripped.append(tok)
        expect_unknown_opt_value = False
        i += 1
    return kept, stripped


def _repo_has_custom_collect_hook(repo_dir: Path) -> bool:
    custom_hooks = frozenset({"pytest_collect_file", "pytest_collect_directory", "pytest_pycollect_makeitem"})
    for cf in repo_dir.rglob("conftest.py"):
        if any(part in (".git", "__pycache__") for part in cf.parts):
            continue
        try:
            tree = ast.parse(cf.read_text(encoding="utf-8", errors="replace"), filename=str(cf))
        except Exception:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in custom_hooks:
                return True
    return False


def _parse_project_pytest_config(repo_dir: Path) -> dict[str, Any]:
    """Safely parse project-declared pytest discovery patterns and union them with mandatory defaults.

    Reads `python_files`, `python_classes`, `python_functions`, `testpaths`, and non-narrowing
    `addopts` from standard pytest config files (`pytest.toml`, `.pytest.toml`, `pytest.ini`,
    `.pytest.ini`, `pyproject.toml`, `tox.ini`, `setup.cfg`).
    NEVER honors `-k`, `-m`, `--ignore`, `--deselect`, `-x`, `--maxfail`, `norecursedirs`,
    `collect_ignore`, or `!` negation patterns, and ALWAYS unions discovery patterns with
    mandatory defaults so a hostile config cannot narrow coverage.
    """
    config_files: list[str] = []
    config_parse_errors: dict[str, str] = {}
    ignored_negative_patterns: list[str] = []
    raw_files: list[str] = []
    raw_classes: list[str] = []
    raw_functions: list[str] = []
    raw_testpaths: list[str] = []
    raw_addopts: list[str] = []

    # Only the first eligible root config contributes options and discovery
    # patterns. Dedicated pytest files win even when completely empty.
    for fname in ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini",
                  "pyproject.toml", "tox.ini", "setup.cfg"):
        cfg_path = repo_dir / fname
        if not cfg_path.is_file():
            continue
        try:
            content = cfg_path.read_text(encoding="utf-8")
            if fname.endswith(".toml"):
                if tomllib is None:
                    continue
                doc = tomllib.loads(content)
                if fname == "pyproject.toml":
                    table = doc.get("tool", {}).get("pytest", {})
                    if not table:
                        continue
                    mapping = table.get("ini_options", table)
                else:
                    mapping = doc.get("pytest", {})
            else:
                section = "tool:pytest" if fname == "setup.cfg" else "pytest"
                parser = configparser.ConfigParser(interpolation=None)
                parser.read_string(content, source=fname)
                if not parser.has_section(section) and fname in ("tox.ini", "setup.cfg"):
                    continue
                mapping = dict(parser.items(section)) if parser.has_section(section) else {}
            config_files.append(fname)
            raw_files.extend(_split_config_pattern_tokens(mapping.get("python_files")))
            raw_classes.extend(_split_config_pattern_tokens(mapping.get("python_classes")))
            raw_functions.extend(_split_config_pattern_tokens(mapping.get("python_functions")))
            raw_testpaths.extend(_split_addopts_tokens(mapping.get("testpaths")))
            raw_addopts.extend(_split_addopts_tokens(mapping.get("addopts")))
        except (OSError, ValueError, AttributeError, configparser.Error) as exc:
            config_parse_errors[fname] = f"{type(exc).__name__}: {exc}"
        break

    proj_files: list[str] = []
    for pat in raw_files:
        if pat.startswith(("!", "-")):
            ignored_negative_patterns.append(f"python_files:{pat}")
            continue
        norm = pat.replace("\\", "/")
        if not norm or ".." in Path(norm).parts or norm.startswith("/"):
            continue
        # pytest globs apply to the entire filename. Discovery already
        # restricts candidates to tracked Python modules; check_* and
        # spec_*.p[y] are as meaningful as an explicit .py suffix.
        proj_files.append(norm)

    proj_classes: list[str] = []
    for pat in raw_classes:
        if pat.startswith(("!", "-")):
            ignored_negative_patterns.append(f"python_classes:{pat}")
            continue
        if _is_valid_ident_glob(pat):
            proj_classes.append(pat)

    proj_functions: list[str] = []
    for pat in raw_functions:
        if pat.startswith(("!", "-")):
            ignored_negative_patterns.append(f"python_functions:{pat}")
            continue
        if _is_valid_ident_glob(pat):
            proj_functions.append(pat)

    proj_testpaths: list[str] = []
    for tp in raw_testpaths:
        if tp.startswith(("!", "-")):
            ignored_negative_patterns.append(f"testpaths:{tp}")
            continue
        norm_tp = tp.replace("\\", "/").rstrip("/")
        parts = Path(norm_tp)
        if not norm_tp or parts.anchor or ".." in parts.parts:
            continue
        for target in glob.iglob(norm_tp, root_dir=repo_dir, recursive=True):
            path = repo_dir / target
            if path.exists() and path.resolve().is_relative_to(repo_dir.resolve()):
                proj_testpaths.append(path.relative_to(repo_dir).as_posix())

    proj_files = _dedupe_ordered(proj_files)
    proj_classes = _dedupe_ordered(proj_classes)
    proj_functions = _dedupe_ordered(proj_functions)
    proj_testpaths = _dedupe_ordered(proj_testpaths)
    filtered_addopts, stripped_addopts = _filter_project_addopts(raw_addopts, repo_dir)
    declared_targets = _dedupe_ordered([
        path for token in filtered_addopts if (path := _project_target(token, repo_dir, allow_missing=True))
    ])
    positional_targets = _dedupe_ordered([
        path for token in filtered_addopts if (path := _project_target(token, repo_dir))
    ])

    union_files = _dedupe_ordered([*_DEFAULT_PYTEST_FILES, *proj_files])
    union_classes = _dedupe_ordered([*_DEFAULT_PYTEST_CLASSES, *proj_classes])
    union_functions = _dedupe_ordered([*_DEFAULT_PYTEST_FUNCTIONS, *proj_functions])

    return {
        "config_files": config_files,
        "config_parse_errors": config_parse_errors,
        "ignored_negative_patterns": ignored_negative_patterns,
        "raw_addopts": raw_addopts,
        "filtered_addopts": filtered_addopts,
        "stripped_addopts": stripped_addopts,
        "has_custom_collect_file": _repo_has_custom_collect_hook(repo_dir),
        "project_python_files": proj_files,
        "project_python_classes": proj_classes,
        "project_python_functions": proj_functions,
        "project_testpaths": positional_targets or proj_testpaths,
        "positional_targets": positional_targets,
        "declared_targets": declared_targets,
        "union_python_files": union_files,
        "union_python_classes": union_classes,
        "union_python_functions": union_functions,
    }


def _discover_project_unit_tests(
    repo_dir: Path, *, config: dict[str, Any] | None = None, explicit_command: list[str] | None = None,
) -> tuple[list[str], list[str] | None]:
    """Discover real Python project unit tests in a replayed repository.

    Uses `git -c core.quotePath=false ls-files -z` so non-ASCII paths are never escaped,
    and matches tracked `.py` files against the union of mandatory default patterns
    (`test*.py`, `*_test.py` repo-wide) and project-declared `python_files` patterns
    (scoped to `testpaths` when configured, else repo-wide), or are directly
    selected files in `testpaths`. Returns
    `(discovered_relpaths, harness_command_or_none)`.
    """
    ls_ok, tracked, _ = _git_ls_files(repo_dir)
    if not ls_ok:
        return [], None
    cfg = config if config is not None else _parse_project_pytest_config(repo_dir)
    # An explicit pytest command can name a tracked Python file outside
    # default discovery. Independently verify the whole file, even for a
    # node selector. Never narrow the mandatory defaults to that selection.
    explicit_files: set[str] = set()
    start = _detect_pytest_invocation(explicit_command or [])
    if start is not None:
        tokens, _ = _filter_project_addopts(explicit_command[start:], repo_dir)
        explicit_files = {name for token in tokens if (name := _project_target(token, repo_dir))}
    extra_file_patterns = [p for p in cfg["project_python_files"] if p not in _DEFAULT_PYTEST_FILES]
    testpaths = cfg["project_testpaths"]

    matched_set: set[str] = set()
    broad_candidates: list[str] = []
    load_tests_inits: list[str] = []
    for rel in tracked:
        fp = Path(rel)
        if fp.suffix != ".py":
            continue
        if any(part in (".git", "__pycache__") for part in fp.parts[:-1]):
            continue
        rel_posix = fp.as_posix()
        name = fp.name
        if (rel_posix in testpaths or rel_posix in explicit_files) and name not in ("conftest.py", "setup.py"):
            matched_set.add(rel_posix)
            continue
        if name == "__init__.py":
            if _file_has_load_tests_ast(repo_dir / rel):
                load_tests_inits.append(rel_posix)
            continue
        if name in ("conftest.py", "setup.py"):
            continue
        if any(_matches_file_pattern(rel_posix, name, pat) for pat in _DEFAULT_PYTEST_FILES):
            matched_set.add(rel_posix)
            continue
        if extra_file_patterns:
            in_scope = (
                not testpaths
                or any(tp == "." or rel_posix.startswith(f"{tp}/") for tp in testpaths)
            )
            if not in_scope:
                continue
            patterns = [pat for pat in extra_file_patterns if _matches_file_pattern(rel_posix, name, pat)]
            if patterns:
                matched_set.add(rel_posix)
                if all(pat.rsplit("/", 1)[-1] in ("*", "*.py") for pat in patterns):
                    broad_candidates.append(rel_posix)

    if not matched_set and load_tests_inits:
        matched_set.update(load_tests_inits)

    cfg["broad_candidates"] = sorted(broad_candidates)
    matched = sorted(matched_set)
    if not matched and not cfg["declared_targets"] and not cfg["config_parse_errors"]:
        return [], None
    return matched, [sys.executable, "-B", "-c", "<project_ut_harness>", *matched]


def _check_replayed_tree_integrity(repo_dir: Path, expected_tree: str) -> tuple[bool, list[str], int]:
    """Check HEAD^{tree} match, clean working tree, and absence of conflict markers."""
    errors: list[str] = []
    r_tree = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD^{tree}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r_tree.returncode != 0:
        return False, [f"git rev-parse failed: {r_tree.stderr.strip()}"], 0
    got_tree = r_tree.stdout.strip()
    if got_tree != expected_tree:
        errors.append(f"tree mismatch: {got_tree} != {expected_tree}")

    r_stat = subprocess.run(
        ["git", "-C", str(repo_dir), "-c", "core.quotePath=false", "status", "--porcelain"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r_stat.returncode != 0:
        errors.append(f"git status failed: {r_stat.stderr.strip()}")
    elif r_stat.stdout.strip():
        errors.append(f"dirty replayed tree: {r_stat.stdout.strip()}")

    ls_ok, tracked, ls_err = _git_ls_files(repo_dir)
    if not ls_ok:
        errors.append(f"git ls-files failed: {ls_err}")
    elif not tracked:
        errors.append("no tracked files in replayed tree")
    for rel in tracked:
        fp = repo_dir / rel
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
    return len(errors) == 0, errors, len(tracked)


def _check_replayed_syntax_only(repo_dir: Path) -> tuple[bool, list[str], int]:
    """Check syntax of tracked C/H/Python files without modifying the working tree."""
    ls_ok, tracked, ls_err = _git_ls_files(repo_dir)
    if not ls_ok:
        return False, [f"git ls-files failed: {ls_err}"], 0
    errors: list[str] = []
    checked = 0
    for rel in tracked:
        fp = repo_dir / rel
        if not fp.is_file():
            errors.append(f"missing tracked file: {rel}")
            continue
        if fp.suffix == ".py":
            checked += 1
            try:
                compile(fp.read_text(encoding="utf-8"), rel, "exec")
            except (SyntaxError, ValueError, UnicodeDecodeError) as exc:
                errors.append(f"python syntax check failed for {rel}: {exc}")
        elif fp.suffix in (".c", ".h"):
            checked += 1
            txt = fp.read_text(encoding="utf-8", errors="replace")
            errors.extend(validate_c_syntax(txt, filename=rel))
    return len(errors) == 0, errors, checked


def _run_ut_and_check_tree(
    command: list[str], repo: Path, env: dict[str, str], expected_tree: str,
) -> tuple[subprocess.CompletedProcess[str], bool, str]:
    """Propagate launch errors, but keep process evidence if the subsequent Git check fails."""
    proc = subprocess.run(command, cwd=str(repo), env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    try:
        tree = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "HEAD^{tree}"], text=True, encoding="utf-8",
        ).strip()
        dirty = subprocess.check_output(
            ["git", "-C", str(repo), "-c", "core.quotePath=false", "status", "--porcelain"],
            text=True, encoding="utf-8",
        ).strip()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return proc, False, f"post-UT tree verification failed: {exc}"
    return proc, tree == expected_tree and not dirty, dirty


def _run_w01_replayed_checks(
    *,
    base_repo_dir: Path,
    base_commit: str,
    patch_text: str,
    patch_digest: str,
    reviewed_tree: str | None,
    reviewed_series_digest: str,
    w01_replay: dict[str, Any],
    ut_command: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Run 4-way W01 verification: syntax, tree integrity, compile gate, and real project UT."""
    common_meta = {
        "target_tree": reviewed_tree,
        "base_commit": base_commit,
        "patch_digest": patch_digest,
        "series_digest": reviewed_series_digest,
        "target_toolchain_executed": False,
    }

    def replay_failed(err: str, command: str):
        syntax_fail = {
            **common_meta,
            "receipt_kind": "syntax_verification",
            "verification_kind": "host_c_syntax_gate",
            "command": command,
            "exit_code": 1,
            "env_summary": {"error": err},
        }
        tree_fail = {
            **common_meta,
            "receipt_kind": "tree_integrity_verification",
            "verification_kind": "git_tree_integrity_gate",
            "command": command,
            "exit_code": 1,
            "env_summary": {"error": err},
        }
        compile_fail = {
            **common_meta,
            "receipt_kind": "compile_verification",
            "mode": "module",
            "command": command,
            "exit_code": 1,
            "env_summary": {"error": err},
            "verification_kind": _VERIFICATION_KIND,
        }
        ut_blocked = {
            **common_meta,
            "receipt_kind": "ut_verification",
            "mode": "unit_test",
            "command": "skipped_after_replay_failure",
            "exit_code": 1,
            "env_summary": {"error": err},
            "verification_kind": "project_ut_blocked_by_compile_failure",
            "project_ut_executed": False,
        }
        return (
            make_step_record("syntax:host", "failed", receipt=syntax_fail),
            make_step_record("tree:integrity", "failed", receipt=tree_fail),
            make_step_record("compile:module", "failed", receipt=compile_fail),
            make_step_record(
                "ut:project",
                "blocked",
                recovery_condition="resolve W01 replay/compile failure before running UT gate",
                receipt=ut_blocked,
            ),
        )

    if not w01_replay.get("ok") or not reviewed_tree:
        return replay_failed(str(w01_replay.get("error") or "w01_replay_failed"), "replay_series_in_isolated_repo")

    with tempfile.TemporaryDirectory(prefix="ubbot-w01-verify-") as td:
        work_repo = (Path(td) / "replayed").resolve()
        command = "git checkout (isolated)"
        try:
            checkout = checkout_isolated_base(base_repo_dir, work_repo, base_commit)
            if checkout.returncode:
                return replay_failed(checkout.stderr.strip() or "git checkout failed", command)
            # Use the same MIME, attribution and commit semantics as the reviewed
            # and delivered trees. Keep the digests bound to the original bytes.
            command = "replay_one_patch"
            replay_one_patch(work_repo, base_commit, patch_text)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return replay_failed(str(exc), command)

        # 1. Tree integrity verification
        tree_ok, tree_errs, tracked_count = _check_replayed_tree_integrity(work_repo, reviewed_tree)
        tree_res = make_step_record(
            "tree:integrity",
            "passed" if tree_ok else "failed",
            receipt={
                **common_meta,
                "receipt_kind": "tree_integrity_verification",
                "verification_kind": "git_tree_integrity_gate",
                "command": "git rev-parse HEAD^{tree} && git status --porcelain",
                "exit_code": 0 if tree_ok else 1,
                "env_summary": {
                    "cwd": str(work_repo),
                    "tracked_files": tracked_count,
                    "errors": tree_errs,
                },
            },
        )

        # 2. Host C/Python syntax verification
        syntax_ok, syntax_errs, syntax_checked = _check_replayed_syntax_only(work_repo)
        syntax_res = make_step_record(
            "syntax:host",
            "passed" if syntax_ok else "failed",
            receipt={
                **common_meta,
                "receipt_kind": "syntax_verification",
                "verification_kind": "host_c_syntax_gate",
                "command": "engines.compile_runner.validate_c_syntax",
                "exit_code": 0 if syntax_ok else 1,
                "env_summary": {
                    "cwd": str(work_repo),
                    "source_files_checked": syntax_checked,
                    "errors": syntax_errs,
                },
            },
        )

        # 3. Host compile gate verification (subprocess execution with explicit non-toolchain accounting)
        compile_res = run_compile_verification(
            mode="module",
            target_dir=work_repo,
            command=[sys.executable, "-B", "-c", _W01_COMPILE_CHECK_SCRIPT, reviewed_tree, str(UBBOT_ROOT)],
        )
        if isinstance(compile_res.get("receipt"), dict):
            compile_res["receipt"].update(
                {
                    **common_meta,
                    "receipt_kind": "compile_verification",
                    "verification_kind": _VERIFICATION_KIND,
                    "reviewed_attribution": reviewed_attribution(patch_text),
                }
            )

        # 4. Real project unit test execution (never conflated with tree integrity check!)
        if compile_res.get("status") != "passed" or not tree_ok:
            ut_res = make_step_record(
                "ut:project",
                "blocked",
                recovery_condition="resolve W01 C syntax/compile gate failure before running UT gate",
                receipt={
                    **common_meta,
                    "receipt_kind": "ut_verification",
                    "mode": "unit_test",
                    "command": "skipped_after_compile_gate_failure",
                    "exit_code": 1,
                    "env_summary": {"reason": "compile_gate_failed"},
                    "verification_kind": "project_ut_blocked_by_compile_failure",
                    "project_ut_executed": False,
                },
            )
        else:
            project_test_cfg = _parse_project_pytest_config(work_repo)
            # An empty override has no executable and must not suppress discovery.
            if ut_command == []:
                ut_command = None
            discovered_tests, auto_cmd = _discover_project_unit_tests(
                work_repo, config=project_test_cfg, explicit_command=ut_command,
            )
            project_cfg_json = json.dumps(project_test_cfg, sort_keys=True)
            run_cmd = list(ut_command) if ut_command is not None else auto_cmd
            if run_cmd:
                with tempfile.TemporaryDirectory(prefix="ubbot-ut-rpt-") as rpt_dir:
                    rpt_root = Path(rpt_dir)
                    run_nonce = secrets.token_hex(16)
                    report_path = rpt_root / f"rpt-{secrets.token_hex(16)}.json"
                    ut_env = dict(os.environ)
                    ut_env["PYTHONDONTWRITEBYTECODE"] = "1"
                    ut_env.setdefault("PYTHONUTF8", "1")
                    ut_env.setdefault("PYTHONIOENCODING", "utf-8")
                    ut_env.setdefault("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")

                    exec_cmd = list(run_cmd)
                    explicit_sideband_nonce = ""
                    explicit_sideband_path: Path | None = None
                    harness_script_path = rpt_root / "_ubbot_ut_harness.py"
                    harness_cmd: list[str] | None = None
                    if auto_cmd:
                        harness_script_path.write_text(
                            _PROJECT_UT_HARNESS_SRC,
                            encoding="utf-8",
                            newline="\n",
                        )
                        harness_cmd = [sys.executable, "-B", str(harness_script_path), *discovered_tests]
                    if ut_command is None:
                        assert harness_cmd is not None
                        exec_cmd = harness_cmd
                        ut_env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
                        ut_env.pop("PYTEST_ADDOPTS", None)
                        ut_env["_UBBOT_UT_REPORT_PATH"] = str(report_path)
                        ut_env["_UBBOT_UT_REPORT_NONCE"] = run_nonce
                        ut_env["_UBBOT_UT_CONFIG_JSON"] = project_cfg_json
                    else:
                        pytest_idx = _detect_pytest_invocation(exec_cmd)
                        if pytest_idx is not None:
                            sideband_dir = rpt_root / "sideband_plugin"
                            sideband_dir.mkdir(parents=True, exist_ok=True)
                            (sideband_dir / "_ubbot_sideband_pytest.py").write_text(
                                _EXPLICIT_PYTEST_SIDEBAND_SRC,
                                encoding="utf-8",
                                newline="\n",
                            )
                            explicit_sideband_nonce = secrets.token_hex(16)
                            explicit_sideband_path = rpt_root / f"explicit-rpt-{secrets.token_hex(16)}.json"
                            existing_pypath = ut_env.get("PYTHONPATH", "")
                            ut_env["PYTHONPATH"] = (
                                f"{sideband_dir}{os.pathsep}{existing_pypath}"
                                if existing_pypath
                                else str(sideband_dir)
                            )
                            ut_env["_UBBOT_EXPLICIT_REPORT_PATH"] = str(explicit_sideband_path)
                            ut_env["_UBBOT_EXPLICIT_REPORT_NONCE"] = explicit_sideband_nonce
                            exec_cmd = (
                                exec_cmd[:pytest_idx]
                                + ["-p", "_ubbot_sideband_pytest"]
                                + exec_cmd[pytest_idx:]
                            )
                        else:
                            ut_sideband_path = rpt_root / "_ubbot_sideband_unittest.py"
                            rewritten_ut = _rewrite_unittest_with_sideband(exec_cmd, ut_sideband_path)
                            if rewritten_ut is not None:
                                ut_sideband_path.write_text(
                                    _EXPLICIT_UNITTEST_SIDEBAND_SRC,
                                    encoding="utf-8",
                                    newline="\n",
                                )
                                explicit_sideband_nonce = secrets.token_hex(16)
                                explicit_sideband_path = rpt_root / f"explicit-ut-{secrets.token_hex(16)}.json"
                                ut_env["_UBBOT_EXPLICIT_REPORT_PATH"] = str(explicit_sideband_path)
                                ut_env["_UBBOT_EXPLICIT_REPORT_NONCE"] = explicit_sideband_nonce
                                exec_cmd = rewritten_ut

                    def launch_failed(exc: Exception, explicit: dict[str, Any] | None = None):
                        # The native coverage check can fail to start after a real
                        # explicit run. Preserve its observations in that case.
                        phase = "native" if explicit is not None else "explicit" if ut_command else "automatic"
                        error = f"Cannot start {phase} project UT: {type(exc).__name__}: {exc}"
                        summary = {
                            "cwd": str(work_repo), "discovered_test_files": discovered_tests,
                            **(explicit or {}), "error": error, "launch_failed": phase,
                            "partial_coverage_detected": True, "combined_coverage_complete": False,
                        }
                        if phase == "explicit":
                            summary.update(explicit_command_exit_code=None, explicit_coverage_complete=False)
                        failed = make_step_record(
                            "ut:project", "failed", reason=error,
                            receipt={
                                **common_meta, "receipt_kind": "ut_verification", "mode": "unit_test",
                                "command": " ".join(run_cmd), "exit_code": 1, "env_summary": summary,
                                "verification_kind": "project_ut_launch_failed",
                                "project_ut_executed": explicit is not None,
                            },
                        )
                        return syntax_res, tree_res, compile_res, failed

                    try:
                        proc, tree_intact, post_dirty = _run_ut_and_check_tree(
                            exec_cmd, work_repo, ut_env, reviewed_tree,
                        )
                    except (OSError, ValueError, subprocess.SubprocessError) as exc:
                        return launch_failed(exc)
                    if ut_command is None:
                        summary = _read_project_ut_report(report_path, expected_nonce=run_nonce)
                        summary_ok, summary_fields = _evaluate_project_ut_summary(
                            summary,
                            discovered_tests,
                            config_parse_errors=project_test_cfg["config_parse_errors"],
                            broad_candidates=project_test_cfg.get("broad_candidates"),
                        )
                        ut_passed = (proc.returncode == 0) and tree_intact and summary_ok
                        display_cmd = " ".join([run_cmd[0], "-B", "-c", "<project_ut_harness>", *discovered_tests])
                        ut_env_summary: dict[str, Any] = {
                            "cwd": str(work_repo),
                            **summary_fields,
                            "partial_coverage_detected": not summary_ok,
                            "project_test_config": project_test_cfg,
                            "tree_verified": tree_intact,
                            "post_dirty": post_dirty,
                        }
                        ver_kind = (
                            "project_ut_pytest_executed"
                            if summary_fields.get("runner_backend") == "pytest"
                            else "project_unittest_executed"
                        )
                    else:
                        display_cmd = " ".join(run_cmd)
                        explicit_runner_kind, _ = _classify_explicit_ut_command(run_cmd)
                        explicit_runner_recognized = explicit_runner_kind in ("pytest", "unittest", "other_runner")
                        # Command success alone does not establish coverage.
                        # Only the reconciled, nonempty plan can mark W01 passed.
                        ut_passed = False
                        ver_kind = "project_ut_command_partial_or_failed"
                        explicit_sideband = (
                            _read_project_ut_report(
                                explicit_sideband_path,
                                expected_nonce=explicit_sideband_nonce,
                            )
                            if explicit_sideband_path is not None and explicit_sideband_nonce
                            else None
                        )
                        if (
                            explicit_sideband is not None
                            and type(explicit_sideband.get("total_tests_run")) is int
                        ):
                            explicit_ran_count: int | None = explicit_sideband["total_tests_run"]
                        elif explicit_runner_recognized:
                            explicit_ran_count = _parse_explicit_ut_ran_count(proc.stdout, proc.stderr)
                        else:
                            explicit_ran_count = None
                        explicit_entries = _explicit_ut_entries(explicit_sideband)
                        failed_ids = sorted({item["raw_id"] for item in explicit_entries
                                             if item["outcome"] in ("failure", "error", "unexpected_success")})
                        ut_env_summary = {
                            "cwd": str(work_repo),
                            "discovered_test_files": discovered_tests,
                            "project_test_config": project_test_cfg,
                            "explicit_runner_kind": explicit_runner_kind,
                            "explicit_runner_recognized": explicit_runner_recognized,
                            "explicit_sideband_authenticated": explicit_sideband is not None,
                            "executed_test_ids_source": (
                                f"explicit_sideband:{explicit_runner_kind}" if explicit_sideband else "unverified"
                            ),
                            "explicit_command_exit_code": proc.returncode,
                            "explicit_command_ran_count": explicit_ran_count,
                            "executed_test_ids": [entry["raw_id"] for entry in explicit_entries],
                            "explicit_executed_test_ids": [entry["raw_id"] for entry in explicit_entries],
                            "explicit_executed_test_instances": explicit_entries,
                            "failed_test_ids": failed_ids,
                            "explicit_failed_test_ids": failed_ids,
                            "explicit_coverage_complete": False,
                            "combined_coverage_complete": False,
                            "partial_coverage_detected": True,
                            "tree_verified": tree_intact,
                            "post_dirty": post_dirty,
                        }
                        # Do not execute test bodies for a collection-only request.
                        # A second run cannot replace a missing first execution.
                        if proc.returncode == 0 and tree_intact and harness_cmd and explicit_entries:
                            native_nonce = secrets.token_hex(16)
                            native_report_path = rpt_root / f"native-rpt-{secrets.token_hex(16)}.json"
                            native_env = dict(os.environ)
                            native_env["PYTHONDONTWRITEBYTECODE"] = "1"
                            native_env.setdefault("PYTHONUTF8", "1")
                            native_env.setdefault("PYTHONIOENCODING", "utf-8")
                            native_env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
                            native_env.pop("PYTEST_ADDOPTS", None)
                            native_env["_UBBOT_UT_REPORT_PATH"] = str(native_report_path)
                            native_env["_UBBOT_UT_REPORT_NONCE"] = native_nonce
                            native_env["_UBBOT_UT_CONFIG_JSON"] = project_cfg_json
                            try:
                                native_proc, post_native_intact, post_native_dirty = _run_ut_and_check_tree(
                                    harness_cmd, work_repo, native_env, reviewed_tree,
                                )
                            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                                return launch_failed(exc, ut_env_summary)
                            native_summary = _read_project_ut_report(native_report_path, expected_nonce=native_nonce)
                            native_summary_ok, native_fields = _evaluate_project_ut_summary(
                                native_summary,
                                discovered_tests,
                                config_parse_errors=project_test_cfg["config_parse_errors"],
                                broad_candidates=project_test_cfg.get("broad_candidates"),
                            )
                            native_ok = (native_proc.returncode == 0) and post_native_intact and native_summary_ok
                            native_planned_ids = native_fields["planned_test_ids"]
                            native_total_items = native_fields["collected_test_count"]
                            coverage = _reconcile_explicit_ut(
                                explicit_entries, explicit_sideband, native_summary, native_fields,
                            )
                            partial = coverage["partial_coverage_detected"]
                            missing_from_explicit = coverage["missing_from_explicit_ids"]
                            failing_native_files = sorted(
                                rel for rel in discovered_tests
                                if native_fields["failure_or_error_counts_by_file"].get(rel, 0) > 0
                                or native_fields["effective_passed_counts_by_file"].get(rel, 0) == 0
                            )
                            unexecuted_files = (
                                set(native_fields["unexecuted_test_files"])
                                | set(native_fields["uncollected_test_files"])
                                | {cid.split("::", 1)[0] for cid in missing_from_explicit}
                            )
                            ut_env_summary.update(
                                {
                                    **coverage,
                                    "discovered_test_files": native_fields["discovered_test_files"],
                                    "collected_counts_by_file": native_fields["collected_counts_by_file"],
                                    "executed_counts_by_file": native_fields["executed_counts_by_file"],
                                    "effective_passed_counts_by_file": native_fields["effective_passed_counts_by_file"],
                                    "failure_or_error_counts_by_file": native_fields["failure_or_error_counts_by_file"],
                                    "uncollected_test_files": native_fields["uncollected_test_files"],
                                    "unexecuted_test_files": sorted(unexecuted_files),
                                    "planned_test_ids": native_planned_ids,
                                    "native_planned_test_ids": native_planned_ids,
                                    "native_executed_test_ids": native_fields["executed_test_ids"],
                                    "native_executed_test_instances": native_fields["executed_test_instances"],
                                    "unexecuted_test_ids": sorted(set(missing_from_explicit) | set(native_fields["unexecuted_test_ids"])),
                                    "failed_test_ids": sorted(
                                        set(native_fields["failed_test_ids"]) | set(coverage["explicit_failed_test_ids"])
                                    ),
                                    "all_skipped_test_files": native_fields["all_skipped_test_files"],
                                    "all_expected_failure_test_files": native_fields["all_expected_failure_test_files"],
                                    "import_errors": native_fields["import_errors"],
                                    "native_runner_backend": native_fields["runner_backend"],
                                    "unittest_load_tests_count": native_fields["unittest_load_tests_count"],
                                    "native_verification_passed": native_ok,
                                    "collected_test_count": native_total_items,
                                    "native_collected_count": native_total_items,
                                    "tree_verified": tree_intact and post_native_intact,
                                    "post_dirty": post_dirty or post_native_dirty,
                                }
                            )
                            if not native_ok or partial:
                                ut_env_summary["native_failure_summary"] = {
                                    "native_returncode": native_proc.returncode,
                                    "native_failures": native_fields["failures"],
                                    "native_errors": native_fields["errors"],
                                    "failing_or_unpassed_files": failing_native_files,
                                    "explicit_command_ran_count": explicit_ran_count,
                                    "native_collected_count": native_total_items,
                                    "explicit_deselected_tests": (explicit_sideband or {}).get("deselected_tests", 0),
                                    "missing_from_explicit_ids": missing_from_explicit,
                                    "missing_from_native_ids": coverage["missing_from_native_ids"],
                                    "native_stdout_tail": native_proc.stdout[-500:],
                                    "native_stderr_tail": native_proc.stderr[-500:],
                                }
                            else:
                                ut_passed = True
                                ver_kind = "project_ut_command_executed"
                                ut_env_summary.update(
                                    {
                                        key: native_fields[key] for key in (
                                            "total_tests_run", "non_skipped_tests_run", "effective_passed_tests_run",
                                            "skipped_tests", "expected_failures", "deselected_tests",
                                        )
                                    }
                                )
                eff_exit = 0 if ut_passed else (proc.returncode if proc.returncode != 0 else 1)
                ut_res = make_step_record(
                    "ut:project",
                    "passed" if ut_passed else "failed",
                    required=True,
                    receipt={
                        **common_meta,
                        "receipt_kind": "ut_verification",
                        "mode": "unit_test",
                        "command": display_cmd,
                        "exit_code": eff_exit,
                        "env_summary": ut_env_summary,
                        "stdout_tail": proc.stdout[-500:],
                        "stderr_tail": proc.stderr[-500:],
                        "verification_kind": ver_kind,
                        "project_ut_executed": True,
                    },
                )
            else:
                ut_res = make_step_record(
                    "ut:project",
                    "not_run",
                    required=False,
                    reason="no project unit tests discovered; pending verification",
                    receipt={
                        **common_meta,
                        "receipt_kind": "ut_verification",
                        "mode": "unit_test",
                        "verification_kind": "project_ut_not_discovered_pending",
                        "project_ut_executed": False,
                        "exit_code": None,
                    },
                )

        return syntax_res, tree_res, compile_res, ut_res


def run_end_to_end_linkage(
    *,
    state_root: Path,
    project_name: str,
    change_id: str,
    base_repo_dir: Path,
    base_commit: str,
    initial_symptom: dict[str, Any],
    oracle_materials: dict[str, dict[str, Any]],
    requested_artifacts: list[str],
    patch_text: str,
    series_for_delivery: list[dict[str, Any]],
    source_repo: str,
    source_branch: str,
    upstream_repo: str,
    target_branch: str,
    pr_title: str,
    pr_purpose: str,
    recheck_requested: bool = True,
    recheck_materials: dict[str, dict[str, Any]] | None = None,
    mutate_patch_after_review: str | None = None,
    allow_tree_equivalent_split: bool = False,
    ut_command: list[str] | None = None,
) -> dict[str, Any]:
    """Run W04 -> W01 -> W02 -> [W03] -> W05 under one change_id with automatic stale-receipt guard."""
    patch_digest = compute_patch_digest(patch_text)
    ctx = ExecutionContext(state_root / project_name, change_id)
    # An empty argv selects the same automatic discovery as an omitted command.
    verification_config = {"ut_command": list(ut_command)} if ut_command else {}
    ctx.init_or_load(
        workflow_id="linkage-W04-W01-W02-W03-W05",
        repo_commits={upstream_repo: base_commit},
        patch_digest=patch_digest,
        verification_config=verification_config,
    )
    # Bind the complete request before any verification can stop the run.
    # Keep the metadata verdict after review so an earlier failure still wins.
    series_errors = validate_delivery_series(series_for_delivery, allow_tree_equivalent_split)
    if series_errors:
        # Invalid input may not even be a JSON list (e.g. a tuple).
        request = {"invalid": repr((series_for_delivery, allow_tree_equivalent_split))}
    else:
        request = {
            "series": [
                {"id": item["patch_id"], "patch_digest": compute_patch_digest(item["patch_text"]),
                 "depends_on": item.get("depends_on", []), "target_repo": item.get("target_repo", upstream_repo)}
                for item in series_for_delivery
            ],
            "allow_tree_equivalent_split": allow_tree_equivalent_split,
        }
    ctx.bind_stage_inputs("W05_delivery", {
        **request,
        "source": [source_repo, source_branch],
        "target": [upstream_repo, target_branch],
        "pr_title": pr_title,
        "pr_purpose": pr_purpose,
    })

    def invalidate_delivery(reason: str, *stages: str) -> list[str]:
        return ctx.invalidate_stages(
            [*stages, "W05_delivery"], reason=reason, preserve_success_of="W05_delivery",
        )

    stage_receipts: dict[str, Any] = {}

    # Stage 1: W04 KDebug triage (depends only on repo_commits)
    oracle = ProgressiveEvidenceOracle(oracle_materials)
    w04_report = triage_incident(
        change_id=change_id,
        source_commit=base_commit,
        initial_symptom=initial_symptom,
        oracle=oracle,
        requested_artifacts=requested_artifacts,
    )
    w04_rep_status = w04_report.get("status", "failed")
    w04_status = "passed" if w04_rep_status in ("passed", "incomplete") else "failed"
    ctx.record_stage("W04_kdebug", status=w04_status, depends_on_inputs=["repo_commits"], receipt=w04_report)
    stage_receipts["W04"] = {"status": w04_rep_status}

    # Stage 2: W01 Driver dev (isolated replay + 4-way syntax/tree/compile/UT verification)
    patch_res = validate_patch(patch_text, target_repo=upstream_repo, require_signoff=True)
    w01_replay = replay_series_in_isolated_repo(
        base_repo_dir, base_commit, [patch_text], verify_step_syntax=False
    )
    reviewed_tree: str | None = w01_replay.get("final_tree") if w01_replay.get("ok") else None
    reviewed_series_digest: str = w01_replay["series_digest"]
    syntax_res, tree_res, compile_res, ut_res = _run_w01_replayed_checks(
        base_repo_dir=base_repo_dir,
        base_commit=base_commit,
        patch_text=patch_text,
        patch_digest=patch_digest,
        reviewed_tree=reviewed_tree,
        reviewed_series_digest=reviewed_series_digest,
        w01_replay=w01_replay,
        ut_command=ut_command,
    )
    w01_ok = bool(
        patch_res["ok"]
        and w01_replay.get("ok")
        and syntax_res["status"] == "passed"
        and tree_res["status"] == "passed"
        and compile_res["status"] == "passed"
        and ut_res["status"] in ("passed", "not_run")
    )
    unverified_items: list[dict[str, Any]] = [
        {
            "step": "target_toolchain_compile",
            "status": "not_run",
            "reason": "host_c_syntax_and_tree_gate executed without target cross-compilation toolchain",
        }
    ]
    if ut_res["status"] != "passed":
        unverified_items.append(
            {
                "step": ut_res["name"],
                "status": ut_res["status"],
                "reason": ut_res.get("reason") or ut_res.get("recovery_condition") or "project unit tests failed",
            }
        )

    w01_payload = {
        "workflow": "W01",
        "change_id": change_id,
        "base_commit": base_commit,
        "patch_digest": patch_digest,
        "reviewed_tree": reviewed_tree,
        "series_digest": reviewed_series_digest,
        "overall_status": "passed" if w01_ok else "failed",
        "patch_validation": patch_res,
        "replay_verification": w01_replay,
        "syntax_verification": syntax_res,
        "tree_verification": tree_res,
        "compile_verification": compile_res,
        "ut_verification": ut_res,
        "unverified_items": unverified_items,
    }
    if not w01_ok:
        invalidated_stages = invalidate_delivery("W01 verification failed", "W02_code_review", "W03_recheck")
    ctx.record_stage(
        "W01_dev",
        status=w01_payload["overall_status"],
        receipt=w01_payload,
    )
    stage_receipts["W01"] = {
        "status": w01_payload["overall_status"],
        "patch_digest": patch_digest,
        "reviewed_tree": reviewed_tree,
        "series_digest": reviewed_series_digest,
        "syntax_status": syntax_res["status"],
        "tree_status": tree_res["status"],
        "compile_status": compile_res["status"],
        "ut_status": ut_res["status"],
    }

    if not w01_ok:
        return {
            "ok": False,
            "change_id": change_id,
            "overall_status": "blocked_w01_verification_failed",
            "active_patch_digest": patch_digest,
            "reviewed_tree": reviewed_tree,
            "invalidated_stages": invalidated_stages,
            "stale_blockers": [],
            "unverified_items": unverified_items,
            "stages": stage_receipts,
            "W05_executed": False,
        }

    # Stage 3: W02 Code Review (+ optional on-demand W03 independent recheck in isolated session)
    w02_test_receipts: dict[str, dict[str, Any]] = {"compile": compile_res["receipt"]}
    w02_invoked_by = "W01"
    if ut_res["status"] == "passed" and isinstance(ut_res.get("receipt"), dict):
        w02_test_receipts["test"] = ut_res["receipt"]
    else:
        # Preview linkage with no discovered project unit tests (`ut_status == "not_run"`):
        # never fabricate a passing UT receipt for W02; transparently record unverified UT.
        w02_invoked_by = "W01_preview"
        if isinstance(ut_res.get("receipt"), dict):
            w02_test_receipts["test"] = ut_res["receipt"]

    w02_report = review_change(
        change_id=change_id,
        source_commit=base_commit,
        patch_text=patch_text,
        test_receipts=w02_test_receipts,
        invoked_by=w02_invoked_by,
        recheck_requested=recheck_requested,
        recheck_runner=run_isolated_recheck_process if recheck_requested else None,
        recheck_session_id=f"w03-isolated-{change_id}" if recheck_requested else None,
        reviewer_session_id=f"w02-primary-{change_id}",
    )
    w02_meta = dict(w02_report.get("metadata") or {})
    w02_meta["reviewed_tree"] = reviewed_tree
    w02_meta["series_digest"] = reviewed_series_digest
    w02_meta["w01_ut_status"] = ut_res["status"]
    w02_report["metadata"] = w02_meta
    w02_rep_status = w02_report.get("status", "failed")
    w02_stage_status = "passed" if w02_rep_status in ("passed", "incomplete") else "failed"
    if w02_stage_status == "failed":
        invalidated_stages = invalidate_delivery("W02 review failed", "W03_recheck")
    ctx.record_stage(
        "W02_code_review",
        status=w02_stage_status,
        receipt=w02_report,
    )
    stage_receipts["W02"] = {
        "status": w02_rep_status,
        "patch_digest": patch_digest,
        "reviewed_tree": reviewed_tree,
        "series_digest": reviewed_series_digest,
        "recheck_executed": False,
    }

    if w02_stage_status == "failed":
        return {
            "ok": False,
            "change_id": change_id,
            "overall_status": "blocked_w02_review_failed",
            "active_patch_digest": patch_digest,
            "reviewed_tree": reviewed_tree,
            "invalidated_stages": invalidated_stages,
            "stale_blockers": [],
            "unverified_items": unverified_items,
            "stages": stage_receipts,
            "W05_executed": False,
        }

    if recheck_requested:
        stage_receipts["W02"]["recheck_executed"] = True
        recheck_findings = w02_report.get("findings") or [{
            "id": "F-LINK-1",
            "severity": "info",
            "file": "driver.c",
            "line": 1,
            "summary": "Verify patch preserves interface invariants",
            "evidence_ids": ["ev-link-1"],
        }]
        reviewer_sid = f"w02-primary-{change_id}"
        recheck_sid = f"w03-isolated-{change_id}"
        w03_report = run_isolated_recheck_process(
            change_id=change_id,
            source_commit=base_commit,
            patch_text=patch_text,
            findings=recheck_findings,
            reviewer_session_id=reviewer_sid,
            recheck_session_id=recheck_sid,
            evidence_materials=recheck_materials or {
                "F-LINK-1": {"decisive_verdict": "support", "rationale": "verified on current patch digest"}
            },
        )
        receipt = w03_report.get("session_receipt") or {}
        worker_pid = receipt.get("worker_pid")
        receipt_ok = bool(
            w03_report.get("independent_session") is True
            and w03_report.get("session_receipt_verified") is True
            and isinstance(worker_pid, int)
            and worker_pid > 0
            and worker_pid != os.getpid()
            and receipt.get("read_materials_sha256", {}).get("candidate.patch") == patch_digest
        )
        raw_read_materials = dict(receipt.get("read_materials_sha256") or {})
        w03_target_version = f"tree-{reviewed_tree[:8]}" if reviewed_tree else base_commit
        w03_tree_or_patch = reviewed_tree or patch_digest
        w03_runner_binding = _compute_w03_runner_binding_sha256(
            subject_id=change_id,
            challenge=base_commit,
            recheck_session_id=str(receipt.get("recheck_session_id") or recheck_sid),
            excluded_session_id=str(receipt.get("excluded_reviewer_session_id") or reviewer_sid),
            target_version=w03_target_version,
            tree_or_patch_sha256=w03_tree_or_patch,
            read_files_sha256=raw_read_materials,
        )
        w03_report["session_receipt"] = {
            **receipt,
            "receipt_format": "ubbot-w03-session-receipt-v1",
            "recheck_session_id": receipt.get("recheck_session_id", recheck_sid),
            "subject_id": change_id,
            "bound_change_id": receipt.get("bound_change_id", change_id),
            "excluded_session_id": receipt.get("excluded_reviewer_session_id", reviewer_sid),
            "excluded_reviewer_session_id": receipt.get("excluded_reviewer_session_id", reviewer_sid),
            "target_version": w03_target_version,
            "source_commit": base_commit,
            "tree_or_patch_sha256": w03_tree_or_patch,
            "patch_sha256": patch_digest,
            "read_files_sha256": dict(raw_read_materials),
            "read_materials_sha256": dict(raw_read_materials),
            "runner_binding_sha256": w03_runner_binding,
        }
        w03_report["reviewed_tree"] = reviewed_tree
        w03_report["series_digest"] = reviewed_series_digest
        w03_report["session_verification_level"] = "isolated_subprocess_receipt_verified" if receipt_ok else "unverified"
        w03_ok = (
            w03_report.get("execution_mode") == "independent_recheck"
            and receipt_ok
            and bool(w03_report.get("verdicts"))
            and all(v.get("evidence_complete") for v in w03_report["verdicts"])
        )
        w03_rep_status = "passed" if w03_ok else "failed"
        if not w03_ok:
            invalidated_stages = invalidate_delivery("W03 recheck failed")
        ctx.record_stage(
            "W03_recheck",
            status=w03_rep_status,
            receipt=w03_report,
        )
        stage_receipts["W03"] = {
            "status": w03_rep_status,
            "patch_digest": patch_digest,
            "reviewed_tree": reviewed_tree,
            "series_digest": reviewed_series_digest,
            "session_receipt_verified": receipt_ok,
        }
        if not w03_ok:
            return {
                "ok": False,
                "change_id": change_id,
                "overall_status": "blocked_w03_recheck_failed",
                "active_patch_digest": patch_digest,
                "reviewed_tree": reviewed_tree,
                "invalidated_stages": invalidated_stages,
                "stale_blockers": [],
                "unverified_items": unverified_items,
                "stages": stage_receipts,
                "W05_executed": False,
            }

    # Mid-flight patch mutation triggers ExecutionContext's automatic stale invalidation!
    active_patch_digest = patch_digest
    if mutate_patch_after_review is not None:
        active_patch_digest = compute_patch_digest(mutate_patch_after_review)
        ctx.init_or_load(
            workflow_id="linkage-W04-W01-W02-W03-W05",
            repo_commits={upstream_repo: base_commit},
            patch_digest=active_patch_digest,
            verification_config=verification_config,
        )

    latest_ctx = ctx.load()
    stages = latest_ctx.get("stages", {})
    invalidated_stages = [k for k, v in stages.items() if v.get("status") == "stale"]
    stale_blockers = [
        k for k in (("W02_code_review", "W03_recheck") if recheck_requested else ("W02_code_review",))
        if stages.get(k, {}).get("status") == "stale"
    ]
    if stale_blockers:
        return {
            "ok": False,
            "change_id": change_id,
            "overall_status": "blocked_stale_receipts",
            "active_patch_digest": active_patch_digest,
            "reviewed_tree": reviewed_tree,
            "invalidated_stages": invalidated_stages,
            "stale_blockers": stale_blockers,
            "unverified_items": unverified_items,
            "stages": stage_receipts,
            "W05_executed": False,
        }

    # Pre-W05 delivery-to-review binding check (including per-step syntax check on every split patch!)
    if not series_errors and allow_tree_equivalent_split is True:
        series_errors = split_attribution_errors(reviewed_attribution(patch_text), series_for_delivery)
    if series_errors:
        invalidated_stages = invalidate_delivery("delivery metadata rejected")
        return {
            "ok": False, "change_id": change_id, "overall_status": "blocked_delivery_metadata",
            "active_patch_digest": active_patch_digest, "reviewed_tree": reviewed_tree,
            "delivery_replay_error": "; ".join(series_errors), "invalidated_stages": invalidated_stages,
            "stale_blockers": stale_blockers, "unverified_items": unverified_items,
            "stages": stage_receipts, "W05_executed": False,
        }
    delivery_patches = [x["patch_text"] for x in series_for_delivery]
    delivery_series_digest = compute_series_digest(base_commit, delivery_patches)
    delivery_replay = replay_series_in_isolated_repo(base_repo_dir, base_commit, delivery_patches)
    tree_matches = (
        bool(delivery_replay.get("ok"))
        and reviewed_tree is not None
        and delivery_replay.get("final_tree") == reviewed_tree
    )
    series_matches = delivery_series_digest == reviewed_series_digest
    if not (tree_matches and (series_matches or allow_tree_equivalent_split)):
        # The rejected series is already bound. Replacing the reviewed patch
        # digest here would create two more attempts on every identical retry.
        mismatch_invalidated = invalidate_delivery(
            "delivery replay does not match review", "W01_dev", "W02_code_review", "W03_recheck",
        )
        mismatch_blockers = [
            k for k in (("W01_dev", "W02_code_review", "W03_recheck") if recheck_requested else ("W01_dev", "W02_code_review"))
            if k in mismatch_invalidated
        ]
        block_reason = (
            "blocked_delivery_step_syntax_failed"
            if (not delivery_replay.get("ok") and delivery_replay.get("syntax_errors"))
            else "blocked_unreviewed_delivery_mismatch"
        )
        return {
            "ok": False,
            "change_id": change_id,
            "overall_status": block_reason,
            "active_patch_digest": delivery_series_digest,
            "reviewed_tree": reviewed_tree,
            "delivery_tree": delivery_replay.get("final_tree"),
            "delivery_replay_error": delivery_replay.get("error"),
            "failed_step": delivery_replay.get("failed_step"),
            "invalidated_stages": mismatch_invalidated,
            "stale_blockers": mismatch_blockers,
            "unverified_items": unverified_items,
            "stages": stage_receipts,
            "W05_executed": False,
        }

    # Stage 4: W05 Community delivery preview (strictly local, zero remote push)
    w05_report = build_delivery_preview(
        change_id=change_id,
        base_repo_dir=base_repo_dir,
        base_commit=base_commit,
        series=series_for_delivery,
        source_repo=source_repo,
        source_branch=source_branch,
        upstream_repo=upstream_repo,
        target_branch=target_branch,
        pr_title=pr_title,
        pr_purpose=pr_purpose,
        compile_receipt=compile_res["receipt"],
        expected_reviewed_tree=reviewed_tree,
        expected_series_digest=reviewed_series_digest,
        expected_patch_digest=patch_digest,
        allow_tree_equivalent_split=allow_tree_equivalent_split,
    )
    w05_rep_status = w05_report.get("status", "failed")
    if w05_rep_status != "passed":
        invalidate_delivery("delivery preview failed")
    ctx.record_stage(
        "W05_delivery",
        status=w05_rep_status,
        receipt=w05_report,
    )
    w05_recorded_patch_digest = (
        compute_patch_digest(delivery_patches[0])
        if len(delivery_patches) == 1
        else delivery_series_digest
    )
    stage_receipts["W05"] = {
        "status": w05_rep_status,
        "patch_digest": w05_recorded_patch_digest,
        "series_digest": delivery_series_digest,
        "final_tree": delivery_replay["final_tree"],
    }

    overall_ok = (
        w01_ok
        and w04_rep_status in ("passed", "incomplete")
        and w02_rep_status in ("passed", "incomplete")
        and (not recheck_requested or stage_receipts["W03"]["status"] == "passed")
        and w05_rep_status == "passed"
    )
    return {
        "ok": overall_ok,
        "change_id": change_id,
        "overall_status": "passed" if overall_ok else "failed",
        "active_patch_digest": active_patch_digest,
        "reviewed_tree": reviewed_tree,
        "delivery_tree": delivery_replay["final_tree"],
        "series_digest": delivery_series_digest,
        "invalidated_stages": invalidated_stages,
        "stale_blockers": [],
        "unverified_items": unverified_items,
        "stages": stage_receipts,
        "W05_executed": True,
    }
