#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""UBBot Main-Repo Knowledge Client (P04 / U05 / §7.2).

Supports:
1. Offline local public knowledge snapshot retrieval (`local_public_snapshot`)
2. User self-hosted read-only MCP server query (`self_hosted_mcp`)
3. Project-pinned `knowledge_version` verification
4. Graceful fallback from unreachable MCP to local snapshot or local source analysis
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

_FM_STATUS_RE = re.compile(r"^status:\s*(.+?)\s*$", re.MULTILINE)
_FM_CARD_TYPE_RE = re.compile(r"^card_type:\s*(.+?)\s*$", re.MULTILINE)
_FM_HISTORICAL_RE = re.compile(r"^historical:\s*(.+?)\s*$", re.MULTILINE)


def _coerce_bool(val: Any, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        norm = val.strip().lower()
        if norm in ("true", "1", "yes"):
            return True
        if norm in ("false", "0", "no"):
            return False
        if not norm:
            return default
        return False
    return False


def _parse_frontmatter(text: str) -> str:
    if not text.startswith("---"):
        return ""
    parts = text.split("---", 2)
    return parts[1] if len(parts) >= 3 else ""


def _parse_frontmatter_field(fm: str, pattern: re.Pattern[str], default: str = "") -> str:
    if not fm:
        return default
    match = pattern.search(fm)
    if not match:
        return default
    raw = match.group(1).strip().strip("'\"").strip()
    return raw.lower() if raw else default


def _classify_card(card_meta: dict[str, Any], body: str) -> tuple[str, str, bool, bool, bool]:
    fm = _parse_frontmatter(body)
    default_status = str(card_meta.get("status") or "reviewed").strip().lower() or "reviewed"
    default_type = str(card_meta.get("card_type") or "").strip().lower()
    status = _parse_frontmatter_field(fm, _FM_STATUS_RE, default=default_status)
    card_type = _parse_frontmatter_field(fm, _FM_CARD_TYPE_RE, default=default_type)
    hist_raw = _parse_frontmatter_field(fm, _FM_HISTORICAL_RE, default="")
    historical_flag = _coerce_bool(hist_raw, default=_coerce_bool(card_meta.get("historical"), default=False))
    rel_path = str(card_meta.get("path") or "").replace("\\", "/")
    is_historical_finding = (card_type == "finding") or historical_flag or ("/finding/" in rel_path)
    is_deprecated = status == "deprecated"
    is_draft = (not is_deprecated) and (status != "reviewed")
    return card_type, status, is_draft, is_historical_finding, is_deprecated


class KnowledgeClient:
    def __init__(
        self,
        *,
        local_snapshot_dir: Path | None = None,
        mcp_url: str | None = None,
        pinned_release_id: str | None = None,
        timeout_seconds: float = 3.0,
    ) -> None:
        self.local_snapshot_dir = Path(local_snapshot_dir).resolve() if local_snapshot_dir else None
        self.mcp_url = mcp_url
        self.pinned_release_id = pinned_release_id
        self.timeout_seconds = timeout_seconds

    def _mcp_post(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self.mcp_url:
            raise ConnectionError("MCP endpoint not configured")
        body = json.dumps({"method": method, "params": params}).encode("utf-8")
        req = urllib.request.Request(self.mcp_url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _local_search(
        self,
        query: str,
        module: str | None = None,
        *,
        include_drafts: bool = False,
        include_findings: bool = False,
        include_deprecated: bool = False,
        include_historical_findings: bool = False,
    ) -> dict[str, Any]:
        if not self.local_snapshot_dir or not (self.local_snapshot_dir / "public-release-manifest.json").is_file():
            return {
                "status": "unavailable",
                "mode": "local_sources_only",
                "reason": "no local public knowledge snapshot configured; continue using project source files",
                "cards": [],
                "wiki_pages": [],
            }
        manifest = json.loads((self.local_snapshot_dir / "public-release-manifest.json").read_text("utf-8"))
        if self.pinned_release_id and manifest.get("release_id") != self.pinned_release_id:
            return {
                "status": "version_mismatch",
                "mode": "local_public_snapshot",
                "expected_release_id": self.pinned_release_id,
                "actual_release_id": manifest.get("release_id"),
                "cards": [],
                "wiki_pages": [],
            }
        eff_drafts = _coerce_bool(include_drafts, default=False)
        eff_findings = _coerce_bool(include_findings, default=False) or _coerce_bool(
            include_historical_findings, default=False
        )
        eff_deprecated = _coerce_bool(include_deprecated, default=False)
        q = query.strip().lower()
        mod_filter = module.upper() if module else None
        cards = []
        for c in manifest.get("cards", []):
            if mod_filter and mod_filter not in [m.upper() for m in c["modules"]]:
                continue
            body = (self.local_snapshot_dir / c["path"]).read_text("utf-8")
            card_type, status, is_draft, is_historical_finding, is_deprecated = _classify_card(c, body)
            if is_historical_finding and not eff_findings:
                continue
            if is_deprecated and not eff_deprecated:
                continue
            if is_draft and not eff_drafts:
                continue
            if q in body.lower() or q in c["knowledge_id"].lower():
                cards.append({
                    "knowledge_id": c["knowledge_id"],
                    "path": c["path"],
                    "modules": c["modules"],
                    "card_type": card_type,
                    "status": status,
                    "is_draft": is_draft,
                    "is_historical_finding": is_historical_finding,
                    "sha256": c["sha256"],
                    "evidence_ids": c["evidence_ids"],
                    "release_id": manifest["release_id"],
                })
        return {
            "status": "ok",
            "mode": "local_public_snapshot",
            "release_id": manifest["release_id"],
            "knowledge_commit": manifest.get("source_knowledge_commit"),
            "include_drafts": eff_drafts,
            "include_findings": eff_findings,
            "include_deprecated": eff_deprecated,
            "cards": cards,
        }

    def query(
        self,
        query: str,
        *,
        module: str | None = None,
        prefer_mcp: bool = True,
        include_drafts: bool = False,
        include_findings: bool = False,
        include_deprecated: bool = False,
        include_historical_findings: bool = False,
    ) -> dict[str, Any]:
        eff_drafts = _coerce_bool(include_drafts, default=False)
        eff_findings = _coerce_bool(include_findings, default=False) or _coerce_bool(
            include_historical_findings, default=False
        )
        eff_deprecated = _coerce_bool(include_deprecated, default=False)
        mcp_error = None
        if prefer_mcp and self.mcp_url:
            try:
                res = self._mcp_post(
                    "ub_search",
                    {
                        "query": query,
                        "module": module,
                        "include_drafts": eff_drafts,
                        "include_findings": eff_findings,
                        "include_deprecated": eff_deprecated,
                    },
                )
                if self.pinned_release_id and res.get("release_id") != self.pinned_release_id:
                    return {
                        "status": "version_mismatch",
                        "mode": "self_hosted_mcp",
                        "expected_release_id": self.pinned_release_id,
                        "actual_release_id": res.get("release_id"),
                        "cards": [],
                    }
                res["status"] = "ok"
                res["fallback_used"] = False
                return res
            except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
                mcp_error = str(exc)

        local = self._local_search(
            query,
            module=module,
            include_drafts=eff_drafts,
            include_findings=eff_findings,
            include_deprecated=eff_deprecated,
        )
        local["fallback_used"] = bool(mcp_error)
        if mcp_error:
            local["mcp_error"] = mcp_error
        return local
