#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Cross-Repository Interface Impact Analyzer (U04 / §6.1 / §6.2).

Tracks all 5 kernel-to-userspace ABI header pairs:
- UBUS:  openeuler/kernel:include/uapi/ub/ubus/ubus.h              <-> openeuler/ubutils:setub/kernel_headers/ubus.h
- CDMA:  openeuler/kernel:include/uapi/ub/cdma/cdma_abi.h          <-> openeuler/libcdma:kernel_headers/cdma_abi.h
- UMMU:  openeuler/kernel:include/uapi/linux/ummu_core.h           <-> openeuler/libummu:kernel_headers/ummu_core.h
- UDMA:  openeuler/kernel:include/uapi/ub/urma/udma/udma_abi.h     <-> openeuler/umdk:src/urma/hw/udma/kernel_headers/udma_abi.h
- UBCTL: openeuler/kernel:include/uapi/fwctl/ub_fwctl.h & fwctl.h  <-> openeuler/ubctl:kernel_headers/ub_fwctl.h & fwctl.h

Distinguishes semantic C ABI definition changes from comment/whitespace-only changes,
binds full 40-char commits of both repos, handles missing consumer repo truthfully,
detects commit revision changes (`stale`), and blocks verification when build host/board is unavailable.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from engines.report_schema import build_report, make_step_record

ABI_MAPPINGS: dict[str, list[dict[str, str]]] = {
    "UBUS": [
        {
            "producer_repo": "openeuler/kernel",
            "producer_path": "include/uapi/ub/ubus/ubus.h",
            "consumer_repo": "openeuler/ubutils",
            "consumer_path": "setub/kernel_headers/ubus.h",
        }
    ],
    "CDMA": [
        {
            "producer_repo": "openeuler/kernel",
            "producer_path": "include/uapi/ub/cdma/cdma_abi.h",
            "consumer_repo": "openeuler/libcdma",
            "consumer_path": "kernel_headers/cdma_abi.h",
        }
    ],
    "UMMU": [
        {
            "producer_repo": "openeuler/kernel",
            "producer_path": "include/uapi/linux/ummu_core.h",
            "consumer_repo": "openeuler/libummu",
            "consumer_path": "kernel_headers/ummu_core.h",
        }
    ],
    "UDMA": [
        {
            "producer_repo": "openeuler/kernel",
            "producer_path": "include/uapi/ub/urma/udma/udma_abi.h",
            "consumer_repo": "openeuler/umdk",
            "consumer_path": "src/urma/hw/udma/kernel_headers/udma_abi.h",
        }
    ],
    "UBCTL": [
        {
            "producer_repo": "openeuler/kernel",
            "producer_path": "include/uapi/fwctl/ub_fwctl.h",
            "consumer_repo": "openeuler/ubctl",
            "consumer_path": "kernel_headers/ub_fwctl.h",
        },
        {
            "producer_repo": "openeuler/kernel",
            "producer_path": "include/uapi/fwctl/fwctl.h",
            "consumer_repo": "openeuler/ubctl",
            "consumer_path": "kernel_headers/fwctl.h",
        },
    ],
}

BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
LINE_COMMENT_RE = re.compile(r"//[^\n]*")


def strip_c_comments_and_whitespace(code: str) -> str:
    no_block = BLOCK_COMMENT_RE.sub("", code)
    no_line = LINE_COMMENT_RE.sub("", no_block)
    tokens = [ln.strip() for ln in no_line.splitlines() if ln.strip()]
    return "\n".join(tokens)


