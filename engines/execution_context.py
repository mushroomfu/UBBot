#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Per-project isolated Execution Context & Automatic Stale Invalidation (P02 / §3.3 / §6.3).

Stores runtime artifacts strictly inside `<project_root>/.ubbot-workspace/changes/<change_id>/`,
never in shared global installation directories, preventing cross-project leakage even when two
projects share the same change_id.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical_hash(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class ExecutionContext:
    def __init__(self, project_root: Path, change_id: str) -> None:
        if not SAFE_ID_RE.fullmatch(change_id):
            raise ValueError(f"invalid change_id: {change_id!r}")
        self.project_root = Path(project_root).resolve()
        self.change_id = change_id
        self.change_dir = self.project_root / ".ubbot-workspace" / "changes" / change_id
        self.context_path = self.change_dir / "context.json"
        self.receipts_dir = self.change_dir / "receipts"

    def init_or_load(
        self,
        *,
        workflow_id: str,
        repo_commits: dict[str, str],
        patch_digest: str = "",
        verification_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        for repo, sha in repo_commits.items():
            if not (isinstance(sha, str) and SHA40_RE.fullmatch(sha)):
                raise ValueError(f"repo {repo!r} requires full 40-char commit SHA, got {sha!r}")

        self.change_dir.mkdir(parents=True, exist_ok=True)
        self.receipts_dir.mkdir(parents=True, exist_ok=True)

        current_inputs = {
            "repo_commits": dict(repo_commits),
            "patch_digest": patch_digest,
            "verification_config": verification_config or {},
        }
        input_digest = _canonical_hash(current_inputs)

        if self.context_path.is_file():
            ctx = json.loads(self.context_path.read_text(encoding="utf-8"))
            if ctx.get("base_input_digest", ctx.get("input_digest")) != input_digest:
                self._advance_attempt(ctx)
                ctx.update(current_inputs)
                ctx.pop("base_input_digest", None)
                ctx.pop("stage_input_digests", None)
                ctx["input_digest"] = input_digest
                self._mark_stale_receipts(ctx)
                self._save(ctx)
            return ctx

        ctx = {
            "schema_version": 1,
            "project_root": str(self.project_root),
            "change_id": self.change_id,
            "workflow_id": workflow_id,
            "attempt": 1,
            "repo_commits": dict(repo_commits),
            "patch_digest": patch_digest,
            "verification_config": verification_config or {},
            "input_digest": input_digest,
            "previous_input_digests": [],
            "stages": {},
            "created_at": _utc_now(),
            "updated_at": _utc_now(),
        }
        self._save(ctx)
        return ctx

    @staticmethod
    def _advance_attempt(ctx: dict[str, Any]) -> None:
        ctx["attempt"] += 1
        ctx["previous_input_digests"].append(ctx["input_digest"])
        ctx["updated_at"] = _utc_now()

    def bind_stage_inputs(self, stage_name: str, inputs: dict[str, Any]) -> dict[str, Any]:
        """Bind late inputs before a stage can reject them or publish a receipt."""
        ctx = self.load()
        digests = ctx.setdefault("stage_input_digests", {})
        digest = _canonical_hash(inputs)
        if digests.get(stage_name) == digest:
            return ctx
        # The first binding completes the current attempt. A replacement
        # (including a legacy receipt without a binding) starts a new one.
        prior = ctx["stages"].get(stage_name, {})
        if stage_name in digests or prior.get("attempt") == ctx["attempt"]:
            self._advance_attempt(ctx)
        digests[stage_name] = digest
        base = ctx.setdefault("base_input_digest", ctx["input_digest"])
        ctx["input_digest"] = _canonical_hash({"base": base, "stages": digests})
        self._mark_stale_receipts(ctx)
        self._save(ctx)
        return ctx

    @staticmethod
    def _dependency_digest(ctx: dict[str, Any], stage_name: str, deps: list[str]) -> str:
        snapshot = {key: ctx[key] if key in deps else None
                    for key in ("repo_commits", "patch_digest", "verification_config")}
        bound = ctx.get("stage_input_digests", {}).get(stage_name)
        if bound:
            snapshot["stage_input_digest"] = bound
        return _canonical_hash(snapshot)

    def _save(self, ctx: dict[str, Any]) -> None:
        self.context_path.write_text(json.dumps(ctx, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def load(self) -> dict[str, Any]:
        if not self.context_path.is_file():
            raise FileNotFoundError(f"execution context not initialized: {self.context_path}")
        return json.loads(self.context_path.read_text(encoding="utf-8"))

    def record_stage(
        self,
        stage_name: str,
        *,
        status: str,
        depends_on_inputs: list[str] | None = None,
        receipt: dict[str, Any] | None = None,
        summary: str = "",
    ) -> dict[str, Any]:
        ctx = self.load()
        deps = list(depends_on_inputs or ["repo_commits", "patch_digest", "verification_config"])
        rec = {
            "stage": stage_name,
            "attempt": ctx["attempt"],
            "status": status,
            "depends_on_inputs": deps,
            "dependency_digest": self._dependency_digest(ctx, stage_name, deps),
            "receipt": receipt,
            "summary": summary,
            "recorded_at": _utc_now(),
        }
        if stage_name in ctx.get("stage_input_digests", {}):
            rec["stage_input_digest"] = ctx["stage_input_digests"][stage_name]
            rec["input_digest"] = ctx["input_digest"]
        ctx["stages"][stage_name] = rec
        ctx["updated_at"] = _utc_now()
        (self.receipts_dir / f"{stage_name}.attempt-{ctx['attempt']}.json").write_text(
            json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        self._save(ctx)
        return rec

    @staticmethod
    def _mark_stale(rec: dict[str, Any], reason: str) -> None:
        if rec.get("status") in {"passed", "failed", "blocked"}:
            rec["previous_status"] = rec["status"]
            rec["status"] = "stale"
            rec["stale_reason"] = reason
            rec["stale_at"] = _utc_now()

    def invalidate_stages(
        self, names: list[str], *, reason: str, preserve_success_of: str | None = None,
    ) -> list[str]:
        """Revoke dependent evidence when a fresh check fails even on identical inputs."""
        ctx = self.load()
        stages = ctx["stages"]
        prior = stages.get(preserve_success_of, {}) if preserve_success_of in names else {}
        # Only a still-current success needs a new receipt slot. Changed inputs
        # already advanced the attempt, as did the first identical rejection.
        if prior.get("status") == "passed" and prior["attempt"] == ctx["attempt"]:
            self._advance_attempt(ctx)
        for name in names:
            if name in stages:
                self._mark_stale(stages[name], reason)
        ctx["updated_at"] = _utc_now()
        self._save(ctx)
        return [name for name in names if stages.get(name, {}).get("status") == "stale"]

    def _mark_stale_receipts(self, ctx: dict[str, Any]) -> None:
        """Invalidate ONLY stages whose declared input dependencies changed."""
        for stage_name, rec in ctx.get("stages", {}).items():
            deps = rec.get("depends_on_inputs") or ["repo_commits", "patch_digest", "verification_config"]
            if self._dependency_digest(ctx, stage_name, deps) != rec.get("dependency_digest"):
                self._mark_stale(rec, "declared revision, patch, configuration or stage inputs changed")
