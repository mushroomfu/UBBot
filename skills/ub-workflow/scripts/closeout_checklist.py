#!/usr/bin/env python3
"""Closeout readiness: strict execution receipts bound to current inputs.

Every required verification entry is checked independently, even when entries
share a catalog display artifact. Only an entry explicitly declaring deferred
may be not_applicable; all other required entries need PASS/exit_code=0.
Versioned receipts bind ordered patch SHA256, source HEAD, workflow/run/attempt,
module profile and catalog contract. Markdown is a strict display layer; mtime
is an additional stale diagnostic, never sufficient evidence.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml
from verification_contract import validate, markdown_status, artifact_path, REPORTS
from red_gate import require_red, requires_red

BUNDLE_ROOT = Path(__file__).resolve().parents[3]

# Canonical status enum (agents/ub-leader.md is the normative definition).
PASSED = "passed"
FAILED = "failed"
DEFERRED = "deferred"
NOT_APPLICABLE = "not_applicable"
BLOCKING = (FAILED, DEFERRED)

REDUCED_LEVELS = ("build-only", "deferred")


class ProfileError(Exception):
    """Profile/catalog loading or consistency failure."""


# ── profile & catalog loading ─────────────────────────────

def load_catalog_artifact_files() -> dict:
    catalog_path = BUNDLE_ROOT / "references" / "_shared" / "catalog.yaml"
    try:
        catalog = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ProfileError(f"cannot read catalog {catalog_path}: {exc}") from exc
    if not isinstance(catalog, dict):
        raise ProfileError("catalog must be a mapping")
    files = catalog.get("artifact_files")
    if not isinstance(files, dict) or not files:
        raise ProfileError(
            f"catalog {catalog_path} has no artifact_files mapping "
            "(artifact id -> filename truth source)")
    return files


def load_profile(module: str) -> dict:
    manifest_path = BUNDLE_ROOT / "references" / module / "_manifest.yaml"
    if not manifest_path.is_file():
        raise ProfileError(
            f"unknown module profile: {module!r} ({manifest_path} missing); "
            "exemptions must come from the current profile manifest")
    try:
        manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ProfileError(f"cannot read manifest {manifest_path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ProfileError(f"manifest {manifest_path} is not a mapping")
    return manifest


def derive_obligations(manifest: dict) -> dict:
    """Derive verification obligations from the current profile manifest.

    - required_artifacts: artifact ids expected by required verification entries
    - required_entries: independent entry identities and explicit levels
    - reduced_levels: verification levels explicitly declared by the profile
    - test_report_required: fail-closed default; exempt ONLY when the profile
      explicitly declares a reduced level AND no required entry expects
      test_report
    """
    entries = manifest.get("verification") or []
    if not isinstance(entries, list):
        raise ProfileError("manifest verification must be a list")
    required_artifacts: set = set()
    reduced_levels: set = set()
    entry_summary = []
    required_entries = []
    seen_ids = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ProfileError("manifest verification entry must be a mapping")
        entry_id = entry.get('id')
        if not isinstance(entry_id, str) or not entry_id or entry_id in seen_ids:
            raise ProfileError("verification ids must be unique nonempty strings")
        seen_ids.add(entry_id)
        if entry.get('required'):
            required_entries.append(entry)
        level = str(entry.get("verification_level") or "").strip().lower()
        artifacts = entry.get("expected_artifacts") or []
        entry_summary.append(f"{entry.get('id', '?')}({level or 'full'})")
        if level in REDUCED_LEVELS:
            reduced_levels.add(level)
        if entry.get("required"):
            for artifact_id in artifacts:
                required_artifacts.add(str(artifact_id))
    test_report_required = (
        "test_report" in required_artifacts or not reduced_levels
    )
    return {
        "required_entries": required_entries,
        "module": manifest.get("module"),
        "required_artifacts": required_artifacts,
        "reduced_levels": reduced_levels,
        "test_report_required": test_report_required,
        "pre_dev_required": requires_red(manifest),
        "entry_summary": entry_summary,
    }


# ── primitives ────────────────────────────────────────────

def _check_file(path: Path) -> tuple[str, str]:
    if not path.is_file():
        return FAILED, "missing"
    if path.stat().st_size == 0:
        return FAILED, "empty"
    return PASSED, "ok"


def _check_dir_nonempty(path: Path) -> tuple[str, str]:
    if not path.is_dir():
        return FAILED, "missing dir"
    if not any(path.rglob("*")):
        return FAILED, "empty dir"
    return PASSED, "ok"


def _check_glob(path: Path, pattern: str) -> tuple[str, str]:
    matches = list(path.glob(pattern))
    if not matches:
        return FAILED, f"no match: {pattern}"
    if all(m.is_file() and m.stat().st_size == 0 for m in matches if m.is_file()):
        return FAILED, f"all empty: {pattern}"
    return PASSED, f"{len(matches)} match(s)"


def _check_ndjson(path: Path) -> tuple[str, str]:
    status, why = _check_file(path)
    if status != PASSED:
        return status, why
    try:
        with path.open(encoding="utf-8") as handle:
            count = 0
            for line in handle:
                if line.strip():
                    json.loads(line)
                    count += 1
        if count == 0:
            return FAILED, "no events"
        return PASSED, f"{count} events"
    except (OSError, ValueError) as exc:
        return FAILED, f"parse error: {exc}"


def _latest_patch_mtime(workspace: Path):
    patches = list((workspace / "patch").glob("*.patch"))
    mtimes = [p.stat().st_mtime for p in patches if p.is_file()]
    return max(mtimes) if mtimes else None


def _freshness(path: Path, latest_patch_mtime) -> tuple[bool, str]:
    """Additional conservative timestamp diagnostic; receipts bind content."""
    if latest_patch_mtime is None or not path.is_file():
        return True, ""
    if path.stat().st_mtime < latest_patch_mtime:
        return False, (
            "STALE: report is older than the newest patch/*.patch - "
            "compile-fix patch changes invalidate earlier pre-checks; "
            "re-run the affected verification (WF-11)"
        )
    return True, ""


# ── verification-report check (schema + status + freshness) ──

def _check_verification_report(workspace: Path, artifact_id: str, filename: str,
                               obligations: dict, latest_patch_mtime,
                               exempt_reason: str | None = None):
    path = artifact_path(workspace, artifact_id, BUNDLE_ROOT)
    if not path.is_file():
        if exempt_reason is not None:
            return NOT_APPLICABLE, exempt_reason
        return FAILED, "missing"
    if path.stat().st_size == 0:
        return FAILED, "empty"

    try:
        markdown_status(path, artifact_id)
    except ValueError as exc:
        return FAILED, str(exc)
    entries = [e for e in obligations["required_entries"] if artifact_id in (e.get("expected_artifacts") or [])]
    if not entries:
        entries = [{"id": artifact_id}]
    outcomes = []
    try:
        for entry in entries:
            result = validate(workspace, obligations["module"], artifact_id, entry["id"], BUNDLE_ROOT)
            status = result["status"]
            if status == "DEFERRED" and entry.get("verification_level") == "deferred":
                outcomes.append(NOT_APPLICABLE)
            elif status == "DEFERRED":
                return DEFERRED, "Status: DEFERRED without profile-declared deferral: " + entry["id"]
            elif status != "PASS":
                return FAILED, "Status: " + status + " execution did not succeed: " + entry["id"]
            else:
                outcomes.append(PASSED)
    except (OSError, ValueError, KeyError) as exc:
        return FAILED, "result schema/binding invalid: " + str(exc)
    fresh, why = _freshness(path, latest_patch_mtime)
    if not fresh:
        return FAILED, why
    if all(x == NOT_APPLICABLE for x in outcomes):
        return NOT_APPLICABLE, "profile-declared per-entry deferral; deferred never counts as passed"
    return PASSED, "Status: PASS, every required entry bound to current patch version"


# ── check list ────────────────────────────────────────────

def build_checks(workspace: Path, mode: str, stc: bool, build_only: bool,
                 obligations: dict, files: dict, latest_patch_mtime):
    """Return list of (phase, label, callable -> (status_enum, detail))."""
    checks = []

    def add(phase, label, fn):
        checks.append((phase, label, fn))

    def plain(artifact_id, phase):
        filename = files[artifact_id]

        def fn(artifact_id=artifact_id, filename=filename):
            if artifact_id in REPORTS:
                return _check_verification_report(workspace, artifact_id, filename, obligations, latest_patch_mtime)
            path = artifact_path(workspace, artifact_id, BUNDLE_ROOT)
            status, detail = _check_file(path)
            return status, detail if status == PASSED else f"{detail}: {filename}"
        add(phase, filename, fn)

    def bound(artifact_id, phase, exempt_reason=None):
        filename = files[artifact_id]
        add(phase, filename,
            lambda aid=artifact_id, fn=filename, ex=exempt_reason:
            _check_verification_report(workspace, aid, fn, obligations,
                                       latest_patch_mtime, exempt_reason=ex))

    plain("requirement_analysis", "requirement")
    plain("detailed_design", "design")
    add("design", "delta spec (delta/**/spec.md)",
        lambda: _check_glob(workspace, "delta/**/spec.md"))
    add("design", "STC run_stc.sh",
        lambda: _check_glob(workspace, "**/run_stc.sh"))
    if obligations["pre_dev_required"]:
        def red():
            try:
                require_red(workspace, obligations["module"], BUNDLE_ROOT)
            except (OSError, ValueError, KeyError) as exc:
                return FAILED, "RED gate blocked: " + str(exc)
            return PASSED, "baseline assertion failures bound to current design/test inputs"
        add("pre-dev", "red-ok", red)
    plain("implementation_notes", "develop")
    add("compile", "patch/*.patch",
        lambda: _check_glob(workspace, "patch/*.patch"))
    plain("patch_report", "compile")
    plain("pre_review_report", "compile")
    bound("compile_report", "compile")

    if obligations["test_report_required"]:
        bound("test_report", "test")
    else:
        exempt_reason = (
            "exempted by current profile manifest (declares verification "
            f"level(s): {', '.join(sorted(obligations['reduced_levels']))}; "
            "no required verification entry expects test_report)"
        )
        bound("test_report", "test", exempt_reason=exempt_reason)

    plain("module_review_report", "review")
    add("knowledge", files["knowledge_events"],
        lambda: _check_ndjson(artifact_path(workspace, "knowledge_events", BUNDLE_ROOT)))
    plain("knowledge_context", "knowledge")

    # --build-only is an assertion validated against the profile, never a
    # bare exemption (WF-11: closeout reads the effective plan).
    if build_only:
        if obligations["test_report_required"]:
            add("profile", "--build-only assertion",
                lambda: (FAILED,
                         "contradicts current profile: a required verification "
                         "entry expects test_report; a bare --build-only flag "
                         "can never exempt a profile obligation"))
        else:
            add("profile", "--build-only assertion",
                lambda: (NOT_APPLICABLE,
                         "consistent with profile but redundant: exemption is "
                         "derived from the manifest, not from this flag"))

    if mode == "full":
        plain("deploy_report", "verify")
        if stc:
            plain("stc_exec_report", "verify")
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Closeout-readiness artifact + result-schema + version-binding "
                    "check for a UB change workspace."
    )
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--module", required=True,
                        help="module id; profile manifest drives obligations/exemptions")
    parser.add_argument("--mode", default="dev", choices=["dev", "full"])
    parser.add_argument("--stc", action="store_true",
                        help="require stc_exec_report.md (full mode)")
    parser.add_argument("--build-only", action="store_true",
                        help="assertion validated against the current profile; "
                             "rejected when the profile requires test_report")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass

    workspace = Path(args.workspace).resolve()
    if not workspace.is_dir():
        print(f"CHECKLIST FAIL: workspace does not exist: {workspace}")
        return 1

    try:
        files = load_catalog_artifact_files()
        manifest = load_profile(args.module)
        obligations = derive_obligations(manifest)
        obligations["module"] = args.module
    except ProfileError as exc:
        print(f"CHECKLIST FAIL: {exc}")
        return 1

    latest_patch_mtime = _latest_patch_mtime(workspace)
    try:
        checks = build_checks(workspace, args.mode, args.stc, args.build_only,
                              obligations, files, latest_patch_mtime)
    except (KeyError, ValueError, TypeError) as exc:
        print(f"CHECKLIST FAIL: invalid catalog/check configuration: {exc}")
        return 1

    print(f"closeout-readiness checklist: module={args.module} mode={args.mode} "
          f"workspace={workspace}")
    print(f"profile verification entries: "
          f"{', '.join(obligations['entry_summary']) or '(none)'}")
    print(f"test_report obligation: "
          f"{'required' if obligations['test_report_required'] else 'exempt (profile-declared)'}")
    print(f"{'phase':<12} {'artifact':<32} {'status':<15} detail")
    print("-" * 100)
    blocking = 0
    for phase, label, fn in checks:
        try:
            status, detail = fn()
        except Exception as exc:  # checker must not crash the run
            status, detail = FAILED, f"checker error: {exc}"
        if status in BLOCKING:
            blocking += 1
        print(f"{phase:<12} {label:<32} {status:<15} {detail}")
    print("-" * 100)
    if blocking:
        print(f"CHECKLIST FAIL: {blocking} blocking check(s) "
              f"(failed/deferred - deferred never counts as passed); "
              "do not enter closeout. See closeout-checklist.md for fallback.")
        return 1
    print("CHECKLIST PASS: all required phase artifacts present, result schemas "
          "valid, reports bound to the current patch version; ready for closeout.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