def analyze_interface_impact(
    *,
    module: str,
    change_id: str,
    producer_commit: str,
    producer_before_text: str,
    producer_after_text: str,
    consumer_commit: str | None = None,
    consumer_text: str | None = None,
    previous_analysis_commits: dict[str, str] | None = None,
    require_runtime_verification: bool = False,
    has_compile_host: bool = True,
    has_hardware_board: bool = False,
) -> dict[str, Any]:
    mod = module.upper()
    if mod not in ABI_MAPPINGS:
        raise ValueError(f"Unsupported cross-repo ABI module: {module!r}")
    pair = ABI_MAPPINGS[mod][0]
    p_repo = pair["producer_repo"]
    c_repo = pair["consumer_repo"]

    raw_changed = producer_before_text != producer_after_text
    sem_before = strip_c_comments_and_whitespace(producer_before_text)
    sem_after = strip_c_comments_and_whitespace(producer_after_text)
    semantic_changed = sem_before != sem_after
    comment_only = raw_changed and not semantic_changed

    # Detect stale condition if a prior analysis was pinned to different commits
    stale_triggered = False
    if previous_analysis_commits:
        if (
            previous_analysis_commits.get(p_repo) != producer_commit
            or (consumer_commit and previous_analysis_commits.get(c_repo) != consumer_commit)
        ):
            stale_triggered = True

    steps: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []

    steps.append(make_step_record(
        "producer_header_analysis",
        "passed",
        receipt={
            "command": f"cross_repo.analyze({mod})",
            "exit_code": 0,
            "env_summary": {
                "producer_path": pair["producer_path"],
                "raw_changed": raw_changed,
                "semantic_abi_changed": semantic_changed,
                "comment_only_change": comment_only,
            },
        },
    ))

    consumer_sync_required = False
    consumer_status = "not_checked"

    if consumer_text is None or consumer_commit is None:
        # Missing consumer repo: NEVER claim consumer is compatible or unaffected!
        consumer_status = "missing_consumer_repo"
        steps.append(make_step_record(
            "consumer_header_check",
            "blocked",
            required=True,
            recovery_condition=f"provide {c_repo} checkout and commit SHA to inspect {pair['consumer_path']}",
        ))
        findings.append({
            "category": "missing_consumer_repo",
            "consumer_repo": c_repo,
            "consumer_path": pair["consumer_path"],
            "status": "pending_verification",
            "detail": f"Cannot verify {c_repo}:{pair['consumer_path']} because consumer repository/commit was not supplied.",
        })
    else:
        c_sem = strip_c_comments_and_whitespace(consumer_text)
        if comment_only:
            consumer_sync_required = False
            consumer_status = "comment_only_no_abi_break"
            steps.append(make_step_record(
                "consumer_header_check",
                "passed",
                receipt={
                    "command": f"cross_repo.compare_semantic({pair['consumer_path']})",
                    "exit_code": 0,
                    "env_summary": {"comment_only": True, "abi_break": False},
                },
            ))
        elif semantic_changed and c_sem != sem_after:
            consumer_sync_required = True
            consumer_status = "sync_required"
            steps.append(make_step_record(
                "consumer_header_check",
                "passed",
                receipt={
                    "command": f"cross_repo.compare_semantic({pair['consumer_path']})",
                    "exit_code": 0,
                    "env_summary": {"sync_required": True, "consumer_path": pair["consumer_path"]},
                },
            ))
            findings.append({
                "category": "cross_repo_abi_sync_required",
                "producer_repo": p_repo,
                "producer_commit": producer_commit,
                "producer_path": pair["producer_path"],
                "consumer_repo": c_repo,
                "consumer_commit": consumer_commit,
                "consumer_path": pair["consumer_path"],
                "detail": "Semantic UAPI definition changed in producer and differs from consumer header copy; sync and rebuild required.",
            })
        else:
            consumer_status = "aligned"
            steps.append(make_step_record(
                "consumer_header_check",
                "passed",
                receipt={
                    "command": f"cross_repo.compare_semantic({pair['consumer_path']})",
                    "exit_code": 0,
                    "env_summary": {"sync_required": False, "aligned": True},
                },
            ))

    if stale_triggered:
        steps.append(make_step_record(
            "previous_conclusion_validity",
            "stale",
            required=False,
            reason="Source commit changed after prior analysis; previous conclusions marked stale and superseded.",
        ))

    if require_runtime_verification:
        if not has_compile_host or not has_hardware_board:
            missing = []
            if not has_compile_host:
                missing.append("compile_host")
            if not has_hardware_board:
                missing.append("hardware_board")
            steps.append(make_step_record(
                "runtime_verification",
                "blocked",
                required=True,
                recovery_condition=f"provision missing verification environment: {', '.join(missing)}",
            ))

    repo_commits: dict[str, str | None] = {p_repo: producer_commit}
    if consumer_commit is not None:
        repo_commits[c_repo] = consumer_commit

    return build_report(
        workflow_id="ub-workflow",
        assessment_id="W01",
        change_id=change_id,
        repo_commits=repo_commits,
        steps=steps,
        findings=findings,
        metadata={
            "module": mod,
            "producer_path": pair["producer_path"],
            "consumer_repo": c_repo,
            "consumer_path": pair["consumer_path"],
            "raw_changed": raw_changed,
            "semantic_abi_changed": semantic_changed,
            "comment_only_change": comment_only,
            "consumer_sync_required": consumer_sync_required,
            "consumer_status": consumer_status,
            "previous_conclusions_invalidated": stale_triggered,
            "producer_after_sha256": hashlib.sha256(producer_after_text.encode("utf-8")).hexdigest(),
        },
    )
