#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""UBBot Catalog Validator & Version Lock Builder (P01 / U02).

Enforces fail-closed catalog invariants:
- Strictly 4 installable top-level workflow entrypoints (W01, W02, W04, W05)
- W03 mapped strictly under W02 as on_demand recheck (no standalone entrypoint)
- No duplicate workflow/skill IDs or alias collisions
- No missing dependencies or dependency cycles
- No path traversal or paths escaping repository root
- Case-sensitive uppercase SKILL.md with valid YAML frontmatter
- Nested reference/subskill files not accidentally registered as top-level skills
- License clearance gate: unverified-license components cannot be bundled
- Deterministic catalog/lock.json generation with SHA-256 digests
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import yaml

UBBOT_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_ENTRY_CODES = ["W01", "W02", "W04", "W05"]
REQUIRED_ASSESSMENT_CODES = ["W01", "W02", "W03", "W04", "W05"]
BUNDLED_STATUSES = {"bundled", "internal_subskill", "tooling", "capability_component"}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _safe_rel(root: Path, rel: str) -> Path:
    if not isinstance(rel, str) or not rel or rel.startswith("/") or "\\" in rel:
        raise ValueError(f"invalid relative path: {rel!r}")
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError(f"path traversal detected: {rel!r}")
    resolved = (root / p).resolve()
    root_resolved = root.resolve()
    if resolved != root_resolved and root_resolved not in resolved.parents:
        raise ValueError(f"path escapes root: {rel!r}")
    return resolved


def _check_case_sensitive_filename(path: Path, expected_name: str) -> bool:
    if not path.exists():
        return False
    siblings = [entry.name for entry in path.parent.iterdir()]
    return expected_name in siblings


