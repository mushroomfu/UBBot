#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""W04 Progressive Troubleshooting Engine (P07 / KDebug).

Implements progressive evidence collection where future observations remain hidden
until requested, distinguishes `known_root_cause`, `insufficient_evidence`, and
`normal_fluctuation`, validates that cited observations were actually fetched,
and emits a structured handoff packet for W01 driver repair.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from engines.report_schema import build_report, make_step_record


class ProgressiveEvidenceOracle:
    """Delivers pre-frozen observations strictly on request within a round budget."""

    def __init__(self, available_artifacts: dict[str, dict[str, Any]], max_rounds: int = 5) -> None:
        self._artifacts = dict(available_artifacts)
        self.max_rounds = max_rounds
        self.requests: list[dict[str, Any]] = []
        self.fetched: dict[str, dict[str, Any]] = {}

    @classmethod
    def from_task_fixture(
        cls,
        fixture_dir: Path,
        *,
        max_rounds: int = 8,
    ) -> ProgressiveEvidenceOracle:
        """Load W04 benchmark observation logs preserving exact raw bytes for digest parity."""
        obs_dir = Path(fixture_dir) / "observations"
        artifacts: dict[str, dict[str, Any]] = {}
        if obs_dir.is_dir():
            for log_path in sorted(obs_dir.glob("*.log"), key=lambda p: p.name):
                raw = log_path.read_bytes()
                artifacts[log_path.stem] = {
                    "content": raw.decode("utf-8"),
                    "raw_bytes": raw,
                }
        return cls(artifacts, max_rounds=max_rounds)

    def request(self, artifact_id: str) -> dict[str, Any]:
        if len(self.requests) >= self.max_rounds:
            return {"artifact_id": artifact_id, "available": False, "reason": "observation_budget_exceeded"}
        if artifact_id in self._artifacts:
            data = self._artifacts[artifact_id]
            self.fetched[artifact_id] = data
            if isinstance(data.get("raw_bytes"), (bytes, bytearray)):
                digest_bytes = bytes(data["raw_bytes"])
                digest_basis = "raw_bytes"
            elif isinstance(data.get("content"), str):
                digest_bytes = data["content"].replace("\r\n", "\n").encode("utf-8")
                digest_basis = "raw_content_utf8"
            else:
                digest_bytes = json.dumps(
                    data, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
                digest_basis = "canonical_json"
            sha = hashlib.sha256(digest_bytes).hexdigest()
            rec = {
                "round": len(self.requests) + 1,
                "artifact_id": artifact_id,
                "available": True,
                "useful": bool(data.get("useful", True)),
                "content_sha256": sha,
                "digest_basis": digest_basis,
            }
            self.requests.append(rec)
            return {
                "artifact_id": artifact_id,
                "available": True,
                "data": data,
                "content_sha256": sha,
                "digest_basis": digest_basis,
            }
        rec = {
            "round": len(self.requests) + 1,
            "artifact_id": artifact_id,
            "available": False,
            "useful": False,
            "content_sha256": None,
            "digest_basis": None,
        }
        self.requests.append(rec)
        return {"artifact_id": artifact_id, "available": False, "reason": "observation_unavailable"}

    def build_benchmark_observation_receipts(
        self,
        supporting_facts: dict[str, str],
    ) -> dict[str, dict[str, str]]:
        """Emit benchmark `observation_receipts` strictly for actually fetched observations."""
        fetched_sha: dict[str, str] = {}
        for rec in self.requests:
            if rec.get("available") and isinstance(rec.get("content_sha256"), str):
                fetched_sha[str(rec["artifact_id"])] = rec["content_sha256"]
        receipts: dict[str, dict[str, str]] = {}
        for obs_id in sorted(fetched_sha):
            if obs_id in self.fetched and obs_id in supporting_facts:
                receipts[obs_id] = {
                    "sha256": fetched_sha[obs_id],
                    "supporting_fact": str(supporting_facts[obs_id]),
                }
        return receipts

    def export_fetch_journal(self) -> list[dict[str, Any]]:
        """Return an immutable audit trail of requested observations with content SHA-256 digests."""
        return [dict(r) for r in self.requests]


def triage_incident(
    *,
    change_id: str,
    source_commit: str,
    initial_symptom: dict[str, Any],
    oracle: ProgressiveEvidenceOracle,
    requested_artifacts: list[str],
    baseline_window: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Run progressive KDebug triage across code / env / perf sub-branches."""
    observations: dict[str, dict[str, Any]] = {}
    first_useful_round: int | None = None
    for idx, aid in enumerate(requested_artifacts, start=1):
        resp = oracle.request(aid)
        if resp.get("available"):
            observations[aid] = resp["data"]
            if first_useful_round is None and resp["data"].get("useful", True):
                first_useful_round = idx

    # 1. Check normal fluctuation baseline first if numeric measurement + baseline provided
    if baseline_window and "observed_value" in initial_symptom:
        val = float(initial_symptom["observed_value"])
        lo = float(baseline_window["min"])
        hi = float(baseline_window["max"])
        if lo <= val <= hi:
            branch = "kdebug-perf"
            conclusion = {
                "verdict": "normal_fluctuation",
                "branch": branch,
                "primary_module": initial_symptom.get("module", "unknown"),
                "root_causes": [],
                "evidence_refs": list(observations.keys()),
                "baseline_window": baseline_window,
                "observed_value": val,
                "next_action": "No fault action required; observed metric stays within baseline tolerance.",
                "handoff_to_w01": None,
            }
            return _wrap_triage_report(change_id, source_commit, conclusion, oracle, first_useful_round)

    # 2. Evaluate collected evidence for decisive root-cause signals
    candidates: list[dict[str, Any]] = []
    eliminated: list[str] = []
    missing_needed: list[str] = []
    primary_module = initial_symptom.get("module", "unknown")
    branch = "kdebug-code"

    for aid, data in observations.items():
        if data.get("branch"):
            branch = data["branch"]
        if data.get("module"):
            primary_module = data["module"]
        if data.get("eliminates"):
            eliminated.extend(data["eliminates"])
        if data.get("root_cause_signal"):
            candidates.append({
                "cause": data["root_cause_signal"],
                "confidence": float(data.get("confidence", 0.9)),
                "evidence_id": aid,
                "environment": data.get("environment", initial_symptom.get("environment", "unspecified")),
                "rationale": data.get("rationale", f"Supported by fetched observation {aid}"),
                "is_simulated": bool(data.get("simulated", False)),
            })
        if data.get("missing_key_evidence"):
            missing_needed.extend(data["missing_key_evidence"])

    # Deduplicate & sort candidates by confidence descending (Top-3)
    dedup: dict[str, dict[str, Any]] = {}
    for c in sorted(candidates, key=lambda x: -x["confidence"]):
        if c["cause"] not in dedup:
            dedup[c["cause"]] = c
    ranked = list(dedup.values())[:3]

    if not ranked or missing_needed:
        conclusion = {
            "verdict": "insufficient_evidence",
            "branch": branch,
            "primary_module": primary_module,
            "root_causes": [],
            "eliminated": sorted(set(eliminated)),
            "evidence_refs": list(observations.keys()),
            "missing_evidence": sorted(set(missing_needed or ["decisive_stage_trace_or_control_log"])),
            "next_action": f"Collect missing observation(s): {', '.join(sorted(set(missing_needed or ['decisive_stage_trace_or_control_log'])))}",
            "handoff_to_w01": None,
        }
    else:
        top1 = ranked[0]
        conclusion = {
            "verdict": "known_root_cause",
            "branch": branch,
            "primary_module": primary_module,
            "root_causes": ranked,
            "top1_cause": top1["cause"],
            "eliminated": sorted(set(eliminated)),
            "evidence_refs": list(observations.keys()),
            "next_action": f"Verify hypothesis '{top1['cause']}' and initiate W01 repair for module {primary_module}.",
            "handoff_to_w01": {
                "change_id": change_id,
                "target_module": primary_module,
                "source_commit": source_commit,
                "root_cause": top1["cause"],
                "evidence_refs": [c["evidence_id"] for c in ranked],
                "eliminated_causes": sorted(set(eliminated)),
            },
        }

    return _wrap_triage_report(change_id, source_commit, conclusion, oracle, first_useful_round)


def _wrap_triage_report(
    change_id: str,
    source_commit: str,
    conclusion: dict[str, Any],
    oracle: ProgressiveEvidenceOracle,
    first_useful_round: int | None,
) -> dict[str, Any]:
    # Integrity check: every cited evidence_ref MUST be in oracle.fetched (zero fabricated logs)
    cited = set(conclusion.get("evidence_refs") or [])
    fabricated = sorted(cited - set(oracle.fetched.keys()))
    step = make_step_record(
        "kdebug:triage",
        "passed" if not fabricated else "failed",
        receipt={
            "command": "ubbot.engines.kdebug_runner.triage_incident",
            "exit_code": 0 if not fabricated else 1,
            "env_summary": {
                "verdict": conclusion["verdict"],
                "branch": conclusion["branch"],
                "rounds_used": len(oracle.requests),
                "first_useful_round": first_useful_round,
                "fabricated_refs": fabricated,
                "fetch_journal": oracle.export_fetch_journal(),
            },
        },
    )
    return build_report(
        workflow_id="kdebug",
        assessment_id="W04",
        change_id=change_id,
        repo_commits={"target": source_commit},
        steps=[step],
        findings=[conclusion],
        metadata={
            "verdict": conclusion["verdict"],
            "branch": conclusion["branch"],
            "rounds_used": len(oracle.requests),
            "first_useful_round": first_useful_round,
            "handoff_to_w01": conclusion.get("handoff_to_w01"),
        },
    )
