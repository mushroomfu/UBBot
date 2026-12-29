#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""W02 Generic Code Quality Review Engine (P05 / U19 / §3.5).

Runs strictly read-only on ordinary Git repositories or unified patches without
requiring UB module configs, `logic`, W01 completion, or external knowledge services.
Supports optional UB project rule loading, W01 stage preconditions, and on-demand
delegation to W03 independent recheck when requested.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from engines.delivery_preview import (
    compute_series_digest,
    validate_compile_receipt,
    validate_ut_receipt,
)
from engines.recheck_component import compute_patch_digest
from engines.report_schema import build_report, make_step_record

HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _snapshot_tree_digest(target_dir: Path | None) -> str | None:
    if target_dir is None or not Path(target_dir).is_dir():
        return None
    root = Path(target_dir).resolve()
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if ".git" in p.parts:
            continue
        if p.is_file():
            rel = p.relative_to(root).as_posix()
            h.update(rel.encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()


def parse_unified_diff(patch_text: str) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    old_line = 0
    new_line = 0
    for raw in patch_text.splitlines():
        if raw.startswith("+++ b/"):
            cur = {"path": raw[6:].strip(), "removed": [], "added": []}
            files.append(cur)
        elif raw.startswith("@@ "):
            m = HUNK_HEADER_RE.match(raw)
            if m:
                old_line = int(m.group(1))
                new_line = int(m.group(2))
        elif cur is not None:
            if raw.startswith("-") and not raw.startswith("---"):
                cur["removed"].append({"line": old_line, "text": raw[1:]})
                old_line += 1
            elif raw.startswith("+") and not raw.startswith("+++"):
                cur["added"].append({"line": new_line, "text": raw[1:]})
                new_line += 1
            elif not raw.startswith("\\"):
                old_line += 1
                new_line += 1
    return files


def review_change(
    *,
    change_id: str,
    source_commit: str,
    patch_text: str,
    requirements: dict[str, Any] | None = None,
    target_dir: Path | None = None,
    test_receipts: dict[str, dict[str, Any]] | None = None,
    ub_module: str | None = None,
    ub_references_root: Path | None = None,
    invoked_by: str = "standalone",
    recheck_requested: bool = False,
    recheck_runner: Any = None,
    existing_findings: list[dict[str, Any]] | None = None,
    recheck_session_id: str | None = None,
    recheck_session_receipt: dict[str, Any] | None = None,
    reviewer_session_id: str = "w02-session-primary",
    verified_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute read-only W02 initial review (and optional on-demand W03 recheck)."""
    before_digest = _snapshot_tree_digest(target_dir)
    parsed = parse_unified_diff(patch_text)
    req = requirements or {}
    findings: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []

    # 1. W01 precondition gate (unified strict receipt provenance & kind validation)
    if invoked_by in ("W01", "W01_preview"):
        trec = test_receipts if isinstance(test_receipts, dict) else {}
        expected_patch_digest = compute_patch_digest(patch_text)
        expected_series_digest = compute_series_digest(source_commit, [patch_text])

        comp_raw = trec.get("compile")
        comp_ok, comp_errs, _ = validate_compile_receipt(
            comp_raw,
            expected_base_commit=source_commit,
            expected_target_tree=None,
            require_target_tree_verified=False,
            expected_series_digest=expected_series_digest,
            expected_patch_digest=expected_patch_digest,
            require_patch_digest=True,
            label="w01_compile_receipt",
        )
        compile_tree: str | None = None
        if isinstance(comp_raw, dict) and isinstance(comp_raw.get("target_tree"), str):
            compile_tree = comp_raw["target_tree"].strip()

        if comp_ok and isinstance(comp_raw, dict):
            steps.append(make_step_record("w01_precondition:compile", "passed", receipt=comp_raw))
        else:
            detail = "; ".join(comp_errs) if comp_errs else "missing compile receipt"
            steps.append(make_step_record(
                "w01_precondition:compile",
                "blocked",
                recovery_condition=(
                    "W01 ub-review requires a valid compile_verification receipt bound to "
                    f"(source_commit, patch_digest, series_digest): {detail}"
                ),
            ))

        if invoked_by == "W01_preview" and "test" not in trec:
            steps.append(make_step_record(
                "w01_precondition:test",
                "not_run",
                required=False,
                reason="no project unit tests discovered; pending verification",
            ))
        else:
            ut_raw = trec.get("test")
            ut_state, ut_errs, _ = validate_ut_receipt(
                ut_raw,
                expected_base_commit=source_commit,
                expected_target_tree=compile_tree,
                expected_series_digest=expected_series_digest,
                expected_patch_digest=expected_patch_digest,
                allow_pending_not_discovered=True,
                label="w01_test_receipt",
            )
            if ut_state == "passed" and isinstance(ut_raw, dict):
                steps.append(make_step_record("w01_precondition:test", "passed", receipt=ut_raw))
            elif ut_state == "not_run" and isinstance(ut_raw, dict):
                steps.append(make_step_record(
                    "w01_precondition:test",
                    "not_run",
                    required=False,
                    reason="no project unit tests discovered; pending verification",
                    receipt=ut_raw,
                ))
            else:
                detail = "; ".join(ut_errs) if ut_errs else "missing UT receipt"
                steps.append(make_step_record(
                    "w01_precondition:test",
                    "blocked",
                    recovery_condition=(
                        "W01 ub-review requires a valid ut_verification receipt bound to "
                        f"(source_commit, target_tree, patch_digest, series_digest): {detail}"
                    ),
                ))
    else:
        # Standalone ordinary project: missing build/test is transparently reported as not_run (never blocks initial review!)
        if test_receipts and "test" in test_receipts:
            rec = test_receipts["test"]
            steps.append(make_step_record(
                "external_test_verification",
                "passed" if rec.get("exit_code") == 0 else "failed",
                required=False,
                receipt=rec,
            ))
        else:
            steps.append(make_step_record(
                "external_test_verification",
                "not_run",
                required=False,
                reason="未验证：调用方未提供本轮构建与测试回执（普通项目独立评审不阻塞初评）",
            ))

    # 2. Check preserved public fields / interfaces declared in requirements (§3.5 acceptance pattern)
    preserved_fields = list(req.get("preserve_fields") or [])
    touched_tests = [f["path"] for f in parsed if "test" in f["path"].lower()]

    for fobj in parsed:
        fpath = fobj["path"]
        removed_blob = "\n".join(x["text"] for x in fobj["removed"])
        added_blob = "\n".join(x["text"] for x in fobj["added"])

        for field in preserved_fields:
            quoted_forms = (f'"{field}"', f"'{field}'")
            quoted_removed = any(q in removed_blob for q in quoted_forms)
            if quoted_removed:
                broken = not any(q in added_blob for q in quoted_forms)
            else:
                broken = (field in removed_blob) and (field not in added_blob)
            if broken:
                first_rm = next((x for x in fobj["removed"] if field in x["text"]), {"line": 1, "text": field})
                first_add = next((x for x in fobj["added"]), {"line": first_rm["line"], "text": ""})
                findings.append({
                    "id": f"W02-COMPAT-{len(findings) + 1:03d}",
                    "severity": "high",
                    "category": "public_interface_compatibility",
                    "source_commit": source_commit,
                    "file": fpath,
                    "line": first_add["line"],
                    "evidence": f"Removed required backward-compatible field {field!r} (`{first_rm['text'].strip()}`) without preserving it in replacement (`{first_add['text'].strip()}`).",
                    "impact": f"Existing downstream scripts/consumers reading {field!r} will break.",
                    "suggestion": f"Retain {field!r} alongside any new field name and add compatibility regression coverage.",
                })
                if not touched_tests:
                    findings.append({
                        "id": f"W02-TEST-{len(findings) + 1:03d}",
                        "severity": "medium",
                        "category": "test_coverage",
                        "source_commit": source_commit,
                        "file": fpath,
                        "line": first_add["line"],
                        "evidence": f"Interface change in {fpath} modified output schema without adding or updating any test file.",
                        "impact": "Backward-compatibility regressions are undetected in automated test runs.",
                        "suggestion": f"Add a regression test asserting {field!r} remains present.",
                    })

        # Also check accidental hardcoded internal markers or unsafe patterns in generic review
        for added in fobj["added"]:
            if "TODO_DO_NOT_MERGE" in added["text"] or "FIXME_BREAKING" in added["text"]:
                findings.append({
                    "id": f"W02-MAINT-{len(findings) + 1:03d}",
                    "severity": "medium",
                    "category": "maintainability",
                    "source_commit": source_commit,
                    "file": fpath,
                    "line": added["line"],
                    "evidence": f"Marker found in added line: {added['text'].strip()}",
                    "impact": "Unfinished marker should not ship to target branch.",
                    "suggestion": "Resolve the marker before merge.",
                })

    # 3. Optional UB project module rules loading (never required for ordinary projects)
    ub_rules_loaded: list[str] = []
    if ub_module and ub_references_root:
        manifest = Path(ub_references_root) / ub_module / "_manifest.yaml"
        if manifest.is_file():
            ub_rules_loaded.append(str(manifest))

    # 4. Read-only guarantee check
    after_digest = _snapshot_tree_digest(target_dir)
    read_only_ok = before_digest == after_digest
    steps.append(make_step_record(
        "code_review:initial",
        "passed" if read_only_ok else "failed",
        required=True,
        receipt={
            "command": "ubbot.engines.code_review.review_change",
            "exit_code": 0 if read_only_ok else 1,
            "env_summary": {
                "read_only_verified": read_only_ok,
                "invoked_by": invoked_by,
                "ub_module": ub_module,
                "ub_rules_loaded": ub_rules_loaded,
                "files_reviewed": len(parsed),
            },
        },
    ))

    # 5. Optional on-demand W03 recheck (never blocks W02 initial review if unavailable!)
    recheck_output = None
    if recheck_requested:
        target_findings = existing_findings if existing_findings is not None else findings
        if recheck_runner is None:
            steps.append(make_step_record(
                "code_review:on_demand_recheck",
                "not_run",
                required=False,
                reason="W03 独立复核组件未安装或不可用；W02 初评结果保持有效",
            ))
        else:
            recheck_kwargs: dict[str, Any] = {
                "change_id": change_id,
                "source_commit": source_commit,
                "patch_text": patch_text,
                "findings": target_findings,
                "reviewer_session_id": reviewer_session_id,
                "recheck_session_id": recheck_session_id,
            }
            if recheck_session_receipt is not None:
                recheck_kwargs["session_receipt"] = recheck_session_receipt
            recheck_output = recheck_runner(**recheck_kwargs)
            steps.append(make_step_record(
                "code_review:on_demand_recheck",
                "passed",
                required=False,
                receipt={
                    "command": "ubbot.engines.recheck_component.run_recheck",
                    "exit_code": 0,
                    "env_summary": {
                        "mode": recheck_output.get("execution_mode"),
                        "independent_session": recheck_output.get("independent_session"),
                    },
                },
            ))

    extra = {}
    if verified_payload is not None:
        from engines.verified.service import execute, problem

        request = verified_payload.get("request") if isinstance(verified_payload, dict) else None
        basis = {"commit": source_commit, "patch_sha256": compute_patch_digest(patch_text)}
        on_demand = isinstance(request, dict) and request.get("operation") in ("recheck", "observations")
        if on_demand and not recheck_requested:
            report = problem("code-review", "independent recheck must be requested")
        elif (not isinstance(request, dict) or request.get("subject") != change_id
              or request.get("basis") != basis):
            report = problem("code-review", "change, source or patch mismatch", stale=True)
        else:
            report = execute("code-review", verified_payload)
        # Quantitative evidence is separate from the independent reviewer session.
        # Optional recheck never changes the validity of the initial static review.
        extra["verified_facts"] = report
        steps.extend({**step, "required": not on_demand} for step in report["steps"])

    repo_key = f"ub:{ub_module}" if ub_module else "project"
    return build_report(
        workflow_id="code-review",
        assessment_id="W02",
        change_id=change_id,
        repo_commits={repo_key: source_commit},
        steps=steps,
        findings=findings,
        metadata={
            "read_only": True,
            "invoked_by": invoked_by,
            "ub_rules_loaded": ub_rules_loaded,
            "recheck_requested": recheck_requested,
            "recheck_result": recheck_output,
            **extra,
        },
    )
