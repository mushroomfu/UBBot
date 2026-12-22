"""Shared per-Requirement SPEC parser and validator."""
import re
RFC2119_RE = re.compile(r"\b(MUST|MUST NOT|SHALL|SHALL NOT|SHOULD|SHOULD NOT|MAY)\b")
_BH_H1_RE = re.compile(r"^#\s+\S")
_BH_H2_RE = re.compile(r"^##\s+(.*?)\s*$")
_BH_H3_RE = re.compile(r"^###\s+(.*?)\s*$")
_BH_REQUIREMENT_RE = re.compile(r"^Requirement:\s*(.*?)\s*$")
_BH_SCENARIO_RE = re.compile(r"^Scenario:\s*(.*?)\s*$")
_BH_GWT_RE = {kw: re.compile(rf"^{kw}\s+\S", re.MULTILINE) for kw in ("Given", "When", "Then")}



def visible_structure(text):
    """One fence-aware structural view, preserving every original offset.

    Backtick/tilde fences may be indented up to three spaces. A close uses
    the same character, at least the opening length, and no trailing info.
    Fenced content is retained in the original document but has no structural
    headings/keywords in this view. An unterminated fence is an input error.
    """
    out, errors = [], []
    fence = None
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        plain = line.rstrip('\r\n')
        match = re.match(r'^[ ]{0,3}(`{3,}|~{3,})(.*)$', plain)
        hidden = fence is not None
        if fence is None and match:
            marker, info = match.groups()
            if marker[0] != '`' or '`' not in info:
                fence = (marker[0], len(marker), number)
                hidden = True
        elif fence is not None and match:
            marker, tail = match.groups()
            if marker[0] == fence[0] and len(marker) >= fence[1] and not tail.strip():
                fence = None
        out.append(''.join(c if c in '\r\n' else ' ' for c in line) if hidden else line)
    if fence is not None:
        errors.append(f'unclosed {fence[0] * fence[1]} fence opened at line {fence[2]}')
    return ''.join(out), errors

def _parse_behavior_spec(text):
    """Parse a behavior spec into structure for per-item validation.

    Returns (title_count, purpose_body_lines, requirements, structural_errors).
    requirements: [{"name", "intro": [lines], "scenarios": [{"name", "body": [lines]}]}]
    Content inside fenced code blocks is ignored for heading detection.
    """
    title_count = 0
    purpose_lines = []
    requirements = []
    visible, structural = visible_structure(text.removeprefix('\ufeff'))
    current_req = None
    current_scen = None
    section = None  # "purpose" | "requirement" | "other"
    for line in visible.splitlines():
        if _BH_H3_RE.match(line):
            rest = _BH_H3_RE.match(line).group(1)
            m = _BH_SCENARIO_RE.match(rest)
            if m:
                if current_req is None:
                    structural.append(f"Scenario 不属于任何 Requirement: {m.group(1)!r}")
                    section = "other"
                    current_scen = None
                    continue
                if not m.group(1):
                    structural.append("Scenario 名称为空")
                current_scen = {"name": m.group(1), "body": []}
                current_req["scenarios"].append(current_scen)
                continue
            # 非 Scenario 的 H3：归属当前 requirement intro（宽容处理）
            current_scen = None
            if current_req is not None:
                current_req["intro"].append(line)
            continue
        if _BH_H2_RE.match(line) and not _BH_H1_RE.match(line):
            rest = _BH_H2_RE.match(line).group(1)
            current_scen = None
            m = _BH_REQUIREMENT_RE.match(rest)
            if rest.strip().lower() == "purpose":
                section = "purpose"
                current_req = None
            elif m is not None:
                section = "requirement"
                current_req = {"name": m.group(1), "intro": [], "scenarios": []}
                requirements.append(current_req)
            else:
                section = "other"
                current_req = None
            continue
        if _BH_H1_RE.match(line):
            title_count += 1
            section = None
            current_req = None
            current_scen = None
            continue
        # 正文行
        if section == "purpose":
            purpose_lines.append(line)
        elif current_scen is not None:
            current_scen["body"].append(line)
        elif current_req is not None:
            current_req["intro"].append(line)
    return title_count, purpose_lines, requirements, structural


def _validate_spec_text(text):
    """Per-item behavior spec validation. Returns a list of problem descriptions."""
    title_count, purpose_lines, requirements, errs = _parse_behavior_spec(text)
    if title_count == 0:
        errs.append("缺 title")
    elif title_count > 1:
        errs.append(f"顶层标题必须恰好一个（发现 {title_count} 个）")
    if not any(ln.strip() for ln in purpose_lines):
        errs.append("缺 Purpose 内容")
    if not requirements:
        errs.append("缺 Requirement")
    seen = {}
    for req in requirements:
        name = req["name"] or "<空名称>"
        if not req["name"]:
            errs.append("Requirement 名称为空")
        if name in seen:
            errs.append(f"Requirement 名称重复: {name}")
        seen[name] = True
        intro = "\n".join(req["intro"])
        if not RFC2119_RE.search(intro):
            errs.append(f"Requirement {name} 正文缺 RFC2119 keyword（MUST/SHALL/SHOULD/MAY）")
        if not req["scenarios"]:
            errs.append(f"Requirement {name} 缺 Scenario")
        for scen in req["scenarios"]:
            scen_name = scen["name"] or "<空名称>"
            body = "\n".join(scen["body"])
            missing = [kw for kw, rx in _BH_GWT_RE.items() if not rx.search(body)]
            if missing:
                errs.append(
                    f"Requirement {name} / Scenario {scen_name} 缺 {', '.join(missing)}"
                )
    return errs
