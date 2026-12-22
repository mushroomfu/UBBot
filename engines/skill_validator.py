#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""UBBot Skill Validator Engine (P11).

Validates a single skill directory or an entire skills/ root tree against:
1. File structure: case-sensitive uppercase `SKILL.md`, no junk files (`__pycache__`, `*.pyc`, `.DS_Store`),
   approved subdirectory layout (standard subdirs + registered internal subskill/plugin dirs).
2. YAML frontmatter: valid YAML between `---` markers, `name` <= 64 chars (kebab-case recommended,
   matching directory name or registered subskill), `description` (+ optional `when_to_use`) <= 1,536 chars,
   official allowed frontmatter keys only.
3. Body quality & cross-agent portability: non-empty actionable instructions, flags unguarded
   Codex-specific prompt macros as `CROSS_AGENT_WARNING`.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ALLOWED_FRONTMATTER_KEYS = {
    "name", "description", "when_to_use", "license", "allowed-tools", "metadata",
    "compatibility", "disable-model-invocation", "user-invocable", "argument-hint",
    "model", "effort", "context", "agent", "hooks", "paths", "shell", "version",
}
STANDARD_SUBDIRS = {
    "scripts", "references", "assets", "evals", "agents", "examples", "templates", "plugins",
}
KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
JUNK_NAMES = {"__pycache__", ".DS_Store", "Thumbs.db"}


def _has_exact_case_file(directory: Path, filename: str) -> bool:
    if not directory.is_dir():
        return False
    return any(entry.name == filename and entry.is_file() for entry in directory.iterdir())


def _parse_skill_md(path: Path) -> tuple[dict[str, Any] | None, str, list[dict[str, str]]]:
    errors: list[dict[str, str]] = []
    raw = path.read_text(encoding="utf-8")
    if raw.startswith("\ufeff"):
        raw = raw[1:]
    if not raw.startswith("---\n") and not raw.startswith("---\r\n"):
        return None, raw, [{"code": "FM_MISSING_START", "message": "SKILL.md missing opening '---' frontmatter delimiter"}]
    lines = raw.splitlines()
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        return None, raw, [{"code": "FM_MISSING_END", "message": "SKILL.md missing closing '---' frontmatter delimiter"}]
    fm_text = "\n".join(lines[1:end_idx])
    body = "\n".join(lines[end_idx + 1:]).strip()
    try:
        meta = yaml.safe_load(fm_text)
    except yaml.YAMLError as exc:
        return None, body, [{"code": "FM_INVALID_YAML", "message": f"Invalid YAML frontmatter: {exc}"}]
    if not isinstance(meta, dict):
        return None, body, [{"code": "FM_NOT_MAPPING", "message": "YAML frontmatter must be a mapping"}]
    return meta, body, errors


def _discover_skill_dirs(target: Path) -> list[Path]:
    """Return all skill directories containing SKILL.md (or single target dir if validating one)."""
    if (target / "SKILL.md").exists() or (target / "skill.md").exists():
        # Include nested subskill dirs (e.g., kdebug/kdebug-code, code-review/recheck) too
        found = [target]
        for sub in sorted(target.rglob("SKILL.md")):
            if sub.parent != target and sub.parent not in found:
                found.append(sub.parent)
        return found
    found = []
    for p in sorted(target.rglob("SKILL.md")):
        if p.parent not in found:
            found.append(p.parent)
    # Also catch lowercase skill.md mistakes under immediate children
    if not found and target.is_dir():
        for child in sorted(target.iterdir()):
            if child.is_dir() and any(e.name.lower() == "skill.md" for e in child.iterdir()):
                found.append(child)
    return found


def _load_catalog_skill_id_map(skill_dir: Path) -> dict[Path, str]:
    """If inside a UBBot repo with catalog/skills.yaml, map resolved SKILL.md paths -> registered IDs."""
    for parent in [skill_dir, *skill_dir.parents]:
        cat = parent / "catalog" / "skills.yaml"
        if cat.is_file():
            try:
                doc = yaml.safe_load(cat.read_text(encoding="utf-8")) or {}
                out: dict[Path, str] = {}
                for item in doc.get("skills") or []:
                    rel = item.get("path")
                    sid = item.get("id")
                    if rel and sid:
                        out[(parent / rel).resolve()] = str(sid)
                return out
            except Exception:
                return {}
    return {}