def _parse_frontmatter(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    raw = path.read_text(encoding="utf-8")
    if raw.startswith("\ufeff"):
        raw = raw[1:]
    if not raw.startswith("---\n") and not raw.startswith("---\r\n"):
        return None, "missing YAML frontmatter opening delimiter '---'"
    lines = raw.splitlines()
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        return None, "missing YAML frontmatter closing delimiter '---'"
    fm_text = "\n".join(lines[1:end_idx])
    try:
        data = yaml.safe_load(fm_text)
    except yaml.YAMLError as exc:
        return None, f"invalid YAML frontmatter: {exc}"
    if not isinstance(data, dict):
        return None, "YAML frontmatter must be a mapping"
    if not data.get("name") or not data.get("description"):
        return None, "YAML frontmatter must include non-empty 'name' and 'description'"
    return data, None


def validate_catalog_data(
    workflows_doc: dict[str, Any],
    skills_doc: dict[str, Any],
    root: Path = UBBOT_ROOT,
    *,
    strict_files: bool = True,
    strict_license: bool = True,
    expected_candidate_count: int | None = 36,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []

    entrypoints = workflows_doc.get("entrypoints") or []
    assessments = workflows_doc.get("assessments") or {}
    skills = skills_doc.get("skills") or []

    # 1. Entrypoints invariant: strictly W01, W02, W04, W05
    entry_codes = [e.get("workflow_code") for e in entrypoints]
    if sorted(entry_codes) != sorted(REQUIRED_ENTRY_CODES) or len(entry_codes) != 4:
        errors.append(
            f"entrypoints must be strictly {REQUIRED_ENTRY_CODES}, found {entry_codes}"
        )
    if "W03" in entry_codes:
        errors.append("W03 must NOT be registered as a standalone top-level entrypoint")

    wf_ids: set[str] = set()
    wf_aliases: dict[str, str] = {}
    wf_by_id: dict[str, dict[str, Any]] = {}
    for wf in entrypoints:
        wid = wf.get("id")
        if not wid:
            errors.append("workflow entrypoint missing 'id'")
            continue
        if wid in wf_ids:
            errors.append(f"duplicate workflow id: {wid}")
        wf_ids.add(wid)
        wf_by_id[wid] = wf
        for alias in wf.get("aliases") or []:
            if alias in wf_ids or alias in wf_aliases:
                errors.append(f"duplicate workflow alias: {alias}")
            wf_aliases[alias] = wid
        mpath = wf.get("manifest_path")
        if mpath:
            try:
                resolved = _safe_rel(root, mpath)
                if strict_files and not resolved.is_file():
                    errors.append(f"missing workflow manifest: {mpath}")
            except ValueError as exc:
                errors.append(f"workflow {wid}: {exc}")

    # 2. Assessment mapping invariant: all W01..W05 mapped; W03 under W02 on_demand
    if sorted(assessments.keys()) != REQUIRED_ASSESSMENT_CODES:
        errors.append(
            f"assessments must be strictly {REQUIRED_ASSESSMENT_CODES}, found {sorted(assessments.keys())}"
        )
    w03 = assessments.get("W03") or {}
    if (
        w03.get("entry_workflow") != "code-review"
        or w03.get("action") != "recheck"
        or w03.get("on_demand") is not True
        or w03.get("standalone_entrypoint") is not False
    ):
        errors.append("W03 must map to code-review/recheck with on_demand=true and standalone_entrypoint=false")

    # 3. Skill registry checks
    skill_ids: set[str] = set()
    skill_by_id: dict[str, dict[str, Any]] = {}
    alias_owner: dict[str, str] = {}
    origins_seen: set[str] = set()
    lock_skills: dict[str, Any] = {}

    for sk in skills:
        sid = sk.get("id")
        if not sid:
            errors.append("skill entry missing 'id'")
            continue
        if sid in skill_ids:
            errors.append(f"duplicate skill id: {sid}")
        skill_ids.add(sid)
        skill_by_id[sid] = sk

        origin = sk.get("candidate_origin")
        if origin and origin != "original_ubbot_w02":
            origins_seen.add(origin)

        status = sk.get("status")
        visibility = sk.get("visibility")
        rel_path = sk.get("path")

        # License gate for bundled/public components
        if strict_license and status in BUNDLED_STATUSES:
            if not sk.get("license_verified"):
                errors.append(f"unverified license component cannot be bundled: {sid}")

        # Nested reference / internal subskill cannot be top-level entrypoint
        if status == "internal_subskill" and visibility == "entrypoint":
            errors.append(f"internal_subskill {sid} must not have entrypoint visibility")
        if rel_path and ("/references/" in rel_path or rel_path.startswith("references/")):
            errors.append(f"reference material registered as skill: {sid} ({rel_path})")

        for alias in sk.get("aliases") or []:
            if alias in alias_owner and alias_owner[alias] != sid:
                errors.append(f"alias collision: {alias} claimed by {alias_owner[alias]} and {sid}")
            alias_owner[alias] = sid

        if rel_path:
            try:
                resolved = _safe_rel(root, rel_path)
            except ValueError as exc:
                errors.append(f"skill {sid}: {exc}")
                continue

            if strict_files:
                if not resolved.is_file():
                    errors.append(f"missing skill file: {rel_path}")
                else:
                    if not _check_case_sensitive_filename(resolved, "SKILL.md"):
                        errors.append(f"skill file must be uppercase SKILL.md: {rel_path}")
                    fm, fm_err = _parse_frontmatter(resolved)
                    if fm_err:
                        errors.append(f"skill {sid} ({rel_path}): {fm_err}")
                    else:
                        lock_skills[sid] = {
                            "path": rel_path,
                            "status": status,
                            "visibility": visibility,
                            "license": sk.get("license"),
                            "license_verified": bool(sk.get("license_verified")),
                            "declared_name": fm.get("name"),
                            "sha256": _sha256_file(resolved),
                        }

    # Check merged targets & delegation targets exist, detect cycles
    graph: dict[str, list[str]] = {}
    for sk in skills:
        sid = sk.get("id", "")
        deps: list[str] = []
        for field in ("merged_into", "delegates_to", "parent"):
            target = sk.get(field)
            if target:
                if target not in skill_by_id:
                    errors.append(f"skill {sid} references missing {field}: {target}")
                else:
                    deps.append(target)
        for dep in sk.get("depends_on") or []:
            if dep not in skill_by_id:
                errors.append(f"skill {sid} depends on missing skill: {dep}")
            else:
                deps.append(dep)
        graph[sid] = deps

    # Cycle detection (DFS 3-color)
    color: dict[str, int] = {}

    def dfs(node: str, stack: list[str]) -> None:
        color[node] = 1
        for nxt in graph.get(node, []):
            if color.get(nxt, 0) == 1:
                cycle = " -> ".join(stack[stack.index(nxt):] + [nxt]) if nxt in stack else f"{node} -> {nxt}"
                errors.append(f"dependency cycle detected: {cycle}")
            elif color.get(nxt, 0) == 0:
                dfs(nxt, stack + [nxt])
        color[node] = 2

    for sid in graph:
        if color.get(sid, 0) == 0:
            dfs(sid, [sid])

    # Workflow required/optional skill references
    for wf in entrypoints:
        wid = wf.get("id", "")
        for req in (wf.get("required_skills") or []) + (wf.get("optional_skills") or []):
            if req not in skill_by_id:
                errors.append(f"workflow {wid} references unknown skill: {req}")
            elif skill_by_id[req].get("status") not in BUNDLED_STATUSES:
                errors.append(f"workflow {wid} references non-bundled skill {req} ({skill_by_id[req].get('status')})")

    # Check disk skills/ for unregistered top-level directories or lowercase skill.md
    skills_dir = root / "skills"
    if strict_files and skills_dir.is_dir():
        registered_paths = {sk.get("path") for sk in skills if sk.get("path")}
        for item in skills_dir.rglob("*"):
            if item.is_file() and item.name.lower() == "skill.md":
                rel = item.relative_to(root).as_posix()
                if item.name != "SKILL.md":
                    errors.append(f"lowercase or non-standard skill filename on disk: {rel}")
                if "/references/" in rel:
                    if rel in registered_paths:
                        errors.append(f"nested reference must not be registered: {rel}")
                    continue
                if rel not in registered_paths:
                    warnings.append(f"unregistered SKILL.md on disk (check if internal): {rel}")

    if expected_candidate_count is not None and len(origins_seen) != expected_candidate_count:
        errors.append(
            f"expected {expected_candidate_count} unique migration candidates, found {len(origins_seen)}"
        )

    lock = {
        "schema_version": 1,
        "product": workflows_doc.get("product", "UBBot"),
        "release_line": workflows_doc.get("release_line", "1.0.0-preview.1"),
        "adapter_version": "1.0.0",
        "entrypoints": [
            {
                "id": wf["id"],
                "workflow_code": wf["workflow_code"],
                "maturity": wf.get("maturity", "community"),
                "entry_agent": wf.get("entry_agent"),
                "capabilities": wf.get("capabilities", {}),
                "required_skills": wf.get("required_skills", []),
                "optional_skills": wf.get("optional_skills", []),
                "manifest_sha256": (
                    _sha256_file(_safe_rel(root, wf["manifest_path"]))
                    if strict_files and wf.get("manifest_path") and _safe_rel(root, wf["manifest_path"]).is_file()
                    else None
                ),
            }
            for wf in entrypoints
        ],
        "assessments": assessments,
        "skills": lock_skills,
        "candidates_accounted": len(origins_seen),
    }

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "entrypoints_count": len(entrypoints),
        "assessments_count": len(assessments),
        "candidates_accounted": len(origins_seen),
        "bundled_skills_locked": len(lock_skills),
        "lock": lock,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate UBBot catalog and build catalog/lock.json")
    parser.add_argument("--root", type=Path, default=UBBOT_ROOT)
    parser.add_argument("--strict", action="store_true", help="Require all bundled files & frontmatter on disk")
    parser.add_argument("--foundation-only", action="store_true", help="Validate catalog schema without requiring later batch files")
    parser.add_argument("--write-lock", action="store_true", help="Write catalog/lock.json on success")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    wf_doc = yaml.safe_load((root / "catalog" / "workflows.yaml").read_text(encoding="utf-8"))
    sk_doc = yaml.safe_load((root / "catalog" / "skills.yaml").read_text(encoding="utf-8"))

    strict_files = args.strict and not args.foundation_only
    res = validate_catalog_data(wf_doc, sk_doc, root, strict_files=strict_files, strict_license=True)

    if res["ok"] and (args.write_lock or args.strict):
        lock_path = root / "catalog" / "lock.json"
        lock_path.write_text(json.dumps(res["lock"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    summary = {k: v for k, v in res.items() if k != "lock"}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
