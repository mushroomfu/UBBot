# SPDX-License-Identifier: MulanPSL-2.0
"""Read-only W03 source evidence. No compiler, supplied verdict or code execution."""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import stat
from pathlib import Path


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _digest(obj):
    return _sha(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _plain(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    _check(kind(info.st_mode) and not getattr(info, "st_file_attributes", 0)
           & stat.FILE_ATTRIBUTE_REPARSE_POINT, "regular_local_source_required")
    return path


def _files(folder):
    for path in _plain(folder, True).iterdir():
        if stat.S_ISDIR(path.lstat().st_mode):
            yield from _files(path)
        else:
            yield _plain(path)


def _unique(pairs):
    result = dict(pairs)
    _check(len(result) == len(pairs), "unique_metadata_fields")
    return result


def _read(root, report, patch, findings, normalize):
    """Read each file once. Only paths enumerated under the two trees are opened."""
    _plain(root, True)
    raw = _plain(root / "existing_findings.json").read_bytes()
    meta = json.loads(raw, object_pairs_hook=_unique)
    _check(isinstance(meta, dict) and isinstance(meta.get("claims"), list)
           and all(isinstance(c, dict) for c in meta["claims"]), "prior_claims")
    prior, target = meta.get("prior_verdict_version"), meta.get("current_target_version")
    _check(target == report["source_commit"] and meta.get("prior_author_session_id")
           == report["reviewer_session_id"], "matching_commit_and_author")
    originals = {c["id"]: c for c in normalize(meta["claims"])}
    _check(all(c.get("prior_version") == prior and originals.get(c.get("id")) == c
               for c in findings), "matching_prior_claims")
    reads = {"existing_findings.json": _sha(raw)}
    trees, sources = {}, {}
    revisions = _plain(root / "revisions", True)
    for label, version in (("v1", prior), ("v2", target)):
        folder = revisions / label
        paths = {p.relative_to(folder).as_posix(): p for p in _files(folder)}
        tree = hashlib.sha256()
        files = sources[label] = {}
        for name in sorted(paths):
            _check("\\" not in name and ":" not in name and not re.search(r"[\x00-\x1f]", name),
                   "canonical_source_path")
            data = paths[name].read_bytes()
            tree.update(name.encode() + b"\0" + data + b"\0")
            reads[f"revisions/{label}/{name}"] = _sha(data)
            files[name] = data
        trees[label] = tree.hexdigest()
        _check(isinstance(version, str) and re.fullmatch(label + r"-[0-9a-f]{8,64}", version)
               and trees[label].startswith(version[3:]), f"matching_{label}_tree")
    old, new = sources.values()
    _check(old.keys() == new.keys(), "paired_source_files")
    rebuilt = []
    for name in sorted(old):
        if old[name] != new[name]:
            sides = [files[name].decode("utf-8").replace("\r\n", "\n").splitlines(True)
                     for files in (old, new)]
            rebuilt.extend(difflib.unified_diff(*sides, "a/" + name, "b/" + name))
    _check("".join(rebuilt) == patch, "matching_revision_diff")
    return sources, reads, trees, {"v1": prior, "v2": target}


# Limited C source grammar. Preserve offsets through comment and literal removal.
_ID = r"[A-Za-z_]\w*"
_CALL = rf"\b({_ID})\s*\(\s*\)"
_TOKEN = re.compile(r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'""", re.S)


def _mask(text, literals=True):
    def replace(m):
        if not literals and m[0][0] != "/":
            return m[0]
        return re.sub(r"[^\n]", " ", m[0])
    return _TOKEN.sub(replace, text)


def _function(code, name):
    # Restrict to a single, complete top-level definition.
    pattern = rf"(?m)^[ \t]*(?:{_ID}[ \t*]+)+{re.escape(name)}\s*\([^;{{}}]*\)\s*\{{"
    matches = list(re.finditer(pattern, code))
    _check(len(matches) == 1, "unique_function_definition")
    start = matches[0].start()
    begin = matches[0].end()
    depth = 1
    for i in range(begin, len(code)):
        depth += (code[i] == "{") - (code[i] == "}")
        if not depth:
            return start, begin, i
    raise ValueError("complete_function_body")


def _lines(code, start, end):
    return code.count("\n", 0, start) + 1, code.count("\n", 0, end) + 1


def _reference(label, path, data, version, bounds, symbol):
    first, last = bounds
    lines = data.split(b"\n")
    while first < last and lines[last - 1].strip() in (b"", b"{", b"}"):
        last -= 1
    region = b"\n".join(lines[first - 1:last]) + (b"\n" if last < len(lines) else b"")
    return dict(path=f"revisions/{label}/{path}", version=version, symbol=symbol,
                start_line=first, end_line=last, sha256=_sha(data), range_sha256=_sha(region))


def _proposition(statement):
    # Parse a whole assertion to operands, never infer a verdict from prose.
    s = re.sub(r"\s+", " ", statement).strip().rstrip(".")
    s = re.sub(r"^(?:In|On) v2, ", "", s)
    ret = re.fullmatch(rf"(?:When|If) (.+?), {_CALL} returns (\d+|{_ID})(, causing [^.!?]+)?", s)
    if ret:
        return "guarded_return", ret.groups()
    rows = re.fullmatch(rf"{_CALL} (outputs only [\w -]+ and )?"
                        rf"(skips printing|does not print|omits|prints) (?:the )?"
                        rf"(?:human-readable )?(?:per-[\w-]+ )?"
                        rf"rows from ({_ID})", s)
    if rows:
        return "table_output", rows.groups()
    call = re.fullmatch(rf"{_CALL} (calls|does not call) {_CALL}", s)
    if call:
        return "direct_call", call.groups()
    return ("external_observation" if not re.search(_CALL, s) else "unresolved_behavior"), ()


def _value(expr):
    if re.fullmatch(r"0|[1-9]\d*", expr):
        return int(expr)
    maximum = re.fullmatch(r"U(8|16|32|64)_MAX", expr)
    _check(maximum, "resolved_return_constant")
    return (1 << int(maximum[1])) - 1


def _guarded(body, args):
    conditions, _, expected, consequence = args
    facts = []
    compact = re.sub(r"\s+", "", body)
    offsets = [i for i, ch in enumerate(body) if not ch.isspace()]
    for condition in conditions.split(" or "):
        empty = re.fullmatch(rf"({_ID}) is empty", condition)
        null = re.fullmatch(rf"({_ID}(?:->\w+)*) is NULL", condition)
        _check(empty or null, "recognized_condition")
        test = (rf"list_empty\(&{empty[1]}\)" if empty
                else rf"(?:!{null[1]}|{null[1]}==NULL)")
        guards = list(re.finditer(rf"if\({test}\)", compact))
        _check(len(guards) == 1, "unique_guard")
        prefix = compact[:guards[0].start()]
        _check("{" not in prefix and "}" not in prefix
               and not re.search(r"\b(?:else|goto|switch|for|while)\b", body)
               and not re.search(r"(?:^|;)return", prefix)
               and (not prefix or prefix.endswith(";")), "unambiguous_guard")
        # Keep the token boundary between return and the expression.
        after = offsets[guards[0].end() - 1] + 1
        result = re.match(r"\s*(?:\{\s*)?return\s+(\w+)\s*;", body[after:])
        _check(result, "direct_guard_return")
        facts.append((condition, result[1]))
    matches = [_value(value) == _value(expected) for _, value in facts]
    detail = ", ".join(f"{test} -> {v}" for test, v in facts)
    _check(all(matches) or not any(matches), "consistent_branch_results")
    if all(matches) and consequence:
        return "insufficient", detail, ["caller_behavior_evidence"]
    return ("support" if all(matches) else "reject"), detail, []


def _rows(code, body, original, args):
    _, compound, verb, table = args
    # A non-empty array, an indexed loop and an actual formatted write must agree.
    declaration = rf"\b{table}\s*\[\s*\]\s*=\s*\{{\s*\{{[^{{}}]*\w[^{{}}]*\}}"
    _check(len(re.findall(declaration, code)) == 1, "nonempty_array_initializer")
    loop = re.search(rf"for\s*\(\s*(?P<i>{_ID})\s*=\s*0\s*;\s*(?P=i)\s*<\s*"
                     rf"ARRAY_SIZE\s*\(\s*{table}\s*\)\s*;\s*(?P=i)\+\+\s*\)\s*\{{?\s*"
                     rf"(?:{_ID}\s*\+=\s*)?(sysfs_emit_at|sysfs_emit|printf)\s*\(", body)
    _check(loop and len(re.findall(r"\bfor\s*\(", body)) == 1, "indexed_output_loop")
    prefix = body[:loop.start()]
    prefix = re.sub(rf"\bif\s*\(\s*({_ID})\s*<\s*0\s*\)\s*return\s+\1\s*;", "", prefix)
    _check(not re.search(r"\b(if|while|goto|return|switch|do|break)\b|[{}]", prefix),
           "unconditional_output_path")
    end = body.find(";", loop.end())
    _check(end >= 0, "complete_formatted_write")
    operands = original[loop.end():end]
    before = {"sysfs_emit_at": 2, "sysfs_emit": 1, "printf": 0}[loop[2]]
    _check(re.fullmatch(rf'(?:\s*{_ID}\s*,){{{before}}}\s*"[^"%]*%s[^"]*"\s*,\s*'
                        rf'{table}\s*\[\s*{loop["i"]}\s*\](?:\.{_ID})?\s*(?:,.*)?\s*\)',
                        operands, re.S), "indexed_format_argument")
    _check(not compound or verb != "prints", "remaining_output_assertions")
    return ("support" if verb == "prints" else "reject"), (
        f"{loop[2]} formats {table}[{loop['i']}] inside the ARRAY_SIZE({table}) loop"), []


def _evaluate(code, text, span, category, args):
    _, begin, end = span
    body = code[begin:end]
    if category == "guarded_return":
        return _guarded(body, args)
    if category == "table_output":
        return _rows(code, body, _mask(text, literals=False)[begin:end], args)
    if category == "direct_call":
        _, verb, callee = args
        called = re.search(rf"(?:^|;)\s*{callee}\s*\(\s*\)\s*;", body)
        _check(called and not re.search(r"\b(if|goto|return|for|while|switch)\b|[{}]",
                                        body[:called.start()]), "direct_call_statement")
        return ("support" if verb == "calls" else "reject"), f"direct call to {callee}()", []
    raise ValueError("independent_behavior_evidence")


def _inspect(finding, refs, sources, versions):
    path, statement = finding.get("file"), finding.get("statement")
    _check(isinstance(path, str) and path.endswith(".c") and isinstance(statement, str)
           and statement.strip(), "scoped_c_statement")
    category, args = _proposition(statement)
    calls = list(dict.fromkeys(re.findall(_CALL, statement)))
    scope = finding.get("suspected_scope", "").partition(":")[2]
    names = calls[:1] if args else calls
    if not names:
        names = re.findall(_ID, scope)[:1]
    _check(names and re.search(rf"\b{names[0]}\b", scope), "matching_scope_symbol")
    observations = {}
    for label, files in sources.items():
        _check(path in files, "paired_source_anchor")
        data = files[path]
        text = data.decode("utf-8")
        code = _mask(text)
        _check(not re.search(r"\\\r?\n", text)
               and not re.search(r"(?m)^\s*#\s*(?:if|else|elif|undef|error)", code)
               and not re.search(r"""["']|/\*|\x00""", code), "unambiguous_c_source")
        for name in names:
            if calls:
                span = _function(code, name)
                bounds = _lines(code, span[0], span[2])
            else:
                uses = list(re.finditer(rf"\b{name}\b", code))
                _check(uses, "source_symbol_reference")
                for use in uses:
                    bounds = _lines(code, use.start(), use.end())
                    refs.append(_reference(label, path, data, versions[label], bounds, name))
                continue
            refs.append(_reference(label, path, data, versions[label], bounds, name))
        if args:
            macros = set(re.findall(r"(?m)^\s*#\s*define\s+(\w+)", code))
            operands = set(re.findall(_ID, statement))
            operands.update({"list_empty", "ARRAY_SIZE", "sysfs_emit_at", "sysfs_emit", "printf"})
            operands.update(re.findall(r"\bU\d+_MAX\b", code[span[1]:span[2]]))
            _check(not macros.intersection(operands), "unshadowed_operands")
            if category == "table_output":
                table = args[-1]
                initializer = re.search(rf"\b{table}\s*\[\s*\]\s*=\s*\{{[^;]+?\}}\s*;", code)
                if initializer:
                    bounds = _lines(code, initializer.start(), initializer.end())
                    refs.append(_reference(label, path, data, versions[label], bounds, table))
            try:
                observations[label] = _evaluate(code, text, span, category, args)
            except ValueError as exc:
                if label == "v2":
                    raise
                # An older implementation can have a different control structure.
                # Cite it without inferring an old result from the target tree.
                observations[label] = ("insufficient", f"unresolved ({exc})", [str(exc)])
    if not args:
        need = ("external_observation_or_contract" if not calls
                else "independent_behavior_or_callgraph_evidence")
        return "insufficient", f"Read both revisions for {', '.join(names)}. Source alone does not establish the full assertion.", [need]
    verdict, detail, missing = observations["v2"]
    return verdict, f"Static source only. v1: {observations['v1'][1]}. v2: {detail}.", missing


def _binding(report):
    receipt = report["session_receipt"]
    return _digest({"receipt": {k: v for k, v in receipt.items() if k != "source_binding_sha256"},
                    "verdicts": report["verdicts"]})


def verify_source_binding(report):
    """Check receipt consistency after transport. This is not a signature."""
    receipt = report.get("session_receipt")
    if not (report.get("source_bundle_verified") and report.get("session_receipt_verified")
            and report.get("independent_session") and isinstance(receipt, dict)):
        return False
    keys = {"change_id": "bound_change_id", "reviewer_session_id": "excluded_reviewer_session_id",
            "recheck_session_id": "recheck_session_id", "source_commit": "source_commit",
            "patch_sha256": "patch_sha256"}
    return (all(report.get(k) and report[k] == receipt.get(v) for k, v in keys.items())
            and report["recheck_session_id"] != report["reviewer_session_id"]
            and isinstance(report.get("verdicts"), list)
            and receipt.get("source_binding_sha256") == _binding(report))


def apply_versioned_sources(report, root, patch, findings, normalize, extra_materials):
    """Fail closed on incomplete or conflicting inputs, including legacy verdict overrides."""
    receipt = report.get("session_receipt")
    error = None
    try:
        _check(receipt and report["independent_session"], "independent_worker_session")
        _check(report["patch_valid"] and report["change_id"].strip(), "valid_change_and_patch")
        sources, reads, trees, versions = _read(root, report, patch, findings, normalize)
        receipt["read_materials_sha256"].update(reads)
        receipt.update(source_versions=versions, source_tree_sha256=trees,
                       source_root=str(root), findings_sha256=_digest(findings))
    except (OSError, UnicodeError, TypeError, KeyError, AttributeError, json.JSONDecodeError):
        error = "readable_versioned_source_bundle"
    except ValueError as exc:
        error = str(exc)
    for row, finding in zip(report["verdicts"], findings):
        refs = []
        statement = finding.get("statement")
        category = _proposition(statement)[0] if isinstance(statement, str) else "unclassified"
        try:
            _check(not error, error)
            verdict, reason, missing = _inspect(finding, refs, sources, versions)
            _check(not extra_materials, "unmixed_source_evidence")
            _check(row["verdict"] in ("insufficient", verdict), "reconciled_patch_and_source")
            _check(not finding.get("category") or finding["category"] == category,
                   "matching_claim_category")
            if "line" in finding:
                _check(type(finding["line"]) is int and any(
                    r["version"] == versions["v2"] and r["start_line"] <= finding["line"] <= r["end_line"]
                    for r in refs), "matching_claim_line")
            complete = True
        except (ValueError, TypeError, AttributeError) as exc:
            verdict, missing, complete = "insufficient", [str(exc) or "validated_source_context"], False
            reason = f"Cannot establish the claim from paired sources. Required: {missing[0]}."
        checked = [f"patch:{report['patch_sha256']}"]
        location = "unresolved"
        for ref in refs:
            cite = f"{ref['path']}:{ref['start_line']}-{ref['end_line']}"
            checked.append(cite)
            if location == "unresolved" and ref["path"].startswith("revisions/v2/"):
                location = cite
        row.update(category=category, source_evidence=refs, evidence_location=location,
                   checked_materials=checked, missing_materials=missing, rationale=reason,
                   evidence_complete=complete, verdict=verdict)
    report["source_bundle_verified"] = not error
    if receipt and not error:
        receipt["source_binding_sha256"] = _binding(report)