def validate_skill_dir(skill_dir: Path) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    cross_agent_warnings: list[dict[str, str]] = []
    passes: list[str] = []

    if not skill_dir.is_dir():
        return {
            "skill": skill_dir.name,
            "path": str(skill_dir),
            "status": "FAIL",
            "errors": [{"code": "DIR_NOT_FOUND", "message": f"Directory not found: {skill_dir}"}],
            "warnings": [],
            "cross_agent_warnings": [],
            "passes": [],
        }

    # 1. File structure
    if not _has_exact_case_file(skill_dir, "SKILL.md"):
        errors.append({"code": "CASE_SKILL_MD", "message": "Required uppercase 'SKILL.md' not found"})
        return {
            "skill": skill_dir.name,
            "path": str(skill_dir),
            "status": "FAIL",
            "errors": errors,
            "warnings": warnings,
            "cross_agent_warnings": cross_agent_warnings,
            "passes": passes,
        }
    passes.append("uppercase SKILL.md present")

    for item in skill_dir.rglob("*"):
        if item.name in JUNK_NAMES or item.suffix == ".pyc":
            errors.append({"code": "JUNK_FILE", "message": f"Disallowed junk artifact: {item.relative_to(skill_dir).as_posix()}"})

    for child in skill_dir.iterdir():
        if child.is_dir() and child.name not in STANDARD_SUBDIRS:
            # Nested subskill directories are valid if they themselves contain SKILL.md
            if not _has_exact_case_file(child, "SKILL.md"):
                warnings.append({"code": "NONSTANDARD_SUBDIR", "message": f"Unrecognized subdirectory '{child.name}'"})

    # 2. Frontmatter validation
    meta, body, fm_errors = _parse_skill_md(skill_dir / "SKILL.md")
    errors.extend(fm_errors)
    skill_name = skill_dir.name
    if meta is not None:
        unknown_keys = sorted(set(meta.keys()) - ALLOWED_FRONTMATTER_KEYS)
        if unknown_keys:
            errors.append({"code": "FM_UNKNOWN_KEYS", "message": f"Disallowed frontmatter keys: {unknown_keys}"})
        name = str(meta.get("name") or "").strip()
        if not name:
            errors.append({"code": "FM_MISSING_NAME", "message": "Frontmatter 'name' is required"})
        else:
            skill_name = name
            if len(name) > 64:
                errors.append({"code": "FM_NAME_TOO_LONG", "message": f"Frontmatter 'name' exceeds 64 chars ({len(name)})"})
            if not KEBAB_RE.match(name):
                warnings.append({"code": "FM_NAME_STYLE", "message": f"Frontmatter 'name' {name!r} is not strict kebab-case"})
            # Allow subskills like `code-review-recheck` or catalog-registered id (e.g. `second-review`)
            parent_prefixed = f"{skill_dir.parent.name}-{skill_dir.name}"
            cat_map = _load_catalog_skill_id_map(skill_dir)
            registered_id = cat_map.get((skill_dir / "SKILL.md").resolve())
            allowed_names = {skill_dir.name, parent_prefixed}
            if registered_id:
                allowed_names.add(registered_id)
            if name not in allowed_names:
                errors.append({
                    "code": "FM_NAME_DIR_MISMATCH",
                    "message": f"Frontmatter name {name!r} does not match directory {skill_dir.name!r}",
                })
            else:
                passes.append("frontmatter name matches directory or catalog entry")

        desc = str(meta.get("description") or "").strip()
        when_to_use = str(meta.get("when_to_use") or "").strip()
        if not desc:
            errors.append({"code": "FM_MISSING_DESC", "message": "Frontmatter 'description' is required"})
        else:
            combined_len = len(desc) + len(when_to_use)
            if combined_len > 1536:
                errors.append({
                    "code": "FM_DESC_TOO_LONG",
                    "message": f"description + when_to_use length {combined_len} exceeds 1536 chars",
                })
            else:
                passes.append("frontmatter description within 1536 char cap")

        # 3. Body & cross-agent checks
        if len(body) < 30:
            errors.append({"code": "BODY_TOO_SHORT", "message": "SKILL.md body must provide actionable instructions"})
        else:
            passes.append("body contains actionable instructions")

        # Strip fenced code blocks and inline code when checking for raw unguarded Codex macros
        non_code_body = re.sub(r"```[\s\S]*?```", "", body)
        non_code_body = re.sub(r"`[^`]+`", "", non_code_body)
        if "$ARGUMENTS" in non_code_body:
            cross_agent_warnings.append({
                "code": "XAGENT_ARGUMENTS_MACRO",
                "message": "Raw $ARGUMENTS macro used outside documentation code spans",
            })
        if re.search(r"(^|\s)!`", body):
            cross_agent_warnings.append({
                "code": "XAGENT_BANG_CMD",
                "message": "Client-specific !`cmd` inline execution syntax detected",
            })

    return {
        "skill": skill_name,
        "path": str(skill_dir),
        "status": "PASS" if not errors else "FAIL",
        "errors": errors,
        "warnings": warnings,
        "cross_agent_warnings": cross_agent_warnings,
        "passes": passes,
    }


def validate_path(target: Path) -> dict[str, Any]:
    dirs = _discover_skill_dirs(target)
    if not dirs:
        return {
            "ok": False,
            "skills_checked": 0,
            "error_count": 1,
            "warning_count": 0,
            "cross_agent_warning_count": 0,
            "results": [validate_skill_dir(target)],
        }
    results = [validate_skill_dir(d) for d in dirs]
    err_cnt = sum(len(r["errors"]) for r in results)
    warn_cnt = sum(len(r["warnings"]) for r in results)
    xwarn_cnt = sum(len(r["cross_agent_warnings"]) for r in results)
    return {
        "ok": err_cnt == 0,
        "skills_checked": len(results),
        "error_count": err_cnt,
        "warning_count": warn_cnt,
        "cross_agent_warning_count": xwarn_cnt,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UBBot Skill Validator Engine (P11)")
    parser.add_argument("target", type=Path, help="Path to a single skill directory or skills/ root")
    args = parser.parse_args(argv)
    report = validate_path(args.target)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
