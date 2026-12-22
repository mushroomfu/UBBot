#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Template-Driven Public Commit Log Converter (P08 / U10 / §5.4).

Replaces hardcoded internal prefixes with user-configurable YAML templates.
- Unfolds RFC 2822 headers
- Preserves original From: author, all Signed-off-by trailers, and unified diff bytes
- Flags missing required template fields cleanly without fabricating facts
- Never modifies the source patch file in-place
- Pipes output directly into engines/patch_engine.py:validate_patch
"""
from __future__ import annotations

import re
from pathlib import Path
from string import Formatter
from typing import Any

import yaml

from engines.patch_engine import parse_patch_mail, unfold_rfc2822_headers, validate_patch


def convert_commit_log(
    patch_text: str,
    template_cfg: dict[str, Any],
    *,
    field_overrides: dict[str, str] | None = None,
    target_repo: str = "openeuler/kernel",
) -> dict[str, Any]:
    headers = unfold_rfc2822_headers(patch_text)
    sender = headers.get("from", "")
    try:
        source = parse_patch_mail(patch_text)
    except (OSError, ValueError) as exc:
        return {
            "ok": False, "status": "validation_failed", "template_id": template_cfg.get("template_id"),
            "missing_fields": [], "converted_patch": None, "source_modified": False,
            "patch_validation": {"ok": False, "errors": [f"cannot parse patch mail: {exc}"]},
        }
    clean_subject = re.sub(r"^\[PATCH[^\]]*\]\s*", "", source.subject).strip()

    # Extract key: value pairs from body and subject
    extracted: dict[str, str] = {}
    # Support optional "[MODULE] summary" or "type(module): summary" in subject
    m_bracket = re.match(r"^\[([A-Za-z0-9_-]+)\]\s*(.+)$", clean_subject)
    m_conv = re.match(r"^[a-z]+\(([A-Za-z0-9_-]+)\):\s*(.+)$", clean_subject)
    if m_bracket:
        extracted["module"] = m_bracket.group(1)
        extracted["summary"] = m_bracket.group(2).strip()
    elif m_conv:
        extracted["module"] = m_conv.group(1)
        extracted["summary"] = m_conv.group(2).strip()
    elif clean_subject:
        extracted["summary"] = clean_subject

    strip_keys = {k.lower() for k in (template_cfg.get("strip_fields") or [])}
    field_map = {k.lower().replace("-", "_"): v for k, v in (template_cfg.get("field_mapping") or {}).items()}
    preserved_body_lines: list[str] = []
    formats = [template_cfg["title_format"], *(template_cfg.get("metadata_block") or [])]
    rendered_keys = {key for fmt in formats for _, key, _, _ in Formatter().parse(fmt) if key}

    for line in source.body.split("\n"):
        kv = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if kv:
            k_raw, v_raw = kv.group(1), kv.group(2).strip()
            k_norm = k_raw.lower().replace("-", "_")
            if k_raw.lower() in strip_keys:
                continue
            target_key = field_map.get(k_norm, k_norm)
            extracted[target_key] = v_raw
            if target_key in rendered_keys:
                continue
        # Keep unmapped prose and trailers in place. Moving text that looks
        # like a sign-off to the end can turn it into a new Git trailer.
        preserved_body_lines.append(line)

    if field_overrides:
        for k, v in field_overrides.items():
            if v is not None and str(v).strip() != "":
                extracted[k] = str(v).strip()

    required = list(template_cfg.get("required_fields") or [])
    missing = [f for f in required if not extracted.get(f)]
    if missing:
        return {
            "ok": False,
            "status": "missing_required_fields",
            "template_id": template_cfg.get("template_id"),
            "missing_fields": missing,
            "converted_patch": None,
            "patch_validation": None,
            "source_modified": False,
        }

    new_subject = template_cfg["title_format"].format(**extracted)
    meta_lines = [line.format(**extracted) for line in (template_cfg.get("metadata_block") or [])]
    sep = template_cfg.get("separator")

    out_lines = [f"From: {sender}"]
    if source.date:
        out_lines.append(f"Date: {source.date}")
    out_lines.extend([f"Subject: [PATCH] {new_subject}", ""])
    if sender != source.author:
        # git format-patch --from puts the real author before the message.
        out_lines.extend([f"From: {source.author}", ""])
    body_text = "\n".join(preserved_body_lines).strip("\n")
    if meta_lines and body_text:
        # A mail patch divider here would discard the entire remaining log.
        if sep and not re.match(r"^---(?:\s|$)", sep):
            meta_lines.append(sep)
        meta_lines.append("")
    expected_body = "\n".join([*meta_lines, body_text]).strip("\n")
    diff_section = source.patch
    if diff_section.startswith("diff --git "):
        diff_section = "---\n" + diff_section
    converted = "\n".join([*out_lines, expected_body, ""]) + diff_section
    pval = validate_patch(converted, target_repo=target_repo)
    if pval["ok"]:
        try:
            result = parse_patch_mail(converted)
            if result.author != source.author or result.signed_off_by != source.signed_off_by:
                pval["errors"].append("conversion changed the Git author or ordered Signed-off-by trailers")
            if result.body != expected_body or result.patch != diff_section:
                pval["errors"].append("conversion changed the Git message or patch boundary")
        except (OSError, ValueError) as exc:
            pval["errors"].append(f"cannot verify converted mail: {exc}")
        pval["ok"] = not pval["errors"]
    return {
        "ok": pval["ok"],
        "status": "converted" if pval["ok"] else "validation_failed",
        "template_id": template_cfg.get("template_id"),
        "missing_fields": [],
        "converted_patch": converted,
        "patch_validation": pval,
        "source_modified": False,
    }


def load_template(path: Path) -> dict[str, Any]:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))
