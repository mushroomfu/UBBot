#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""UBBot Community Governance & Quarterly Independent SIG Evaluator (U07 / U23).

Deterministic policy evaluators for:
1. U07 governance rehearsals:
   - Maintainer/Committer quorum & strict no-self-review enforcement
   - Community -> Official capability promotion gate (W02/W03 evaluated independently)
   - Private security vulnerability disclosure SLA verification
   - sig-WayCa dispute escalation check
2. U23 quarterly independent SIG evaluation:
   - Evaluates active contributors, cross-organization ratio, stable quarterly releases,
     Official workflows, and community PR velocity against Phase-1 graduation thresholds.
"""
from __future__ import annotations

from typing import Any


def evaluate_pr_review_governance(
    *,
    author: str,
    approvers: list[str],
    approver_orgs: dict[str, str],
    change_scope: str = "standard",
    dco_signed: bool = True,
    license_clear: bool = True,
) -> dict[str, Any]:
    """Enforce no-self-review, DCO/license clearance, and quorum rules (U07)."""
    reasons: list[str] = []
    clean_approvers = [a for a in dict.fromkeys(approvers) if a and a != author]
    if author in approvers:
        reasons.append("self_review_forbidden")
    if not dco_signed:
        reasons.append("missing_dco_signoff")
    if not license_clear:
        reasons.append("license_clearance_failed")

    required_approvals = 2 if change_scope in ("governance", "official_promotion", "release") else 1
    if len(clean_approvers) < required_approvals:
        reasons.append(f"insufficient_independent_approvers:{len(clean_approvers)}<{required_approvals}")

    distinct_orgs = {approver_orgs.get(a, f"org:{a}") for a in clean_approvers}
    cross_org_verified = len(distinct_orgs) >= 2 if required_approvals >= 2 else len(clean_approvers) >= 1
    return {
        "approved": len(reasons) == 0,
        "independent_approvers": clean_approvers,
        "required_approvals": required_approvals,
        "cross_org_verified": cross_org_verified,
        "reasons": reasons,
    }


def evaluate_official_promotion_gate(
    *,
    capability_id: str,
    benchmark_official_eligible: bool,
    blind_check_frozen: bool,
    license_compliance_passed: bool,
    docs_and_compat_passed: bool,
    maintainer_approvals: list[str],
    author: str,
) -> dict[str, Any]:
    """Verify whether a capability qualifies for Community -> Official promotion (U07)."""
    blockers: list[str] = []
    if not benchmark_official_eligible:
        blockers.append("benchmark_4_core_clients_not_passed")
    if not blind_check_frozen:
        blockers.append("benchmark_suite_not_blind_checked_and_frozen")
    if not license_compliance_passed:
        blockers.append("release_license_compliance_failed")
    if not docs_and_compat_passed:
        blockers.append("docs_or_public_interface_compat_incomplete")
    clean_m = [m for m in dict.fromkeys(maintainer_approvals) if m and m != author]
    if len(clean_m) < 2:
        blockers.append(f"requires_two_independent_maintainers:{len(clean_m)}<2")

    return {
        "capability_id": capability_id,
        "eligible_for_official": len(blockers) == 0,
        "target_maturity": "Official" if len(blockers) == 0 else "Community",
        "blockers": blockers,
    }


def evaluate_security_disclosure_sla(
    *,
    severity: str,
    reported_privately: bool,
    ack_hours: float,
    fix_days: float,
) -> dict[str, Any]:
    """Check security incident handling against UBBot private disclosure SLA (U07)."""
    issues: list[str] = []
    if not reported_privately:
        issues.append("public_zero_day_exposure")
    if ack_hours > 48.0:
        issues.append(f"ack_sla_breached:{ack_hours}h>48h")
    max_fix_days = 14.0 if severity.lower() in ("critical", "high") else 30.0
    if fix_days > max_fix_days:
        issues.append(f"fix_sla_breached:{fix_days}d>{max_fix_days}d")
    return {
        "sla_met": len(issues) == 0,
        "severity": severity,
        "issues": issues,
    }


def evaluate_quarterly_sig_readiness(metrics: dict[str, Any]) -> dict[str, Any]:
    """Evaluate U23 quarterly readiness to propose an independent openEuler SIG."""
    thresholds = {
        "active_contributors_min": 12,
        "distinct_organizations_min": 3,
        "non_primary_org_contribution_ratio_min": 0.30,
        "stable_quarterly_releases_min": 2,
        "official_workflows_min": 3,
        "monthly_merged_prs_min": 20,
    }
    checks = {
        "active_contributors": int(metrics.get("active_contributors", 0)) >= thresholds["active_contributors_min"],
        "distinct_organizations": int(metrics.get("distinct_organizations", 0)) >= thresholds["distinct_organizations_min"],
        "non_primary_org_ratio": float(metrics.get("non_primary_org_contribution_ratio", 0.0)) >= thresholds["non_primary_org_contribution_ratio_min"],
        "stable_quarterly_releases": int(metrics.get("stable_quarterly_releases", 0)) >= thresholds["stable_quarterly_releases_min"],
        "official_workflows": int(metrics.get("official_workflows", 0)) >= thresholds["official_workflows_min"],
        "monthly_merged_prs": int(metrics.get("monthly_merged_prs", 0)) >= thresholds["monthly_merged_prs_min"],
    }
    unmet = [k for k, ok in checks.items() if not ok]
    ready = len(unmet) == 0
    return {
        "quarter": metrics.get("quarter", "2026-Q4"),
        "ready_for_independent_sig": ready,
        "recommendation": "ready_for_independent_sig_proposal" if ready else "remain_under_sig_wayca",
        "checks": checks,
        "unmet_criteria": unmet,
        "thresholds": thresholds,
    }
