#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""UBBot Machine-Readable Report Schema & Validator (P02 / U06 / U22).

Implements section 6.3 verification state semantics:
- passed / failed: requires real execution receipt (command, exit_code, env_summary, artifact)
- blocked: missing prerequisite (permission, dep, source revision, baseline, or hardware) with recovery_condition
- not_run: step did not execute (e.g. built but tests not run), with explicit reason
- not_applicable: grounded in module contract or task scope
- stale: upstream input (repo commit, patch digest, or config) changed since receipt creation
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

REPORT_FORMAT = "ubbot-report-v1"
ALLOWED_STATUSES = frozenset({"passed", "failed", "blocked", "not_run", "not_applicable", "stale"})
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_step_record(
    name: str,
    status: str,
    *,
    required: bool = True,
    receipt: dict[str, Any] | None = None,
    reason: str = "",
    recovery_condition: str = "",
    contract_ref: str = "",
    input_digest: str = "",
) -> dict[str, Any]:
    if status not in ALLOWED_STATUSES:
        raise ValueError(f"unsupported verification status: {status!r}")
    if status in {"passed", "failed"}:
        if not receipt or not isinstance(receipt, dict):
            raise ValueError(f"step {name!r} with status={status!r} requires a real execution receipt")
        for req_key in ("command", "exit_code", "env_summary"):
            if req_key not in receipt:
                raise ValueError(f"step {name!r} receipt missing {req_key!r}")
    if status == "blocked" and not recovery_condition.strip():
        raise ValueError(f"step {name!r} with status='blocked' must state recovery_condition")
    if status == "not_run" and not reason.strip():
        raise ValueError(f"step {name!r} with status='not_run' must state reason")
    if status == "not_applicable" and not contract_ref.strip():
        raise ValueError(f"step {name!r} with status='not_applicable' must cite contract_ref")
    return {
        "name": name,
        "status": status,
        "required": bool(required),
        "receipt": receipt,
        "reason": reason,
        "recovery_condition": recovery_condition,
        "contract_ref": contract_ref,
        "input_digest": input_digest,
    }


def compute_overall_status(steps: list[dict[str, Any]]) -> str:
    """Derive task overall status strictly from required steps without inflating unverified states."""
    if not steps:
        return "not_run"
    req_steps = [s for s in steps if s.get("required", True)]
    if not req_steps:
        return "not_applicable"
    statuses = {s["status"] for s in req_steps}
    if "failed" in statuses:
        return "failed"
    if "stale" in statuses:
        return "stale"
    if "blocked" in statuses:
        return "blocked"
    if "not_run" in statuses:
        return "not_run"
    if statuses <= {"passed", "not_applicable"} and "passed" in statuses:
        return "passed"
    return "not_applicable"


def build_report(
    *,
    workflow_id: str,
    assessment_id: str,
    change_id: str,
    repo_commits: dict[str, str],
    steps: list[dict[str, Any]],
    findings: list[dict[str, Any]] | None = None,
    license_audit: list[dict[str, Any]] | None = None,
    metadata: dict[str, Any] | None = None,
    status_override: str | None = None,
) -> dict[str, Any]:
    unverified = [
        {"step": s["name"], "status": s["status"], "reason": s.get("reason") or s.get("recovery_condition") or "stale"}
        for s in steps
        if s["status"] in {"blocked", "not_run", "stale"}
    ]
    overall = status_override if status_override is not None else compute_overall_status(steps)
    report = {
        "format": REPORT_FORMAT,
        "workflow_id": workflow_id,
        "assessment_id": assessment_id,
        "change_id": change_id,
        "status": overall,
        "repo_commits": dict(repo_commits),
        "steps": steps,
        "findings": list(findings or []),
        "unverified_items": unverified,
        "license_audit": list(license_audit or []),
        "metadata": dict(metadata or {}),
        "generated_at": utc_now_iso(),
    }
    errors = validate_report(report)
    if errors:
        raise ValueError("Invalid UBBot report: " + "; ".join(errors))
    return report


def validate_report(report: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not isinstance(report, dict):
        return ["report must be a JSON object"]
    if report.get("format") != REPORT_FORMAT:
        errors.append(f"format must be {REPORT_FORMAT!r}")
    for key in ("workflow_id", "assessment_id", "change_id", "status", "repo_commits", "steps", "findings", "unverified_items", "generated_at"):
        if key not in report:
            errors.append(f"missing required field: {key}")
    status = report.get("status")
    if status not in ALLOWED_STATUSES:
        errors.append(f"invalid overall status: {status!r}")
    commits = report.get("repo_commits")
    if not isinstance(commits, dict):
        errors.append("repo_commits must be a dict")
    else:
        for repo, sha in commits.items():
            if sha is not None and not (isinstance(sha, str) and SHA40_RE.fullmatch(sha)):
                errors.append(f"repo_commits[{repo!r}] must be a 40-char lowercase hex SHA or null")
    steps = report.get("steps")
    if not isinstance(steps, list):
        errors.append("steps must be a list")
    else:
        for idx, s in enumerate(steps):
            st = s.get("status")
            if st not in ALLOWED_STATUSES:
                errors.append(f"steps[{idx}] invalid status: {st!r}")
            elif st in {"passed", "failed"}:
                rec = s.get("receipt")
                if not isinstance(rec, dict) or "command" not in rec or "exit_code" not in rec:
                    errors.append(f"steps[{idx}] ({s.get('name')}) claims {st} without execution receipt")
                if st == "passed" and isinstance(rec, dict) and rec.get("exit_code") != 0:
                    errors.append(f"steps[{idx}] ({s.get('name')}) claims passed with non-zero exit_code")
            elif st == "blocked" and not s.get("recovery_condition"):
                errors.append(f"steps[{idx}] blocked without recovery_condition")
            elif st == "not_run" and not s.get("reason"):
                errors.append(f"steps[{idx}] not_run without reason")
        # Crucial anti-inflation guard: overall status cannot be 'passed' if any required step is not passed/not_applicable
        if status == "passed":
            bad_req = [
                s.get("name") for s in steps
                if s.get("required", True) and s.get("status") not in {"passed", "not_applicable"}
            ]
            if bad_req:
                errors.append(f"overall status 'passed' contradicts incomplete/unverified required steps: {bad_req}")
    return errors
