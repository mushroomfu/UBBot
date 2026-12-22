#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Public On-Demand Independent Recheck Component (P09 / U17 / W03).

Exported from ub_sdk/logic-vuln-pipeline for delivery with openeuler/UBBot.
Requires zero private repository access or full logic installation.
Invoked strictly on-demand via W02 `code-review`; W03 is never a standalone entrypoint.

Guarantees:
- Independent session enforcement (missing or same session -> labeled `self_check`)
- Explicit 3-way verdicts: `support`, `reject`, `insufficient`
- Unified-diff hunk parsing with comment-stripped effective-code analysis
- Binds every verdict to `source_commit` + `patch_sha256`
- Automatically marks prior verdicts `stale` when `source_commit` or `patch_sha256` changes
"""
from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path, PurePosixPath
from typing import Any

COMPONENT_VERSION = "1.0.0-preview.1"
ALLOWED_VERDICTS = ("support", "reject", "insufficient")
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_META_DIFF_PREFIXES = (
    "Binary files ",
    "GIT binary patch",
    "rename from ",
    "rename to ",
    "copy from ",
    "copy to ",
    "new file mode ",
    "deleted file mode ",
    "old mode ",
    "new mode ",
)

_HUNK_HEADER_RE = re.compile(
    r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@(.*)$"
)
_DIFF_GIT_RE = re.compile(r"^diff --git\s+(?:\"([^\"]+)\"|(\S+))\s+(?:\"([^\"]+)\"|(\S+))$")

_HASH_COMMENT_EXTS = frozenset({
    ".py", ".pyi", ".sh", ".bash", ".zsh", ".yaml", ".yml", ".toml",
    ".ini", ".cfg", ".conf", ".rb", ".pl", ".r", ".mk",
})
_C_LIKE_EXTS = frozenset({
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx",
    ".java", ".js", ".jsx", ".ts", ".tsx", ".go", ".rs", ".cs", ".swift", ".kt", ".css",
})
_C_HEADER_EXTS = frozenset({".h", ".hpp", ".hh", ".hxx"})
_C_SOURCE_EXTS = frozenset({".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".hh", ".hxx"})
_C_KEYWORDS = frozenset({
    "if", "else", "for", "while", "do", "switch", "case", "default", "return",
    "break", "continue", "goto", "sizeof", "typeof", "__typeof__", "alignof",
    "typedef", "struct", "union", "enum", "extern", "static", "inline",
    "__inline", "__inline__", "__always_inline", "register", "auto", "restrict",
})
_C_TYPE_WORDS = frozenset({
    "void", "char", "short", "int", "long", "float", "double", "signed", "unsigned",
    "bool", "_Bool", "const", "volatile", "restrict", "struct", "union", "enum",
    "size_t", "ssize_t", "ptrdiff_t", "intptr_t", "uintptr_t",
    "int8_t", "int16_t", "int32_t", "int64_t",
    "uint8_t", "uint16_t", "uint32_t", "uint64_t",
    "u8", "u16", "u32", "u64", "s8", "s16", "s32", "s64",
    "__u8", "__u16", "__u32", "__u64", "__s8", "__s16", "__s32", "__s64",
    "__le16", "__le32", "__le64", "__be16", "__be32", "__be64",
    "atomic_t", "dma_addr_t", "phys_addr_t", "gfp_t", "off_t", "loff_t",
})

_COMPAT_CATEGORIES = frozenset({
    "public_interface_compatibility",
    "api_compatibility",
    "abi_compatibility",
    "cli_compatibility",
    "interface_compatibility",
    "compatibility",
    "breaking_change",
    "public_api",
    "public_abi",
    "public_cli",
})
_DOC_ONLY_CATEGORIES = frozenset({"docs", "documentation", "comment", "comments"})

_EVIDENCE_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "into", "onto", "that", "this", "was", "were",
    "are", "not", "but", "has", "have", "had", "can", "may", "will", "all", "any",
    "some", "each", "every", "both", "other", "same", "different", "new", "old",
    "does", "did", "should", "would", "could", "must", "been", "being", "only",
    "still", "already", "instead", "without", "when", "where", "which", "while",
    "about", "after", "before", "under", "over", "than", "then", "also", "more", "less",
    "removed", "remove", "removing", "removal", "renamed", "rename", "renaming",
    "deleted", "delete", "deleting", "deletion", "changed", "change", "changes",
    "changing", "dropped", "drop", "dropping", "missing", "broken", "breaks", "breaking",
    "added", "add", "adding", "addition", "kept", "keep", "keeping", "preserved",
    "preserve", "preserving", "modified", "modify", "modifying", "modification",
    "updated", "update", "updating", "replaced", "replace", "replacing",
    "reordered", "reorder", "reordering", "order", "ordering",
    "field", "fields", "param", "params", "parameter", "parameters",
    "arg", "args", "argument", "arguments", "key", "keys", "column", "columns",
    "flag", "flags", "option", "options", "function", "functions", "method", "methods",
    "symbol", "symbols", "struct", "union", "enum", "macro", "macros", "header",
    "headers", "file", "files", "line", "lines", "patch", "diff", "hunk", "hunks",
    "public", "interface", "interfaces", "api", "abi", "cli", "compat", "compatibility",
    "incompatible", "compatible", "backward", "backwards", "forward",
    "return", "returns", "returning", "type", "types", "value", "values",
    "dict", "json", "yaml", "csv", "xml", "format", "row", "rows", "output", "input",
    "signature", "signatures", "count", "export", "exports", "exported",
    "required", "optional", "positional", "keyword", "default", "defaults",
    "needs", "need", "trace", "runtime", "context", "caller", "callers",
    "client", "clients", "code", "data", "text", "string", "strings", "number",
    "numbers", "list", "array", "object", "map", "set", "class", "module", "package",
    "variable", "constant", "attribute", "property", "member", "members",
    "behavior", "behaviour", "arithmetic", "logic", "semantic", "semantics",
    "internal", "external", "implementation", "calculation", "computation",
    "result", "results", "response", "request", "payload", "schema",
    "contract", "contracts", "invariant", "invariants",
    "fabricated", "invalid", "error", "warning", "bug", "perf", "check",
    "claim", "claimed", "finding", "issue", "problem", "defect", "regression",
    "used", "using", "uses", "called", "calling", "calls", "takes", "taking",
    "passed", "passing", "causes", "causing", "affects", "affecting", "impact", "impacts",
    "vague", "unspecified", "general", "local",
})
_QUOTED_ACTION_STOPWORDS = frozenset({
    "removed", "remove", "deleted", "delete", "renamed", "rename", "changed", "change",
    "modified", "modify", "missing", "dropped", "drop", "breaking", "incompatible",
    "compatible", "preserved", "preserve", "added", "add", "updated", "update",
    "replaced", "replace",
})
_FILE_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_/-])[A-Za-z0-9_./-]+\.(?:py|pyi|c|h|cc|cpp|cxx|hpp|hh|hxx|go|rs|js|jsx|ts|tsx|java|sh|md|json|yaml|yml|toml|txt|csv|xml)\b"
)

_DICT_KEY_RE = re.compile(r"""(["'])([A-Za-z_][A-Za-z0-9_.-]*)\1\s*:""")
_ESCAPED_JSON_KEY_RE = re.compile(r"""\\"([A-Za-z_][A-Za-z0-9_.-]*)\\"\s*:""")
_CLI_FLAG_RE = re.compile(r"""(?:["']|^|[\s(,=])(--[A-Za-z0-9][A-Za-z0-9_-]*)(?:["']|$|[\s),=:])""")
_PY_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\((.*)\)\s*(?:->\s*[^:]+)?\s*:")
_PY_ALL_RE = re.compile(r"^__all__\s*(?::[^=]+)?\+?=\s*(.*)$")
_PY_CONST_RE = re.compile(r"^([A-Z][A-Z0-9_]{1,})\s*(?::[^=]+)?=(?!=)\s*(.*)$")
_PY_KEYWORDS = frozenset({
    "False", "None", "True", "and", "as", "assert", "async", "await", "break",
    "class", "continue", "def", "del", "elif", "else", "except", "finally",
    "for", "from", "global", "if", "import", "in", "is", "lambda", "nonlocal",
    "not", "or", "pass", "raise", "return", "try", "while", "with", "yield",
})
_ADDITIVE_IMPORT_RE = re.compile(
    r"^\s*(?:import\s+[A-Za-z_]|from\s+[A-Za-z_.][A-Za-z0-9_.]*\s+import\s+|#\s*include\b)"
)
_EXPORT_SYMBOL_RE = re.compile(r"\bEXPORT_SYMBOL(?:_GPL|_NS|_NS_GPL)?\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)")
_C_MACRO_RE = re.compile(r"^\s*#\s*define\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+(.*))?$")
_C_FUNC_RE = re.compile(
    r"^\s*([A-Za-z_][^=;{}().,!|?:+-]*?(?:\s+|\*+\s*|&+\s*))([A-Za-z_][A-Za-z0-9_]*)\s*\(([^;{}]*)\)\s*(?:;|{|\s*$)"
)
_C_FIELD_RE = re.compile(
    r"^\s*((?:(?:const|volatile|unsigned|signed|struct\s+[A-Za-z_]\w*|enum\s+[A-Za-z_]\w*|union\s+[A-Za-z_]\w*|[A-Za-z_]\w*)(?:\s*\*+\s*|\s+))+)([A-Za-z_][A-Za-z0-9_]*)(\s*(?:\[[^\]]*\])*\s*(?::\s*\d+\s*)?);\s*$"
)
_C_FUNCPTR_FIELD_RE = re.compile(
    r"^\s*([^(;]+?)\(\s*\*\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)\s*\(([^;]*)\)\s*;\s*$"
)
_C_ENUM_ITEM_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:=\s*([^,{}]+?))?\s*,?\s*$")
_LIST_HEADER_ASSIGN_RE = re.compile(
    r"\b(?:columns|headers|fieldnames|fields|keys|writerow|dictwriter)\b", re.IGNORECASE
)
_QUOTED_IDENT_RE = re.compile(r"""(["'])([A-Za-z_][A-Za-z0-9_.-]*)\1""")


def compute_patch_digest(patch_text: str) -> str:
    return hashlib.sha256(patch_text.encode("utf-8")).hexdigest()


def _normalize_path(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    value = raw.split("\t", 1)[0].strip()
    if not value:
        return ""
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        value = value[1:-1]
    value = value.replace("\\", "/")
    if value == "/dev/null":
        return "/dev/null"
    if value.startswith("a/") or value.startswith("b/"):
        value = value[2:]
    while value.startswith("./"):
        value = value[2:]
    return value.strip()


def _file_ext(path: str) -> str:
    base = path.rsplit("/", 1)[-1].lower()
    if "." not in base:
        return ""
    return "." + base.rsplit(".", 1)[-1]


def _clean_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
    return out


def _coerce_line(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return 0


def _strip_hash_comment_line(line: str) -> str:
    in_quote: str | None = None
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_quote:
            if ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "#":
            return line[:idx]
    return line


def _strip_c_comments_sequence(
    lines: list[str],
    *,
    allow_hash: bool = False,
) -> list[str]:
    out: list[str] = []
    in_block = False
    for line in lines:
        buf: list[str] = []
        i = 0
        n = len(line)
        in_quote: str | None = None
        escaped = False
        while i < n:
            ch = line[i]
            nxt = line[i + 1] if i + 1 < n else ""
            if in_block:
                if ch == "*" and nxt == "/":
                    in_block = False
                    i += 2
                else:
                    i += 1
                continue
            if escaped:
                buf.append(ch)
                escaped = False
                i += 1
                continue
            if in_quote:
                buf.append(ch)
                if ch == "\\":
                    escaped = True
                elif ch == in_quote:
                    in_quote = None
                i += 1
                continue
            if ch in ('"', "'"):
                in_quote = ch
                buf.append(ch)
                i += 1
                continue
            if ch == "/" and nxt == "/":
                break
            if ch == "/" and nxt == "*":
                in_block = True
                i += 2
                continue
            if allow_hash and ch == "#":
                prefix = "".join(buf).strip()
                rest = line[i:].lstrip()
                is_c_pp = not prefix and bool(
                    re.match(r"^#\s*(?:include|define|undef|if|ifdef|ifndef|elif|else|endif|pragma|error|warning)\b", rest)
                )
                if not is_c_pp:
                    break
            buf.append(ch)
            i += 1
        out.append("".join(buf))
    return out


def _strip_side_comments(
    tagged_lines: list[tuple[str, int, str]],
    file_path: str,
) -> list[tuple[str, int, str]]:
    """Strip comments from a reconstructed hunk side (context + removed or added)."""
    ext = _file_ext(file_path)
    raw_lines = [text for _, _, text in tagged_lines]
    if ext in _HASH_COMMENT_EXTS:
        stripped = [_strip_hash_comment_line(line) for line in raw_lines]
    elif ext in _C_LIKE_EXTS:
        stripped = _strip_c_comments_sequence(raw_lines, allow_hash=False)
        # Also handle mid-block comment continuation lines (` * comment`) when
        # the opening `/*` occurred earlier in the file before this hunk.
        has_block_cue = any(
            ("/*" in raw or "*/" in raw or raw.lstrip().startswith("* ") or raw.strip() == "*")
            for raw in raw_lines
        )
        if has_block_cue:
            cleaned: list[str] = []
            for raw, sline in zip(raw_lines, stripped):
                ls = sline.lstrip()
                if ls == "*" or ls.startswith("* ") or ls.startswith("*\t") or ls.startswith("*/"):
                    cleaned.append("")
                else:
                    cleaned.append(sline)
            stripped = cleaned
    else:
        stripped = _strip_c_comments_sequence(raw_lines, allow_hash=True)

    result: list[tuple[str, int, str]] = []
    for (kind, lineno, _raw), code in zip(tagged_lines, stripped):
        result.append((kind, lineno, code.rstrip()))
    return result


def _parse_unified_diff(patch_text: str) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Parse a unified diff into per-file hunks and integrity errors."""
    if not isinstance(patch_text, str) or not patch_text.strip():
        return {}, ["empty_or_no_hunks_patch"]

    files: dict[str, dict[str, Any]] = {}
    parse_errors: list[str] = []
    current_file: dict[str, Any] | None = None
    current_hunk: dict[str, Any] | None = None
    pending_minus: str | None = None
    old_line = 0
    new_line = 0
    lines = patch_text.splitlines()
    n_lines = len(lines)

    def _register_file(
        old_path: str,
        new_path: str,
        *,
        from_plus_minus: bool = False,
    ) -> dict[str, Any]:
        is_new = old_path == "/dev/null"
        is_deleted = new_path == "/dev/null"
        canonical = new_path if (new_path and new_path != "/dev/null") else old_path
        if canonical not in files:
            files[canonical] = {
                "path": canonical,
                "old_path": old_path,
                "new_path": new_path,
                "is_new": is_new,
                "is_deleted": is_deleted,
                "has_plus_minus_header": from_plus_minus,
                "has_meta_change": False,
                "hunks": [],
            }
        else:
            files[canonical]["is_new"] = files[canonical]["is_new"] or is_new
            files[canonical]["is_deleted"] = files[canonical]["is_deleted"] or is_deleted
            if from_plus_minus:
                files[canonical]["has_plus_minus_header"] = True
        return files[canonical]

    def _finalize_hunk(file_entry: dict[str, Any], hunk: dict[str, Any]) -> None:
        seen_old = len(hunk["removed"]) + len(hunk["context"])
        seen_new = len(hunk["added"]) + len(hunk["context"])
        if seen_old != hunk["old_count"] or seen_new != hunk["new_count"]:
            parse_errors.append(
                f"hunk_truncated:{file_entry['path']}:{hunk['header']}:"
                f"expected(-{hunk['old_count']},+{hunk['new_count']}),"
                f"got(-{seen_old},+{seen_new})"
            )

        file_path = file_entry["path"]
        ext = _file_ext(file_path)
        old_stripped = _strip_side_comments(hunk["_old_side_raw"], file_path)
        new_stripped = _strip_side_comments(hunk["_new_side_raw"], file_path)

        hunk["old_side_code"] = old_stripped
        hunk["new_side_code"] = new_stripped
        hunk["removed_code"] = [code for kind, _, code in old_stripped if kind == "-" and code.strip()]
        hunk["added_code"] = [code for kind, _, code in new_stripped if kind == "+" and code.strip()]

        if ext in _HASH_COMMENT_EXTS:
            norm_rem = [c.rstrip() for c in hunk["removed_code"]]
            norm_add = [c.rstrip() for c in hunk["added_code"]]
        else:
            norm_rem = [re.sub(r"\s+", " ", c.strip()) for c in hunk["removed_code"]]
            norm_add = [re.sub(r"\s+", " ", c.strip()) for c in hunk["added_code"]]

        hunk["has_effective_code_change"] = bool(
            (norm_rem or norm_add) and norm_rem != norm_add
        )
        del hunk["_old_side_raw"]
        del hunk["_new_side_raw"]

    def _has_following_hunk_body_line(start_idx: int) -> bool:
        for j in range(start_idx, n_lines):
            nxt = lines[j]
            if nxt == "":
                continue
            if _DIFF_GIT_RE.match(nxt) or nxt.startswith("@@"):
                return False
            if nxt.startswith("--- ") and j + 1 < n_lines and lines[j + 1].startswith("+++ "):
                return False
            return nxt.startswith((" ", "+", "-", "\\"))
        return False

    for idx, raw_line in enumerate(lines):
        m_git = _DIFF_GIT_RE.match(raw_line)
        if m_git:
            if current_file is not None and current_hunk is not None:
                _finalize_hunk(current_file, current_hunk)
            current_hunk = None
            if pending_minus is not None:
                parse_errors.append(f"incomplete_file_header:{pending_minus}")
                pending_minus = None
            old_p = _normalize_path(m_git.group(1) or m_git.group(2))
            new_p = _normalize_path(m_git.group(3) or m_git.group(4))
            current_file = _register_file(old_p, new_p, from_plus_minus=False)
            continue

        is_file_minus_header = raw_line.startswith("--- ") and (
            current_hunk is None
            or (idx + 1 < n_lines and lines[idx + 1].startswith("+++ "))
        )
        if is_file_minus_header:
            if current_file is not None and current_hunk is not None:
                _finalize_hunk(current_file, current_hunk)
                current_hunk = None
            if pending_minus is not None:
                parse_errors.append(f"incomplete_file_header:{pending_minus}")
            pending_minus = _normalize_path(raw_line[4:])
            continue

        if raw_line.startswith("+++ ") and current_hunk is None:
            new_p = _normalize_path(raw_line[4:])
            if pending_minus is not None:
                old_p = pending_minus
                pending_minus = None
            elif current_file is not None:
                old_p = current_file["old_path"]
                parse_errors.append(f"missing_minus_header:{new_p}")
            else:
                old_p = new_p
                parse_errors.append(f"missing_minus_header:{new_p}")
            current_file = _register_file(old_p, new_p, from_plus_minus=True)
            continue

        if raw_line.startswith("@@"):
            if current_file is not None and current_hunk is not None:
                _finalize_hunk(current_file, current_hunk)
                current_hunk = None
            if pending_minus is not None:
                parse_errors.append(f"incomplete_file_header:{pending_minus}")
                pending_minus = None
            m_hunk = _HUNK_HEADER_RE.match(raw_line)
            if not m_hunk:
                parse_errors.append(f"malformed_hunk_header:{raw_line}")
                continue
            if current_file is None:
                parse_errors.append(f"hunk_without_file_header:{raw_line}")
                continue
            old_start = int(m_hunk.group(1))
            old_count = int(m_hunk.group(2)) if m_hunk.group(2) is not None else 1
            new_start = int(m_hunk.group(3))
            new_count = int(m_hunk.group(4)) if m_hunk.group(4) is not None else 1
            raw_after_at = m_hunk.group(5)
            header_ctx = raw_after_at.strip()
            hdr_raw_code = raw_after_at[1:] if raw_after_at.startswith(" ") else raw_after_at
            hdr_expanded = hdr_raw_code.expandtabs(4)
            header_ctx_indent = len(hdr_expanded) - len(hdr_expanded.lstrip(" "))
            old_end = old_start + old_count - 1 if old_count > 0 else old_start
            new_end = new_start + new_count - 1 if new_count > 0 else new_start
            old_line = old_start
            new_line = new_start
            span = (
                f"@@ -{old_start},{old_count} +{new_start},{new_count} @@"
            )
            current_hunk = {
                "header": span,
                "header_context": header_ctx,
                "header_context_indent": header_ctx_indent,
                "old_start": old_start,
                "old_count": old_count,
                "old_end": old_end,
                "new_start": new_start,
                "new_count": new_count,
                "new_end": new_end,
                "removed": [],
                "added": [],
                "context": [],
                "_old_side_raw": [],
                "_new_side_raw": [],
            }
            current_file["hunks"].append(current_hunk)
            if old_count == 0 and new_count == 0:
                _finalize_hunk(current_file, current_hunk)
                current_hunk = None
            continue

        if current_hunk is None:
            if current_file is not None and raw_line.startswith(_META_DIFF_PREFIXES):
                current_file["has_meta_change"] = True
            continue

        if raw_line.startswith("\\ No newline at end of file"):
            continue

        consumed = False
        if raw_line.startswith("-"):
            text = raw_line[1:]
            current_hunk["removed"].append((old_line, text))
            current_hunk["_old_side_raw"].append(("-", old_line, text))
            old_line += 1
            consumed = True
        elif raw_line.startswith("+"):
            text = raw_line[1:]
            current_hunk["added"].append((new_line, text))
            current_hunk["_new_side_raw"].append(("+", new_line, text))
            new_line += 1
            consumed = True
        elif raw_line.startswith(" "):
            text = raw_line[1:]
            current_hunk["context"].append((old_line, new_line, text))
            current_hunk["_old_side_raw"].append((" ", old_line, text))
            current_hunk["_new_side_raw"].append((" ", new_line, text))
            old_line += 1
            new_line += 1
            consumed = True
        elif raw_line == "":
            seen_old = len(current_hunk["removed"]) + len(current_hunk["context"])
            seen_new = len(current_hunk["added"]) + len(current_hunk["context"])
            if (
                idx < n_lines - 1
                and seen_old < current_hunk["old_count"]
                and seen_new < current_hunk["new_count"]
                and _has_following_hunk_body_line(idx + 1)
            ):
                current_hunk["context"].append((old_line, new_line, ""))
                current_hunk["_old_side_raw"].append((" ", old_line, ""))
                current_hunk["_new_side_raw"].append((" ", new_line, ""))
                old_line += 1
                new_line += 1
                consumed = True
        else:
            parse_errors.append(
                f"unexpected_hunk_line:{current_file['path']}:{raw_line[:80]}"
            )

        if consumed and current_file is not None and current_hunk is not None:
            seen_old = len(current_hunk["removed"]) + len(current_hunk["context"])
            seen_new = len(current_hunk["added"]) + len(current_hunk["context"])
            if seen_old == current_hunk["old_count"] and seen_new == current_hunk["new_count"]:
                _finalize_hunk(current_file, current_hunk)
                current_hunk = None

    if current_file is not None and current_hunk is not None:
        _finalize_hunk(current_file, current_hunk)
        current_hunk = None

    if pending_minus is not None:
        parse_errors.append(f"incomplete_file_header:{pending_minus}")

    for path, entry in files.items():
        if (
            entry["has_plus_minus_header"]
            and not entry["hunks"]
            and not entry["has_meta_change"]
        ):
            parse_errors.append(f"file_without_hunks:{path}")

    total_hunks = sum(len(entry["hunks"]) for entry in files.values())
    has_any_meta = any(entry["has_meta_change"] for entry in files.values())
    if not files:
        if not parse_errors:
            parse_errors.append("unrecognized_non_diff_patch")
    elif total_hunks == 0 and not has_any_meta:
        if not parse_errors:
            parse_errors.append("empty_or_no_hunks_patch")

    return files, parse_errors


def _lookup_file_diff(parsed_diff: dict[str, dict[str, Any]], claimed_file: str) -> dict[str, Any] | None:
    if claimed_file in parsed_diff:
        return parsed_diff[claimed_file]
    for entry in parsed_diff.values():
        if entry.get("old_path") == claimed_file or entry.get("new_path") == claimed_file:
            return entry
    return None


def _format_hunk_spans(hunks: list[dict[str, Any]]) -> str:
    if not hunks:
        return "no-hunks"
    return ";".join(h["header"] for h in hunks)


def _extract_evidence_text(finding: dict[str, Any]) -> str:
    ev = finding.get("evidence")
    if isinstance(ev, str):
        return ev.strip()
    if isinstance(ev, list):
        return " ".join(str(x).strip() for x in ev if str(x).strip())
    if isinstance(ev, dict):
        return " ".join(f"{k} {v}" for k, v in ev.items()).strip()
    return ""


def _has_finding_evidence(finding: dict[str, Any]) -> bool:
    if "evidence" in finding:
        ev = finding.get("evidence")
        if isinstance(ev, str):
            return bool(ev.strip())
        if isinstance(ev, (list, dict)):
            return bool(ev)
        return False
    ev_ids = finding.get("evidence_ids")
    if isinstance(ev_ids, list):
        return any(isinstance(x, str) and x.strip() for x in ev_ids)
    return False


def _extract_evidence_tokens(evidence_text: str) -> list[str]:
    if not evidence_text:
        return []
    quoted_tokens: list[str] = []
    quoted_seen: set[str] = set()
    unquoted_tokens: list[str] = []
    unquoted_seen: set[str] = set()

    def _add_to(
        bucket: list[str],
        seen: set[str],
        tok: str,
        *,
        quoted: bool = False,
    ) -> None:
        t = tok.strip()
        if not t or t in seen:
            return
        low = t.lower()
        if quoted:
            if low in _QUOTED_ACTION_STOPWORDS:
                return
            if _FILE_REF_RE.fullmatch(t):
                return
            if not re.fullmatch(
                r"(?:--[A-Za-z0-9][A-Za-z0-9_-]*|\*{1,2}[A-Za-z_][A-Za-z0-9_]*|[A-Za-z_][A-Za-z0-9_.-]*)",
                t,
            ):
                return
            if len(t) < 2 and not t.startswith(("-", "*")):
                return
        else:
            if low in _EVIDENCE_STOPWORDS:
                return
            if len(t) < 2 and not t.startswith(("-", "*")):
                return
        seen.add(t)
        bucket.append(t)

    for m in re.finditer(
        r"`([^`]+)`|\"([^\"]+)\"|(?<![A-Za-z0-9_])'([^']+)'(?![A-Za-z0-9_])",
        evidence_text,
    ):
        is_backtick = m.group(1) is not None
        inner = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if not inner:
            continue
        if (
            not _FILE_REF_RE.fullmatch(inner)
            and re.fullmatch(
                r"(?:--[A-Za-z0-9][A-Za-z0-9_-]*|\*{1,2}[A-Za-z_][A-Za-z0-9_]*|[A-Za-z_][A-Za-z0-9_.-]*)",
                inner,
            )
        ):
            _add_to(quoted_tokens, quoted_seen, inner, quoted=True)
        elif is_backtick:
            cleaned_inner = _FILE_REF_RE.sub(" ", inner)
            for fm in re.finditer(r"--[A-Za-z0-9][A-Za-z0-9_-]*", cleaned_inner):
                _add_to(quoted_tokens, quoted_seen, fm.group(0), quoted=False)
            for vm in re.finditer(
                r"(?<![A-Za-z0-9_*])\*{1,2}[A-Za-z_][A-Za-z0-9_]*(?![A-Za-z0-9_*])",
                cleaned_inner,
            ):
                _add_to(quoted_tokens, quoted_seen, vm.group(0), quoted=False)
            for im in re.finditer(r"(?<![A-Za-z0-9_])[A-Za-z_][A-Za-z0-9_]{2,}(?![A-Za-z0-9_])", cleaned_inner):
                _add_to(quoted_tokens, quoted_seen, im.group(0), quoted=False)

    if quoted_tokens:
        return quoted_tokens

    cleaned = _FILE_REF_RE.sub(" ", evidence_text)
    for m in re.finditer(r"--[A-Za-z0-9][A-Za-z0-9_-]*", cleaned):
        _add_to(unquoted_tokens, unquoted_seen, m.group(0), quoted=False)
    for m in re.finditer(
        r"(?<![A-Za-z0-9_*])\*{1,2}[A-Za-z_][A-Za-z0-9_]*(?![A-Za-z0-9_*])",
        cleaned,
    ):
        _add_to(unquoted_tokens, unquoted_seen, m.group(0), quoted=False)
    for m in re.finditer(r"(?<![A-Za-z0-9_])[A-Za-z_][A-Za-z0-9_]{2,}(?![A-Za-z0-9_])", cleaned):
        _add_to(unquoted_tokens, unquoted_seen, m.group(0), quoted=False)
    return unquoted_tokens


def _extract_claimed_targets(finding: dict[str, Any]) -> list[str]:
    """Extract claimed interface symbols with strict priority tiers:
    Tier 1: target_symbol / target_symbols
    Tier 2: evidence field
    Tier 3: title / summary fallback
    """
    def _clean_explicit(raw: str) -> str:
        s = raw.strip()
        if len(s) >= 2 and s[0] == s[-1] and s[0] in ("`", '"', "'"):
            s = s[1:-1].strip()
        return s

    # Tier 1: Explicit target_symbol / target_symbols
    tier1: list[str] = []
    seen1: set[str] = set()
    for key in ("target_symbol", "target_symbols"):
        val = finding.get(key)
        if isinstance(val, str):
            sym = _clean_explicit(val)
            if sym and sym not in seen1:
                seen1.add(sym)
                tier1.append(sym)
        elif isinstance(val, (list, tuple)):
            for item in val:
                if isinstance(item, str):
                    sym = _clean_explicit(item)
                    if sym and sym not in seen1:
                        seen1.add(sym)
                        tier1.append(sym)
    if tier1:
        return tier1

    # Tier 2: Evidence field
    ev_text = _extract_evidence_text(finding)
    if ev_text:
        tier2 = _extract_evidence_tokens(ev_text)
        if tier2:
            return tier2

    # Tier 3: Title / Summary fallback
    fallback_parts = [
        finding[k].strip()
        for k in ("title", "summary")
        if isinstance(finding.get(k), str) and finding[k].strip()
    ]
    if fallback_parts:
        return _extract_evidence_tokens(" ".join(fallback_parts))
    return []


def _token_in_code(token: str, code_lines: list[str]) -> bool:
    if not token or not code_lines:
        return False
    joined = "\n".join(code_lines)
    if token.startswith("-"):
        pat = r"(?<![A-Za-z0-9_-])" + re.escape(token) + r"(?![A-Za-z0-9_-])"
    elif token.startswith("*"):
        pat = r"(?<!\*)" + re.escape(token) + r"(?![A-Za-z0-9_])"
    else:
        pat = r"(?<![A-Za-z0-9_])" + re.escape(token) + r"(?![A-Za-z0-9_])"
    return bool(re.search(pat, joined))


def _is_compatibility_category(category: str) -> bool:
    cat = category.strip().lower()
    if not cat:
        return False
    return cat in _COMPAT_CATEGORIES or "compat" in cat or "public_interface" in cat


def _split_top_level(text: str, sep: str = ",") -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth_paren = 0
    depth_brack = 0
    depth_brace = 0
    in_quote: str | None = None
    escaped = False
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if in_quote:
            buf.append(ch)
            if ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
            buf.append(ch)
            continue
        if ch == "(":
            depth_paren += 1
        elif ch == ")":
            depth_paren = max(0, depth_paren - 1)
        elif ch == "[":
            depth_brack += 1
        elif ch == "]":
            depth_brack = max(0, depth_brack - 1)
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace = max(0, depth_brace - 1)
        elif ch == sep and depth_paren == 0 and depth_brack == 0 and depth_brace == 0:
            parts.append("".join(buf).strip())
            buf = []
            continue
        buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _delimiter_delta(line: str, track_braces: bool) -> tuple[int, int, int]:
    dp = db = dc = 0
    in_quote: str | None = None
    escaped = False
    for ch in line:
        if escaped:
            escaped = False
            continue
        if in_quote:
            if ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
            continue
        if ch == "(":
            dp += 1
        elif ch == ")":
            dp -= 1
        elif track_braces and ch == "[":
            db += 1
        elif track_braces and ch == "]":
            db -= 1
        elif track_braces and ch == "{":
            dc += 1
        elif track_braces and ch == "}":
            dc -= 1
    return dp, db, dc


def _build_logical_statements_with_indent(
    side_code: list[tuple[str, int, str]],
    file_path: str,
) -> list[tuple[str, bool, int]]:
    """Join multi-line parenthesized/bracketed statements, preserving change flags and start indent."""
    ext = _file_ext(file_path)
    track_braces = ext in _HASH_COMMENT_EXTS or ext in {".json", ".js", ".ts", ".jsx", ".tsx"}
    stmts: list[tuple[str, bool, int]] = []
    buf: list[str] = []
    touched = False
    start_indent = 0
    open_p = open_b = open_c = 0

    for kind, _lineno, code in side_code:
        if not code.strip():
            if buf and open_p <= 0 and open_b <= 0 and open_c <= 0:
                stmts.append((" ".join(buf), touched, start_indent))
                buf = []
                touched = False
                start_indent = 0
            continue
        is_changed = kind in ("-", "+")
        if not buf:
            start_indent = len(code) - len(code.lstrip(" \t"))
        buf.append(code.strip())
        touched = touched or is_changed
        dp, db, dc = _delimiter_delta(code, track_braces)
        open_p = max(0, open_p + dp)
        open_b = max(0, open_b + db)
        open_c = max(0, open_c + dc)
        if open_p == 0 and open_b == 0 and open_c == 0:
            stmts.append((" ".join(buf), touched, start_indent))
            buf = []
            touched = False
            start_indent = 0
    if buf:
        stmts.append((" ".join(buf), touched, start_indent))
    return stmts


def _build_logical_statements(
    side_code: list[tuple[str, int, str]],
    file_path: str,
) -> list[tuple[str, bool]]:
    """Join multi-line parenthesized/bracketed statements, preserving change flags."""
    return [(stmt, touched) for stmt, touched, _ in _build_logical_statements_with_indent(side_code, file_path)]


def _parse_py_params(param_str: str) -> list[dict[str, Any]]:
    params: list[dict[str, Any]] = []
    after_star = False
    for raw in _split_top_level(param_str, ","):
        p = raw.strip()
        if not p:
            continue
        if p == "/":
            for item in params:
                if item["kind"] == "pos_or_kw":
                    item["kind"] = "posonly"
            continue
        if p == "*":
            after_star = True
            continue
        if p.startswith("**"):
            body = p[2:].strip()
            colon_parts = _split_top_level(body, ":")
            name = colon_parts[0].strip()
            if name:
                params.append({
                    "name": name,
                    "kind": "var_kw",
                    "has_default": False,
                    "is_vararg": True,
                })
            continue
        if p.startswith("*"):
            after_star = True
            body = p[1:].strip()
            colon_parts = _split_top_level(body, ":")
            name = colon_parts[0].strip()
            if name:
                params.append({
                    "name": name,
                    "kind": "var_pos",
                    "has_default": False,
                    "is_vararg": True,
                })
            continue
        # Split default '=' at top level
        eq_parts = _split_top_level(p, "=")
        if len(eq_parts) >= 2:
            has_default = True
            head = eq_parts[0].strip()
        else:
            has_default = False
            head = p
        # Strip type annotation ':' at top level
        colon_parts = _split_top_level(head, ":")
        name = colon_parts[0].strip()
        if name:
            params.append({
                "name": name,
                "kind": "kwonly" if after_star else "pos_or_kw",
                "has_default": has_default,
                "is_vararg": False,
            })
    return params


def _normalize_c_type(text: str) -> str:
    s = re.sub(r"\s+", " ", text.strip())
    s = re.sub(r"\s*\*\s*", " * ", s)
    return re.sub(r"\s+", " ", s).strip()


def _parse_c_params(param_str: str) -> list[tuple[str, str]]:
    trimmed = param_str.strip()
    if not trimmed or trimmed == "void":
        return []
    out: list[tuple[str, str]] = []
    for raw in _split_top_level(trimmed, ","):
        p = raw.strip()
        if not p:
            continue
        if p == "...":
            out.append(("...", ""))
            continue
        # Handle function pointer parameter: ret (*name)(args)
        m_fp = re.match(r"^([^(]+?)\(\s*\*\s*([A-Za-z_]\w*)?\s*\)\s*\((.*)\)$", p)
        if m_fp:
            fp_type = _normalize_c_type(m_fp.group(1)) + "(*)(" + _normalize_c_type(m_fp.group(3)) + ")"
            out.append((fp_type, m_fp.group(2) or ""))
            continue
        # Strip array suffix while retaining it in type
        arr_suffix = ""
        m_arr = re.search(r"(\[[^\]]*\])+$", p)
        if m_arr:
            arr_suffix = "[]"
            p = p[:m_arr.start()].strip()
        m_tail = re.search(r"([A-Za-z_][A-Za-z0-9_]*)$", p)
        if m_tail:
            cand_name = m_tail.group(1)
            prefix = p[:m_tail.start()].strip()
            if prefix and cand_name not in _C_TYPE_WORDS and not re.search(r"\b(?:struct|union|enum)$", prefix):
                out.append((_normalize_c_type(prefix) + arr_suffix, cand_name))
                continue
        out.append((_normalize_c_type(p) + arr_suffix, ""))
    return out


def _is_c_struct_context(hunk: dict[str, Any], file_path: str) -> bool:
    ext = _file_ext(file_path)
    if ext not in _C_SOURCE_EXTS:
        return False
    texts = [hunk.get("header_context", "")]
    texts.extend(t for _, _, t in hunk.get("context", []))
    texts.extend(t for _, t in hunk.get("removed", []))
    texts.extend(t for _, t in hunk.get("added", []))
    combined = "\n".join(texts)
    if re.search(r"\b(?:struct|union)\s+[A-Za-z_]\w*\s*\{|\btypedef\s+(?:struct|union)\b|\}\s*(?:[A-Za-z_]\w*\s*)?;", combined):
        return True
    if ext in _C_HEADER_EXTS and not re.search(r"\b(?:if|for|while|switch|return)\b", combined):
        return True
    return False


def _is_c_enum_context(hunk: dict[str, Any], file_path: str) -> bool:
    ext = _file_ext(file_path)
    if ext not in _C_SOURCE_EXTS:
        return False
    texts = [hunk.get("header_context", "")]
    texts.extend(t for _, _, t in hunk.get("context", []))
    texts.extend(t for _, t in hunk.get("removed", []))
    texts.extend(t for _, t in hunk.get("added", []))
    return bool(re.search(r"\benum\b", "\n".join(texts)))


def _extract_dict_key_values(stmt: str) -> dict[str, list[str]]:
    """Extract per-key value expressions from dict literals in a logical statement."""
    out: dict[str, list[str]] = {}
    n = len(stmt)
    for m in _DICT_KEY_RE.finditer(stmt):
        before = stmt[:m.start()]
        if re.search(r"\?\s*$", before):
            continue
        k = m.group(2)
        i = m.end()
        dp = db = dc = 0
        in_quote: str | None = None
        escaped = False
        while i < n:
            ch = stmt[i]
            if escaped:
                escaped = False
                i += 1
                continue
            if in_quote:
                if ch == "\\":
                    escaped = True
                elif ch == in_quote:
                    in_quote = None
                i += 1
                continue
            if ch in ('"', "'"):
                in_quote = ch
                i += 1
                continue
            if ch == "(":
                dp += 1
            elif ch == ")":
                if dp == 0:
                    break
                dp -= 1
            elif ch == "[":
                db += 1
            elif ch == "]":
                if db == 0:
                    break
                db -= 1
            elif ch == "{":
                dc += 1
            elif ch == "}":
                if dc == 0:
                    break
                dc -= 1
            elif ch == "," and dp == 0 and db == 0 and dc == 0:
                break
            i += 1
        val_expr = stmt[m.end():i].strip()
        if val_expr:
            out.setdefault(k, []).append(val_expr)
    return out


def _extract_side_contracts(
    side_code: list[tuple[str, int, str]],
    hunk: dict[str, Any],
    file_path: str,
) -> dict[str, Any]:
    """Extract public contract symbols from one side of a hunk with touch flags."""
    ext = _file_ext(file_path)
    is_c = ext in _C_SOURCE_EXTS
    is_py = ext in {".py", ".pyi"}
    in_struct = _is_c_struct_context(hunk, file_path)
    in_enum = _is_c_enum_context(hunk, file_path)
    stmts = _build_logical_statements_with_indent(side_code, file_path)

    contracts: dict[str, Any] = {
        "keys": {},       # key -> touched
        "key_values": {}, # key -> list[value_expr]
        "flags": {},      # flag -> touched
        "py_exports": {}, # name -> touched
        "py_consts": {},  # name -> {"val": str, "touched": bool}
        "py_funcs": {},   # name -> {"params": [...], "is_async": bool, "touched": bool}
        "c_funcs": {},    # name -> {"ret": str, "params": [...], "touched": bool}
        "c_fields": {},   # name -> {"type": str, "touched": bool}
        "c_enums": {},    # name -> {"val": str, "touched": bool}
        "c_exports": {},  # name -> touched
        "c_macros": {},   # name -> {"body": str, "touched": bool}
    }

    for stmt, touched, start_indent in stmts:
        # 1. Dict / JSON keys (skip C ternaries; still check escaped JSON keys in C)
        if not is_c:
            for m in _DICT_KEY_RE.finditer(stmt):
                before = stmt[:m.start()]
                if re.search(r"\?\s*$", before):
                    continue
                k = m.group(2)
                contracts["keys"][k] = contracts["keys"].get(k, False) or touched
            for k, vals in _extract_dict_key_values(stmt).items():
                contracts["key_values"].setdefault(k, []).extend(vals)
            if _LIST_HEADER_ASSIGN_RE.search(stmt):
                for m in _QUOTED_IDENT_RE.finditer(stmt):
                    k = m.group(2)
                    contracts["keys"][k] = contracts["keys"].get(k, False) or touched
        else:
            for m in _ESCAPED_JSON_KEY_RE.finditer(stmt):
                k = m.group(1)
                contracts["keys"][k] = contracts["keys"].get(k, False) or touched

        # 2. CLI flags (--flag-name)
        for m in _CLI_FLAG_RE.finditer(stmt):
            fl = m.group(1)
            contracts["flags"][fl] = contracts["flags"].get(fl, False) or touched

        # 2b. Python module-level public exports (__all__) & column-0 uppercase constants
        if not is_c and start_indent == 0:
            m_all = _PY_ALL_RE.match(stmt)
            if m_all:
                for mq in _QUOTED_IDENT_RE.finditer(m_all.group(1)):
                    ename = mq.group(2)
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", ename):
                        contracts["py_exports"][ename] = (
                            contracts["py_exports"].get(ename, False) or touched
                        )
            else:
                m_const = _PY_CONST_RE.match(stmt)
                if m_const:
                    cname = m_const.group(1)
                    cval = re.sub(r"\s+", " ", (m_const.group(2) or "").strip())
                    prev_c = contracts["py_consts"].get(cname)
                    contracts["py_consts"][cname] = {
                        "val": cval,
                        "touched": (prev_c["touched"] if prev_c else False) or touched,
                    }

        # 3. Python functions
        if is_py or not is_c:
            m_py = _PY_DEF_RE.match(stmt)
            if m_py:
                fname = m_py.group(1)
                is_async = bool(re.match(r"^\s*async\s+def\b", stmt))
                params = _parse_py_params(m_py.group(2))
                prev = contracts["py_funcs"].get(fname)
                contracts["py_funcs"][fname] = {
                    "params": params,
                    "is_async": is_async,
                    "touched": (prev["touched"] if prev else False) or touched,
                }

        # 4. C / C++ exports, macros, functions, struct fields, enums
        if is_c:
            for m_exp in _EXPORT_SYMBOL_RE.finditer(stmt):
                sym = m_exp.group(1)
                contracts["c_exports"][sym] = contracts["c_exports"].get(sym, False) or touched

            m_mac = _C_MACRO_RE.match(stmt)
            if m_mac:
                mac = m_mac.group(1)
                body = re.sub(r"\s+", " ", (m_mac.group(2) or "").strip())
                prev = contracts["c_macros"].get(mac)
                contracts["c_macros"][mac] = {
                    "body": body,
                    "touched": (prev["touched"] if prev else False) or touched,
                }
                continue

            # Function pointer struct field before general C function match
            if in_struct:
                m_fp = _C_FUNCPTR_FIELD_RE.match(stmt)
                if m_fp:
                    ftype = _normalize_c_type(m_fp.group(1)) + "(*)(" + _normalize_c_type(m_fp.group(3)) + ")"
                    fname = m_fp.group(2)
                    prev = contracts["c_fields"].get(fname)
                    contracts["c_fields"][fname] = {
                        "type": ftype,
                        "touched": (prev["touched"] if prev else False) or touched,
                    }
                    continue

            # C function prototype / definition
            m_cf = _C_FUNC_RE.match(stmt)
            if m_cf:
                ret_raw = m_cf.group(1).strip()
                fname = m_cf.group(2)
                params_raw = m_cf.group(3).strip()
                first_word = ret_raw.split()[0] if ret_raw.split() else ""
                if (
                    fname not in _C_KEYWORDS
                    and first_word not in {"return", "if", "else", "for", "while", "switch", "case", "goto"}
                    and not any(ch in ret_raw for ch in ("=", "?", "+", "-", "->"))
                ):
                    parsed_params = _parse_c_params(params_raw)
                    # Reject function calls like `foo(a, b);` disguised with prefix:
                    # prototypes/definitions either have void/empty params, or at least
                    # one multi-token/typed parameter, or end with `{` / header `;`.
                    looks_typed = (
                        not parsed_params
                        or any(
                            pname != "" or ptype in _C_TYPE_WORDS or "*" in ptype or " " in ptype or ptype == "..."
                            for ptype, pname in parsed_params
                        )
                    )
                    if looks_typed:
                        prev = contracts["c_funcs"].get(fname)
                        contracts["c_funcs"][fname] = {
                            "ret": _normalize_c_type(ret_raw),
                            "params": parsed_params,
                            "is_def": bool(
                                (prev["is_def"] if prev else False)
                                or stmt.rstrip().endswith("{")
                            ),
                            "touched": (prev["touched"] if prev else False) or touched,
                        }
                        continue

            # C struct/union member field
            if in_struct and "(" not in stmt and "=" not in stmt:
                m_fld = _C_FIELD_RE.match(stmt)
                if m_fld:
                    ftype_raw = m_fld.group(1).strip()
                    fname = m_fld.group(2)
                    fsuffix = re.sub(r"\s+", "", m_fld.group(3) or "")
                    first_word = ftype_raw.split()[0] if ftype_raw.split() else ""
                    if first_word not in _C_KEYWORDS and fname not in _C_KEYWORDS:
                        prev = contracts["c_fields"].get(fname)
                        contracts["c_fields"][fname] = {
                            "type": _normalize_c_type(ftype_raw) + fsuffix,
                            "touched": (prev["touched"] if prev else False) or touched,
                        }
                        continue

            # C enum member
            if in_enum and "(" not in stmt and ";" not in stmt and "{" not in stmt and "}" not in stmt:
                m_en = _C_ENUM_ITEM_RE.match(stmt)
                if m_en and m_en.group(1) not in _C_KEYWORDS and m_en.group(1) not in _C_TYPE_WORDS:
                    ename = m_en.group(1)
                    eval_str = re.sub(r"\s+", " ", (m_en.group(2) or "").strip())
                    prev = contracts["c_enums"].get(ename)
                    contracts["c_enums"][ename] = {
                        "val": eval_str,
                        "touched": (prev["touched"] if prev else False) or touched,
                    }

    return contracts


def _is_test_path(path: str) -> bool:
    norm = path.replace("\\", "/").lower()
    parts = [p for p in norm.split("/") if p]
    if any(p in ("test", "tests", "__tests__") for p in parts[:-1]):
        return True
    base = parts[-1] if parts else ""
    return (
        base.startswith("test_")
        or base.endswith("_test.py")
        or base.endswith("_test.c")
        or base.endswith("_test.cc")
        or base.endswith("_test.cpp")
        or base.endswith("_test.go")
    )


def _update_delim_stack(stack: list[str], line: str) -> None:
    in_quote: str | None = None
    escaped = False
    for ch in line:
        if escaped:
            escaped = False
            continue
        if in_quote:
            if ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
            continue
        if ch in ("(", "[", "{"):
            stack.append(ch)
        elif ch in (")", "]", "}") and stack:
            stack.pop()


def _tokenize_code_line(
    line: str,
    is_c: bool,
    init_stack: list[str] | None = None,
) -> list[tuple[str, str]] | None:
    """Tokenize a single comment-stripped code line for alpha-equivalence checking."""
    raw_tokens: list[tuple[str, str]] = []
    n = len(line)
    i = 0
    while i < n:
        ch = line[i]
        if ch.isspace():
            i += 1
            continue

        # Python prefixed string literal (r/u/b/f prefix of length 1-2 before quote)
        if not is_c and ch in "rRuUbBfF":
            pref_end = i + 1
            if pref_end < n and line[pref_end] in "rRuUbBfF":
                pref_end += 1
            if pref_end < n and line[pref_end] in ('"', "'"):
                qch = line[pref_end]
                triple = qch * 3
                if line[pref_end : pref_end + 3] == triple:
                    close_idx = line.find(triple, pref_end + 3)
                    if close_idx == -1:
                        return None
                    end = close_idx + 3
                else:
                    j = pref_end + 1
                    esc = False
                    while j < n:
                        c = line[j]
                        if esc:
                            esc = False
                        elif c == "\\":
                            esc = True
                        elif c == qch:
                            break
                        j += 1
                    if j >= n:
                        return None
                    end = j + 1
                raw_tokens.append(("STR", line[i:end]))
                i = end
                continue

        # Plain string / char literal
        if ch in ('"', "'"):
            triple = ch * 3
            if not is_c and line[i : i + 3] == triple:
                close_idx = line.find(triple, i + 3)
                if close_idx == -1:
                    return None
                end = close_idx + 3
            else:
                j = i + 1
                esc = False
                while j < n:
                    c = line[j]
                    if esc:
                        esc = False
                    elif c == "\\":
                        esc = True
                    elif c == ch:
                        break
                    j += 1
                if j >= n:
                    return None
                end = j + 1
            raw_tokens.append(("STR", line[i:end]))
            i = end
            continue

        # Numeric literal
        if ch.isdigit() or (ch == "." and i + 1 < n and line[i + 1].isdigit()):
            m_num = re.match(
                r"(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|"
                r"(?:[0-9][0-9_]*(?:\.[0-9_]*)?|\.[0-9][0-9_]*)(?:[eE][+-]?[0-9_]+)?)[jJlLuUfF]*",
                line[i:],
            )
            if m_num:
                raw_tokens.append(("NUM", m_num.group(0)))
                i += len(m_num.group(0))
                continue

        # Identifier
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (line[j].isalnum() or line[j] == "_"):
                j += 1
            raw_tokens.append(("RAW_IDENT", line[i:j]))
            i = j
            continue

        # Multi-char operators / punctuation
        if i + 3 <= n and line[i : i + 3] in ("...", "<<=", ">>=", "//=", "**="):
            raw_tokens.append(("OP", line[i : i + 3]))
            i += 3
            continue
        if i + 2 <= n and line[i : i + 2] in (
            "==", "!=", "<=", ">=", ":=", "->", "**", "//", "<<", ">>",
            "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "&&", "||", "::",
        ):
            raw_tokens.append(("OP", line[i : i + 2]))
            i += 2
            continue
        raw_tokens.append(("OP", ch))
        i += 1

    kw_set = (
        (_C_KEYWORDS | _C_TYPE_WORDS | {"true", "false", "NULL", "nullptr"})
        if is_c
        else _PY_KEYWORDS
    )
    out: list[tuple[str, str]] = []
    stack: list[str] = list(init_stack) if init_stack else []
    for idx, (kind, val) in enumerate(raw_tokens):
        if kind == "OP":
            if val in ("(", "[", "{"):
                stack.append(val)
            elif val in (")", "]", "}") and stack:
                stack.pop()
            out.append((kind, val))
            continue
        if kind != "RAW_IDENT":
            out.append((kind, val))
            continue
        prev = out[-1] if out else None
        nxt = raw_tokens[idx + 1] if idx + 1 < len(raw_tokens) else None
        if val in kw_set:
            out.append(("KW", val))
        elif prev in (("OP", "."), ("OP", "->"), ("OP", "::")):
            out.append(("ATTR", val))
        elif prev in (("KW", "def"), ("KW", "class")):
            out.append(("DECL", val))
        elif not is_c and stack and stack[-1] == "(" and nxt == ("OP", "="):
            out.append(("KWARG", val))
        elif not is_c and stack and stack[-1] == "{" and nxt == ("OP", ":"):
            out.append(("DICT_KEY", val))
        else:
            out.append(("IDENT", val))
    return out


def _extract_bound_locals(
    tokens: list[tuple[str, str]],
    is_c: bool,
    init_depth: int = 0,
) -> set[str]:
    """Extract local variable names bound/assigned on a single indented body line."""
    bound: set[str] = set()
    if not tokens:
        return bound

    if is_c:
        if init_depth > 0:
            return bound
        first = tokens[0]
        if first[0] == "KW" and first[1] in (
            "return", "if", "else", "for", "while", "do", "switch", "case", "goto", "break", "continue"
        ):
            return bound
        if first == ("OP", "#"):
            return bound
        depth = 0
        end_idx = len(tokens)
        for idx, tok in enumerate(tokens):
            if tok[0] == "OP" and tok[1] in ("(", "[", "{"):
                depth += 1
            elif tok[0] == "OP" and tok[1] in (")", "]", "}"):
                depth = max(0, depth - 1)
            elif depth == 0 and tok in (("OP", "="), ("OP", ";")):
                end_idx = idx
                break
        lhs = tokens[:end_idx]
        # Strip trailing array brackets e.g. `int buf[16]`
        while len(lhs) >= 3 and lhs[-1] == ("OP", "]"):
            bdepth = 0
            k = len(lhs) - 1
            while k >= 0:
                if lhs[k] == ("OP", "]"):
                    bdepth += 1
                elif lhs[k] == ("OP", "["):
                    bdepth -= 1
                    if bdepth == 0:
                        break
                k -= 1
            if k >= 0 and bdepth == 0:
                lhs = lhs[:k]
            else:
                break
        if len(lhs) >= 2 and lhs[-1][0] == "IDENT":
            prev = lhs[-2]
            if prev[0] in ("KW", "IDENT") or prev == ("OP", "*"):
                bound.add(lhs[-1][1])
        return bound

    def _collect_py_target_segment(seg: list[tuple[str, str]]) -> None:
        # Stop at top-level ':' (e.g. `x: int = 1` -> bind only `x`)
        depth = 0
        colon_idx = len(seg)
        for idx, tok in enumerate(seg):
            if tok[0] == "OP" and tok[1] in ("(", "[", "{"):
                depth += 1
            elif tok[0] == "OP" and tok[1] in (")", "]", "}"):
                depth = max(0, depth - 1)
            elif depth == 0 and tok == ("OP", ":"):
                colon_idx = idx
                break
        sub = seg[:colon_idx]
        brack_depth = 0
        for idx, (tkind, tval) in enumerate(sub):
            if tkind == "OP" and tval == "[":
                brack_depth += 1
                continue
            if tkind == "OP" and tval == "]":
                brack_depth = max(0, brack_depth - 1)
                continue
            if brack_depth > 0 or tkind != "IDENT":
                continue
            nxt = sub[idx + 1] if idx + 1 < len(sub) else None
            if nxt in (("OP", "."), ("OP", "["), ("OP", "(")):
                continue
            bound.add(tval)

    # 1. Top-level assignment targets (including chained `a = b = expr`)
    depth = init_depth
    eq_indices: list[int] = []
    for idx, tok in enumerate(tokens):
        if tok[0] == "OP" and tok[1] in ("(", "[", "{"):
            depth += 1
        elif tok[0] == "OP" and tok[1] in (")", "]", "}"):
            depth = max(0, depth - 1)
        elif depth == 0 and tok == ("OP", "="):
            eq_indices.append(idx)
    if eq_indices:
        prev_start = 0
        for eq_idx in eq_indices:
            _collect_py_target_segment(tokens[prev_start:eq_idx])
            prev_start = eq_idx + 1

    # 2. Walrus `:=`
    for idx, tok in enumerate(tokens):
        if tok == ("OP", ":=") and idx > 0 and tokens[idx - 1][0] == "IDENT":
            bound.add(tokens[idx - 1][1])

    # 3. `for <target> in` (loops and comprehensions)
    for idx, tok in enumerate(tokens):
        if tok == ("KW", "for"):
            fdepth = 0
            j = idx + 1
            while j < len(tokens):
                if tokens[j][0] == "OP" and tokens[j][1] in ("(", "[", "{"):
                    fdepth += 1
                elif tokens[j][0] == "OP" and tokens[j][1] in (")", "]", "}"):
                    fdepth = max(0, fdepth - 1)
                elif fdepth == 0 and tokens[j] == ("KW", "in"):
                    _collect_py_target_segment(tokens[idx + 1 : j])
                    break
                j += 1

    # 4. `as <target>` (`with ... as x:` / `except ... as e:`)
    for idx, tok in enumerate(tokens):
        if tok == ("KW", "as") and idx + 1 < len(tokens) and tokens[idx + 1][0] == "IDENT":
            bound.add(tokens[idx + 1][1])

    return bound


def _hunk_has_contract_regression(
    old_c: dict[str, Any],
    new_c: dict[str, Any],
) -> bool:
    for bucket in ("keys", "flags", "py_exports", "c_exports"):
        if not set(old_c[bucket]).issubset(set(new_c[bucket])):
            return True
    for bucket, val_key in (("py_consts", "val"), ("c_macros", "body"), ("c_enums", "val")):
        for name, item in old_c[bucket].items():
            nitem = new_c[bucket].get(name)
            if nitem is None or nitem[val_key] != item[val_key]:
                return True
    for name, item in old_c["c_fields"].items():
        nitem = new_c["c_fields"].get(name)
        if nitem is None or nitem["type"] != item["type"]:
            return True
    for name, item in old_c["py_funcs"].items():
        nitem = new_c["py_funcs"].get(name)
        if (
            nitem is None
            or nitem["params"] != item["params"]
            or nitem.get("is_async", False) != item.get("is_async", False)
        ):
            return True
    for name, item in old_c["c_funcs"].items():
        nitem = new_c["c_funcs"].get(name)
        if nitem is None or nitem["ret"] != item["ret"] or [t for t, _ in nitem["params"]] != [t for t, _ in item["params"]]:
            return True
    return False


def _analyze_pure_local_rename_hunk(
    hunk: dict[str, Any],
    file_path: str,
    old_c: dict[str, Any],
    new_c: dict[str, Any],
) -> tuple[bool, dict[str, str]]:
    """Return (True, old_to_new_map) iff hunk is provably a pure local-variable alpha-renaming."""
    if _hunk_has_contract_regression(old_c, new_c):
        return False, {}
    removed_lines = hunk.get("removed_code") or []
    added_lines = hunk.get("added_code") or []
    if not removed_lines or len(removed_lines) != len(added_lines):
        return False, {}

    ext = _file_ext(file_path)
    is_c = ext in _C_SOURCE_EXTS

    # Reconstruct paired change blocks separated by context anchors (tracking multi-line delimiter stacks)
    old_blocks: list[list[tuple[str, list[str]]]] = [[]]
    old_dstack: list[str] = []
    for kind, _ln, code in hunk.get("old_side_code") or []:
        if kind == " ":
            old_blocks.append([])
        elif kind == "-" and code.strip():
            old_blocks[-1].append((code, list(old_dstack)))
        if code.strip():
            _update_delim_stack(old_dstack, code)
    new_blocks: list[list[tuple[str, list[str]]]] = [[]]
    new_dstack: list[str] = []
    for kind, _ln, code in hunk.get("new_side_code") or []:
        if kind == " ":
            new_blocks.append([])
        elif kind == "+" and code.strip():
            new_blocks[-1].append((code, list(new_dstack)))
        if code.strip():
            _update_delim_stack(new_dstack, code)
    if len(old_blocks) != len(new_blocks):
        return False, {}

    paired_lines: list[tuple[str, list[str], str, list[str]]] = []
    for rem_blk, add_blk in zip(old_blocks, new_blocks):
        if len(rem_blk) != len(add_blk):
            return False, {}
        for (ocode, ostack), (ncode, nstack) in zip(rem_blk, add_blk):
            paired_lines.append((ocode, ostack, ncode, nstack))
    if not paired_lines:
        return False, {}

    # Check scope (reject module-level, def/class/import/global lines, and direct class bodies)
    header_ctx = (hunk.get("header_context") or "").strip()
    scope_stack: list[tuple[int, str, int]] = []  # (indent, kind, scope_id)
    next_scope_id = 1
    if not is_c and header_ctx:
        if re.match(r"^(?:async\s+)?def\b", header_ctx):
            scope_stack.append((-1, "def", next_scope_id))
            next_scope_id += 1
        elif re.match(r"^class\b", header_ctx):
            scope_stack.append((-1, "class", next_scope_id))
            next_scope_id += 1

    active_changed_scopes: set[int] = set()
    ctx_lines_with_scope: list[tuple[int, str]] = []
    for kind, _ln, code in hunk.get("old_side_code") or []:
        stripped = code.strip()
        if not stripped:
            continue
        cur_indent = len(code) - len(code.lstrip(" \t"))
        if kind == " ":
            if not is_c:
                if re.match(r"^(?:async\s+)?def\b", stripped):
                    while scope_stack and scope_stack[-1][0] >= cur_indent:
                        scope_stack.pop()
                    scope_stack.append((cur_indent, "def", next_scope_id))
                    next_scope_id += 1
                elif re.match(r"^class\b", stripped):
                    while scope_stack and scope_stack[-1][0] >= cur_indent:
                        scope_stack.pop()
                    scope_stack.append((cur_indent, "class", next_scope_id))
                    next_scope_id += 1
                elif not stripped.startswith(("@", ")", "]", "}")):
                    while scope_stack and scope_stack[-1][0] >= cur_indent:
                        scope_stack.pop()
            cur_scope = scope_stack[-1][2] if scope_stack else 0
            ctx_lines_with_scope.append((cur_scope, code))
        elif kind == "-":
            if not is_c:
                enclosing = None
                for sind, skind, sid in reversed(scope_stack):
                    if sind < cur_indent:
                        enclosing = (sind, skind, sid)
                        break
                if enclosing is not None and enclosing[1] == "class":
                    return False, {}
                active_changed_scopes.add(enclosing[2] if enclosing is not None else 0)
            else:
                active_changed_scopes.add(0)

    # Gather forbidden names (function names, param names, public contracts)
    forbidden: set[str] = set()
    for side in (old_c, new_c):
        forbidden.update(side["py_exports"].keys())
        forbidden.update(side["py_consts"].keys())
        forbidden.update(side["c_exports"].keys())
        forbidden.update(side["c_macros"].keys())
        forbidden.update(side["c_enums"].keys())
        forbidden.update(side["c_fields"].keys())
        for fn, info in side["py_funcs"].items():
            forbidden.add(fn)
            for p in info["params"]:
                forbidden.add(p["name"])
        for fn, info in side["c_funcs"].items():
            forbidden.add(fn)
            for _pt, pname in info["params"]:
                if pname:
                    forbidden.add(pname)
    if not is_c and header_ctx:
        m_hd = _PY_DEF_RE.match(header_ctx)
        if m_hd:
            forbidden.add(m_hd.group(1))
            for p in _parse_py_params(m_hd.group(2)):
                forbidden.add(p["name"])

    # Context identifiers in the same function scope must not collide with renamed locals
    for cscope, cline in ctx_lines_with_scope:
        if cscope in active_changed_scopes:
            ctoks = _tokenize_code_line(cline, is_c)
            if ctoks:
                for tk, tv in ctoks:
                    if tk == "IDENT":
                        forbidden.add(tv)

    old_to_new: dict[str, str] = {}
    new_to_old: dict[str, str] = {}
    unchanged_idents: set[str] = set()
    bound_old: set[str] = set()
    bound_new: set[str] = set()

    for old_line, old_init_stack, new_line, new_init_stack in paired_lines:
        old_indent = len(old_line) - len(old_line.lstrip(" \t"))
        new_indent = len(new_line) - len(new_line.lstrip(" \t"))
        if old_indent == 0 or new_indent == 0:
            return False, {}
        if not is_c and old_indent != new_indent:
            return False, {}
        os_s = old_line.lstrip()
        ns_s = new_line.lstrip()
        if not is_c:
            disallowed_re = r"^(?:(?:async\s+)?def\b|class\b|global\b|nonlocal\b|import\b|from\b|@)"
            if re.match(disallowed_re, os_s) or re.match(disallowed_re, ns_s):
                return False, {}
        else:
            if os_s.startswith("#") or ns_s.startswith("#"):
                return False, {}

        t_old = _tokenize_code_line(old_line, is_c, init_stack=old_init_stack)
        t_new = _tokenize_code_line(new_line, is_c, init_stack=new_init_stack)
        if t_old is None or t_new is None or len(t_old) != len(t_new):
            return False, {}

        bound_old.update(_extract_bound_locals(t_old, is_c, init_depth=len(old_init_stack)))
        bound_new.update(_extract_bound_locals(t_new, is_c, init_depth=len(new_init_stack)))

        for (k1, v1), (k2, v2) in zip(t_old, t_new):
            if (k1, v1) == (k2, v2):
                if k1 == "IDENT":
                    unchanged_idents.add(v1)
                continue
            if k1 == "IDENT" and k2 == "IDENT":
                if v1 in old_to_new and old_to_new[v1] != v2:
                    return False, {}
                if v2 in new_to_old and new_to_old[v2] != v1:
                    return False, {}
                old_to_new[v1] = v2
                new_to_old[v2] = v1
            else:
                return False, {}

    if not old_to_new:
        return False, {}
    renamed_all = set(old_to_new.keys()) | set(new_to_old.keys())
    if renamed_all & (forbidden | unchanged_idents):
        return False, {}
    if not set(old_to_new.keys()).issubset(bound_old):
        return False, {}
    if not set(new_to_old.keys()).issubset(bound_new):
        return False, {}
    return True, old_to_new


def _is_pure_local_rename_hunk(
    hunk: dict[str, Any],
    file_path: str,
    old_c: dict[str, Any],
    new_c: dict[str, Any],
) -> tuple[bool, set[str]]:
    """Return (True, renamed_idents) iff hunk is provably a pure local-variable alpha-renaming."""
    ok, mapping = _analyze_pure_local_rename_hunk(hunk, file_path, old_c, new_c)
    if not ok:
        return False, set()
    return True, set(mapping.keys()) | set(mapping.values())


def _expr_equivalent_under_rename(
    old_expr: str,
    new_expr: str,
    rename_map: dict[str, str],
    is_c: bool,
) -> bool:
    """Return True iff old_expr and new_expr are token-equivalent under rename_map."""
    t_old = _tokenize_code_line(old_expr, is_c)
    t_new = _tokenize_code_line(new_expr, is_c)
    if t_old is None or t_new is None:
        return re.sub(r"\s+", " ", old_expr.strip()) == re.sub(r"\s+", " ", new_expr.strip())
    if len(t_old) != len(t_new):
        return False
    for (k1, v1), (k2, v2) in zip(t_old, t_new):
        if k1 != k2:
            return False
        if k1 == "IDENT" and v1 in rename_map:
            if rename_map[v1] != v2:
                return False
        elif v1 != v2:
            return False
    return True


_AUG_ASSIGN_OPS = frozenset({
    "+=", "-=", "*=", "/=", "//=", "%=", "&=", "|=", "^=", "<<=", ">>=", "**=",
})
_MUTATING_METHODS = frozenset({
    "append", "extend", "insert", "pop", "remove", "clear", "update",
    "setdefault", "sort", "reverse", "add", "discard",
})


def _extract_hunk_tainted_vars(
    hunk: dict[str, Any],
    file_path: str,
) -> tuple[set[str], set[str]]:
    """Return (direct_mutated_vars, propagated_tainted_vars) for a non-rename hunk."""
    ext = _file_ext(file_path)
    is_c = ext in _C_SOURCE_EXTS
    mutated: set[str] = set()

    def _scan_changed_side(side_key: str, change_kind: str) -> None:
        dstack: list[str] = []
        for kind, _ln, code in hunk.get(side_key) or []:
            if not code.strip():
                continue
            if kind == change_kind:
                stripped = code.lstrip()
                skip_line = (
                    not is_c
                    and bool(
                        re.match(
                            r"^(?:(?:async\s+)?def\b|class\b|__all__\b|import\b|from\b|@)",
                            stripped,
                        )
                    )
                )
                is_pure_dict_assign = (
                    not is_c
                    and not dstack
                    and bool(
                        re.match(
                            r"^[A-Za-z_][A-Za-z0-9_]*\s*(?::[^=]+)?=\s*\{",
                            stripped,
                        )
                    )
                )
                if not skip_line and not is_pure_dict_assign:
                    toks = _tokenize_code_line(code, is_c, init_stack=dstack)
                    if toks:
                        mutated.update(_extract_bound_locals(toks, is_c, init_depth=len(dstack)))
                        depth = len(dstack)
                        has_top_assign = False
                        for tok in toks:
                            if tok[0] == "OP" and tok[1] in ("(", "[", "{"):
                                depth += 1
                            elif tok[0] == "OP" and tok[1] in (")", "]", "}"):
                                depth = max(0, depth - 1)
                            elif depth == 0 and tok[0] == "OP" and (
                                tok[1] == "=" or tok[1] in _AUG_ASSIGN_OPS
                            ):
                                has_top_assign = True
                                break
                        for idx, (tk, tv) in enumerate(toks):
                            if tk != "IDENT":
                                continue
                            nxt = toks[idx + 1] if idx + 1 < len(toks) else None
                            nxt2 = toks[idx + 2] if idx + 2 < len(toks) else None
                            nxt3 = toks[idx + 3] if idx + 3 < len(toks) else None
                            if nxt and nxt[0] == "OP" and nxt[1] in _AUG_ASSIGN_OPS:
                                mutated.add(tv)
                            elif has_top_assign and idx == 0 and nxt in (("OP", "["), ("OP", ".")):
                                mutated.add(tv)
                            elif (
                                nxt == ("OP", ".")
                                and nxt2 is not None
                                and nxt2[0] == "ATTR"
                                and nxt2[1] in _MUTATING_METHODS
                                and nxt3 == ("OP", "(")
                            ):
                                mutated.add(tv)
            _update_delim_stack(dstack, code)

    _scan_changed_side("old_side_code", "-")
    _scan_changed_side("new_side_code", "+")

    tainted = set(mutated)
    if tainted and not is_c:
        changed = True
        while changed:
            changed = False
            dstack: list[str] = []
            for _kind, _ln, code in hunk.get("new_side_code") or []:
                if not code.strip():
                    continue
                ltoks = _tokenize_code_line(code, is_c, init_stack=dstack)
                if ltoks:
                    lhs_vars = _extract_bound_locals(ltoks, is_c, init_depth=len(dstack))
                    if lhs_vars:
                        depth = len(dstack)
                        eq_pos = -1
                        for idx, tok in enumerate(ltoks):
                            if tok[0] == "OP" and tok[1] in ("(", "[", "{"):
                                depth += 1
                            elif tok[0] == "OP" and tok[1] in (")", "]", "}"):
                                depth = max(0, depth - 1)
                            elif depth == 0 and tok == ("OP", "="):
                                eq_pos = idx
                                break
                        if eq_pos >= 0:
                            rhs_idents = {tv for tk, tv in ltoks[eq_pos + 1:] if tk == "IDENT"}
                            if rhs_idents & tainted:
                                before_n = len(tainted)
                                tainted.update(lhs_vars)
                                if len(tainted) > before_n:
                                    changed = True
                _update_delim_stack(dstack, code)
    return mutated, tainted


def _extract_helper_emitters(
    hunk: dict[str, Any],
    file_path: str,
) -> dict[str, dict[str, set[str]]]:
    """Map helper function names in hunk's new side to emitted keys and CLI flags."""
    ext = _file_ext(file_path)
    is_c = ext in _C_SOURCE_EXTS
    emitters: dict[str, dict[str, set[str]]] = {}
    py_fn_stack: list[tuple[int, str]] = []
    c_current_fn: str | None = None

    header_ctx = (hunk.get("header_context") or "").strip()
    if header_ctx:
        if not is_c:
            m_hd = re.match(r"^(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", header_ctx)
            if m_hd:
                py_fn_stack.append((-1, m_hd.group(1)))
                emitters.setdefault(m_hd.group(1), {"keys": set(), "flags": set()})
        else:
            m_ch = _C_FUNC_RE.match(header_ctx)
            if m_ch and m_ch.group(2) not in _C_KEYWORDS:
                c_current_fn = m_ch.group(2)
                emitters.setdefault(c_current_fn, {"keys": set(), "flags": set()})

    stmts = _build_logical_statements_with_indent(hunk.get("new_side_code") or [], file_path)
    for stmt, _touched, start_indent in stmts:
        if not is_c:
            m_py = _PY_DEF_RE.match(stmt)
            if m_py:
                while py_fn_stack and py_fn_stack[-1][0] >= start_indent:
                    py_fn_stack.pop()
                py_fn_stack.append((start_indent, m_py.group(1)))
                emitters.setdefault(m_py.group(1), {"keys": set(), "flags": set()})
            elif not stmt.startswith(("@", ")", "]", "}")):
                while py_fn_stack and py_fn_stack[-1][0] >= 0 and py_fn_stack[-1][0] >= start_indent:
                    py_fn_stack.pop()
            active_fns = [fn for _ind, fn in py_fn_stack]
        else:
            m_cf = _C_FUNC_RE.match(stmt)
            if m_cf:
                ret_raw = m_cf.group(1).strip()
                cfname = m_cf.group(2)
                first_word = ret_raw.split()[0] if ret_raw.split() else ""
                if (
                    cfname not in _C_KEYWORDS
                    and first_word not in {"return", "if", "else", "for", "while", "switch", "case", "goto"}
                    and not any(ch in ret_raw for ch in ("=", "?", "+", "-", "->"))
                ):
                    c_current_fn = cfname
                    emitters.setdefault(c_current_fn, {"keys": set(), "flags": set()})
            active_fns = [c_current_fn] if c_current_fn is not None else []

        if not active_fns:
            continue

        found_keys: list[str] = []
        found_flags: list[str] = []
        if not is_c:
            for m in _DICT_KEY_RE.finditer(stmt):
                before = stmt[:m.start()]
                if re.search(r"\?\s*$", before):
                    continue
                found_keys.append(m.group(2))
            if _LIST_HEADER_ASSIGN_RE.search(stmt):
                for m in _QUOTED_IDENT_RE.finditer(stmt):
                    found_keys.append(m.group(2))
        else:
            for m in _ESCAPED_JSON_KEY_RE.finditer(stmt):
                found_keys.append(m.group(1))
        for m in _CLI_FLAG_RE.finditer(stmt):
            found_flags.append(m.group(1))

        for fn in active_fns:
            emitters[fn]["keys"].update(found_keys)
            emitters[fn]["flags"].update(found_flags)

    return emitters


def _extract_import_aliases(file_hunks: list[dict[str, Any]]) -> dict[str, set[str]]:
    """Collect module-level Python `from mod import helper as alias` aliases from new-side lines."""
    bindings = _analyze_py_file_module_bindings(file_hunks)
    aliases: dict[str, set[str]] = {}
    for local_name, specs in bindings["from_imports"].items():
        for _rel_level, _mod_dotted, orig_attr in specs:
            if local_name != orig_attr:
                aliases.setdefault(orig_attr, set()).add(local_name)
    return aliases


def _caller_hunk_calls_helper(
    caller_hunk: dict[str, Any],
    helper_fn: str,
    file_path: str,
    aliases: dict[str, set[str]],
) -> bool:
    ext = _file_ext(file_path)
    is_c = ext in _C_SOURCE_EXTS
    candidates = [helper_fn] + sorted(aliases.get(helper_fn, set()))
    lines = [code for _k, _ln, code in (caller_hunk.get("new_side_code") or []) if code.strip()]
    for line in lines:
        stripped = line.strip()
        if not is_c and re.match(r"^(?:async\s+)?def\s+", stripped):
            continue
        if is_c and _C_FUNC_RE.match(stripped):
            m_cf = _C_FUNC_RE.match(stripped)
            if m_cf and m_cf.group(2) in candidates:
                continue
        for cand in candidates:
            if re.search(r"(?<![A-Za-z0-9_])" + re.escape(cand) + r"\s*\(", stripped):
                return True
    return False


_PURE_VALUE_BUILTINS = frozenset({
    "abs", "all", "any", "bool", "bytes", "dict", "float", "frozenset",
    "int", "len", "list", "max", "min", "round", "set", "sorted", "str",
    "sum", "tuple",
})

_SAFE_PY_BUILTINS = _PURE_VALUE_BUILTINS | frozenset({"None", "True", "False"})

_DYNAMIC_PY_BUILTINS = frozenset({
    "globals", "locals", "vars", "exec", "eval", "__import__", "setattr", "delattr",
})


def _ast_has_dict_key(node: ast.AST, sym: str) -> bool:
    """Return True iff sym appears as a string literal key in any ast.Dict inside node."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Dict):
            for k in sub.keys:
                if isinstance(k, ast.Constant) and type(k.value) is str and k.value == sym:
                    return True
    return False


def _fn_references_dynamic_builtins(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    """Return True iff fn_node.body references dynamic reflection/mutation builtins."""
    for st in fn_node.body:
        for sub in ast.walk(st):
            if isinstance(sub, ast.Name) and sub.id in _DYNAMIC_PY_BUILTINS:
                return True
    return False


def _has_non_transparent_decorator(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    """Return True iff fn_node carries any decorator other than bare @staticmethod/@classmethod."""
    for dec in fn_node.decorator_list:
        if isinstance(dec, ast.Name) and dec.id in ("staticmethod", "classmethod"):
            continue
        return True
    return False


def _decorator_signature(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[str]:
    return [ast.dump(d, include_attributes=False) for d in fn_node.decorator_list]


def _is_in_provable_return_subset(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    allow_top_level_return_await: bool = False,
) -> bool:
    """Return True iff fn_node.body stays strictly inside the provable return-contract subset."""
    forbidden: tuple[type[ast.AST], ...] = (
        ast.If,
        ast.IfExp,
        ast.Raise,
        ast.Assert,
        ast.Try,
        ast.With,
        ast.AsyncWith,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.Yield,
        ast.YieldFrom,
        ast.Global,
        ast.Nonlocal,
        ast.Delete,
        ast.Import,
        ast.ImportFrom,
        ast.FunctionDef,
        ast.AsyncFunctionDef,
        ast.ClassDef,
    )
    try_star_cls = getattr(ast, "TryStar", None)
    if try_star_cls is not None:
        forbidden = forbidden + (try_star_cls,)
    match_cls = getattr(ast, "Match", None)
    if match_cls is not None:
        forbidden = forbidden + (match_cls,)

    allowed_await_node: ast.Await | None = None
    if (
        allow_top_level_return_await
        and isinstance(fn_node, ast.AsyncFunctionDef)
        and fn_node.body
        and isinstance(fn_node.body[-1], ast.Return)
        and isinstance(fn_node.body[-1].value, ast.Await)
        and isinstance(fn_node.body[-1].value.value, ast.Call)
    ):
        allowed_await_node = fn_node.body[-1].value

    for st in fn_node.body:
        for sub in ast.walk(st):
            if isinstance(sub, forbidden):
                return False
            if isinstance(sub, ast.Await) and sub is not allowed_await_node:
                return False
    return True


def _side_has_py_key_candidate(
    side_code: list[tuple[str, int, str]],
    sym: str,
) -> bool:
    if not sym or not side_code:
        return False
    q_pat = re.compile(r"""(["'])""" + re.escape(sym) + r"""\1""")
    kw_pat = re.compile(
        r"\bdict\s*\([^)]*(?<![A-Za-z0-9_])" + re.escape(sym) + r"\s*=(?!=)"
    )
    for _kind, _ln, code in side_code:
        if not code.strip():
            continue
        if q_pat.search(code) or kw_pat.search(code):
            return True
    return False


def _ast_has_key_candidate(node: ast.AST, sym: str) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and type(sub.value) is str and sub.value == sym:
            return True
        if (
            isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Name)
            and sub.func.id == "dict"
            and any(kw.arg == sym for kw in sub.keywords)
        ):
            return True
    return False


def _fn_direct_has_dict_key(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    sym: str,
) -> bool:
    """Return True iff sym appears as a string key in an ast.Dict directly inside fn_node."""
    def _walk(node: ast.AST) -> bool:
        if isinstance(node, ast.Dict):
            for k in node.keys:
                if isinstance(k, ast.Constant) and type(k.value) is str and k.value == sym:
                    return True
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            if _walk(child):
                return True
        return False

    for st in fn_node.body:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if _walk(st):
            return True
    return False


def _fn_nested_defs_have_key_candidate(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    sym: str,
) -> bool:
    for st in fn_node.body:
        for sub in ast.walk(st):
            if sub is fn_node:
                continue
            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                if _ast_has_key_candidate(sub, sym):
                    return True
    return False


def _parse_py_side_functions(
    side_code: list[tuple[str, int, str]],
    header_context: str = "",
    header_col_indent: int | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Parse Python functions from a hunk side preserving true indentation, scope, and signature provability.

    Returns `{name: [{"node", "from_header", "col_indent", "scope", "sig_unprovable"}, ...]}`.
    """
    funcs: dict[str, list[dict[str, Any]]] = {}
    if not side_code:
        return funcs

    raw_hctx = (header_context or "").expandtabs(4)
    inferred_hdr_indent = len(raw_hctx) - len(raw_hctx.lstrip(" "))
    hdr_indent = inferred_hdr_indent if header_col_indent is None else int(header_col_indent)
    hctx = raw_hctx.strip()

    header_fn_name: str | None = None
    header_is_async = False
    m_hd = re.match(r"^(async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", hctx)
    if m_hd:
        header_is_async = bool(m_hd.group(1))
        header_fn_name = m_hd.group(2)

    raw_lines = [code.expandtabs(4) for _k, _ln, code in side_code]

    def _dedent_with_indent(block_lines: list[str]) -> tuple[int, str]:
        nonblank = [ln for ln in block_lines if ln.strip()]
        if not nonblank:
            return 0, ""
        min_ind = min(len(ln) - len(ln.lstrip(" ")) for ln in nonblank)
        ded_lines = [ln[min_ind:] if ln.strip() else "" for ln in block_lines]
        return min_ind, "\n".join(ded_lines)

    def _add_from_module(
        tree: ast.Module,
        *,
        from_hdr: bool,
        base_indent: int,
        sig_unprovable: bool = False,
        forced_scope: str | None = None,
        forced_col_indent: int | None = None,
    ) -> None:
        for st in tree.body:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                true_indent = (
                    forced_col_indent
                    if forced_col_indent is not None
                    else base_indent + st.col_offset
                )
                scope = (
                    forced_scope
                    if forced_scope is not None
                    else ("module" if true_indent == 0 else "nested")
                )
                funcs.setdefault(st.name, []).append({
                    "node": st,
                    "from_header": from_hdr,
                    "col_indent": true_indent,
                    "scope": scope,
                    "sig_unprovable": sig_unprovable,
                    "class_decorated": False,
                })
            elif isinstance(st, ast.ClassDef):
                class_indent = base_indent + st.col_offset
                cls_is_decorated = bool(st.decorator_list) or bool(st.keywords)
                for mem in st.body:
                    if isinstance(mem, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        mem_indent = base_indent + mem.col_offset
                        mem_scope = f"class:{st.name}" if class_indent == 0 else "nested"
                        funcs.setdefault(mem.name, []).append({
                            "node": mem,
                            "from_header": from_hdr,
                            "col_indent": mem_indent,
                            "scope": mem_scope,
                            "sig_unprovable": sig_unprovable,
                            "class_decorated": cls_is_decorated,
                        })

    def _wrap_header_body(body_lines: list[str]) -> None:
        if not header_fn_name:
            return
        body_nonblank = [ln for ln in body_lines if ln.strip()]
        if not body_nonblank:
            return
        body_min_indent, ded = _dedent_with_indent(body_lines)
        if body_min_indent <= hdr_indent:
            return

        sig_unprovable = False
        try:
            sig_tree = ast.parse(hctx + "\n    pass\n")
            if not (
                len(sig_tree.body) == 1
                and isinstance(sig_tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef))
                and sig_tree.body[0].name == header_fn_name
            ):
                sig_unprovable = True
        except SyntaxError:
            sig_unprovable = True

        if not sig_unprovable:
            wrapped = f"{hctx}\n" + textwrap.indent(ded, "    ") + "\n"
        else:
            prefix = "async def" if header_is_async else "def"
            wrapped = f"{prefix} {header_fn_name}():\n" + textwrap.indent(ded, "    ") + "\n"

        try:
            tree = ast.parse(wrapped)
        except SyntaxError:
            return

        if hdr_indent > 0:
            fn_col_indent = hdr_indent
            fn_scope = "nested"
        elif body_min_indent > 4:
            fn_col_indent = body_min_indent - 4
            fn_scope = "nested"
        else:
            fn_col_indent = 0
            fn_scope = "module"

        _add_from_module(
            tree,
            from_hdr=True,
            base_indent=fn_col_indent,
            sig_unprovable=sig_unprovable,
            forced_scope=fn_scope,
            forced_col_indent=fn_col_indent,
        )

    if header_fn_name:
        split_idx = len(raw_lines)
        for idx, ln in enumerate(raw_lines):
            if not ln.strip():
                continue
            ind = len(ln) - len(ln.lstrip(" "))
            if ind <= hdr_indent:
                split_idx = idx
                break
        if split_idx == len(raw_lines):
            _wrap_header_body(raw_lines)
            return funcs
        if split_idx > 0:
            _wrap_header_body(raw_lines[:split_idx])
            rest_lines = raw_lines[split_idx:]
        else:
            rest_lines = raw_lines
    else:
        rest_lines = raw_lines

    if not any(ln.strip() for ln in rest_lines):
        return funcs

    rest_dedent, rest_ded_text = _dedent_with_indent(rest_lines)
    try:
        tree = ast.parse(rest_ded_text)
        _add_from_module(tree, from_hdr=False, base_indent=rest_dedent)
        return funcs
    except SyntaxError:
        pass

    # Fallback: split top-level def/class blocks individually while preserving true source indentation
    block_hdr_re = re.compile(
        r"^(\s*)(?:(?:async\s+)?def\s+[A-Za-z_][A-Za-z0-9_]*\s*\(|class\s+[A-Za-z_][A-Za-z0-9_]*\b)"
    )
    rest_blocks: list[tuple[int, int]] = []
    for idx, ln in enumerate(rest_lines):
        m_b = block_hdr_re.match(ln)
        if m_b:
            rest_blocks.append((idx, len(m_b.group(1))))
    if not rest_blocks:
        return funcs
    base_indent = min(ind for _, ind in rest_blocks)
    block_starts: list[int] = []
    for idx, ind in rest_blocks:
        if ind != base_indent:
            continue
        bstart = idx
        k = idx - 1
        while k >= 0:
            s = rest_lines[k]
            if not s.strip():
                k -= 1
                continue
            sind = len(s) - len(s.lstrip(" "))
            if sind == base_indent and s.lstrip(" ").startswith("@"):
                bstart = k
                k -= 1
                continue
            break
        block_starts.append(bstart)

    for bi, bstart in enumerate(block_starts):
        bend = block_starts[bi + 1] if bi + 1 < len(block_starts) else len(rest_lines)
        blk = rest_lines[bstart:bend]
        blk_dedent, blk_ded_text = _dedent_with_indent(blk)
        if not blk_ded_text.strip():
            continue
        try:
            tree = ast.parse(blk_ded_text)
        except SyntaxError:
            continue
        _add_from_module(tree, from_hdr=False, base_indent=blk_dedent)
    return funcs


def _strip_py_inline_comment(line: str) -> str:
    """Strip a trailing `#` comment outside single/double/triple quotes."""
    i = 0
    n = len(line)
    quote: str | None = None
    escaped = False
    while i < n:
        ch = line[i]
        if quote is not None:
            if escaped:
                escaped = False
                i += 1
                continue
            if ch == "\\":
                escaped = True
                i += 1
                continue
            if len(quote) == 3:
                if line[i : i + 3] == quote:
                    quote = None
                    i += 3
                    continue
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch == "#":
            return line[:i]
        if ch in ("'", '"'):
            if line[i : i + 3] == ch * 3:
                quote = ch * 3
                i += 3
                continue
            quote = ch
        i += 1
    return line


def _extract_py_stub_fn_from_side(
    side_code: list[tuple[str, int, str]],
    fn_name: str,
) -> tuple[dict[str, Any] | None, list[str], bool]:
    """Extract a header-only AST stub for `fn_name` from a truncated Python diff hunk side.

    Returns `(stub_info, post_header_lines, failed_or_ambiguous)`.
    """
    if not side_code or not fn_name:
        return None, [], True
    raw_lines = [code.expandtabs(4) for _k, _ln, code in side_code]
    def_hdr_re = re.compile(r"^(\s*)(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")
    cls_hdr_re = re.compile(r"^(\s*)class\s+[A-Za-z_][A-Za-z0-9_]*\b")

    def _collect_preceding_decorators(target_idx: int, target_indent: int) -> int:
        dec_start = target_idx
        k = target_idx - 1
        while k >= 0:
            s = raw_lines[k]
            if not s.strip():
                k -= 1
                continue
            sind = len(s) - len(s.lstrip(" "))
            if sind == target_indent and s.lstrip(" ").startswith("@"):
                dec_start = k
                k -= 1
                continue
            if sind > target_indent:
                # Could be continuation of a multi-line `@dec(\n ...)` decorator; scan back for matching `@`
                j = k - 1
                found_at = -1
                while j >= 0:
                    sj = raw_lines[j]
                    if not sj.strip():
                        j -= 1
                        continue
                    sj_ind = len(sj) - len(sj.lstrip(" "))
                    if sj_ind == target_indent and sj.lstrip(" ").startswith("@"):
                        found_at = j
                        break
                    if sj_ind <= target_indent:
                        break
                    j -= 1
                if found_at >= 0:
                    dec_start = found_at
                    k = found_at - 1
                    continue
            break
        return dec_start

    class_stack: list[tuple[int, bool]] = []
    matches: list[tuple[int, bool, list[str], list[str]]] = []
    n_lines = len(raw_lines)
    idx = 0
    while idx < n_lines:
        ln = raw_lines[idx]
        if not ln.strip():
            idx += 1
            continue
        cur_ind = len(ln) - len(ln.lstrip(" "))
        while class_stack and class_stack[-1][0] >= cur_ind:
            class_stack.pop()

        m_cls = cls_hdr_re.match(ln)
        if m_cls:
            cls_ind = len(m_cls.group(1))
            cls_dec_start = _collect_preceding_decorators(idx, cls_ind)
            cls_has_dec = cls_dec_start < idx
            cls_hdr_clean = _strip_py_inline_comment(ln).strip()
            cls_has_kw = "(" in cls_hdr_clean and "=" in cls_hdr_clean
            class_stack.append((cls_ind, cls_has_dec or cls_has_kw))
            idx += 1
            continue

        m_def = def_hdr_re.match(ln)
        if m_def and m_def.group(2) == fn_name:
            fn_indent = len(m_def.group(1))
            cls_decorated = any(c_dec for c_ind, c_dec in class_stack if c_ind < fn_indent)
            dec_start = _collect_preceding_decorators(idx, fn_indent)

            delim_stack: list[str] = []
            triple_q: str | None = None
            hdr_end = -1
            for j in range(idx, n_lines):
                part = _strip_py_inline_comment(raw_lines[j])
                triple_q = _update_py_multiline_state(delim_stack, triple_q, part)
                if not delim_stack and triple_q is None:
                    stripped_part = part.rstrip()
                    if stripped_part.endswith(":"):
                        hdr_end = j
                    break
            if hdr_end < 0:
                return None, [], True

            body_end = n_lines
            for j in range(hdr_end + 1, n_lines):
                if not raw_lines[j].strip():
                    continue
                j_ind = len(raw_lines[j]) - len(raw_lines[j].lstrip(" "))
                if j_ind <= fn_indent:
                    body_end = j
                    break

            hdr_block = raw_lines[dec_start : hdr_end + 1]
            post_lines = raw_lines[hdr_end + 1 : body_end]
            matches.append((fn_indent, cls_decorated, hdr_block, post_lines))
            idx = hdr_end + 1
            continue
        idx += 1

    if len(matches) != 1:
        return None, [], True

    fn_indent, cls_decorated, hdr_block, post_lines = matches[0]
    ded_hdr_lines: list[str] = []
    for hl in hdr_block:
        if not hl.strip():
            ded_hdr_lines.append("")
            continue
        if len(hl) - len(hl.lstrip(" ")) < fn_indent:
            return None, [], True
        ded_hdr_lines.append(hl[fn_indent:])

    stub_src = "\n".join(ded_hdr_lines) + "\n    pass\n"
    try:
        tree = ast.parse(stub_src)
    except SyntaxError:
        return None, [], True
    if (
        len(tree.body) != 1
        or not isinstance(tree.body[0], (ast.FunctionDef, ast.AsyncFunctionDef))
        or tree.body[0].name != fn_name
    ):
        return None, [], True

    return (
        {
            "node": tree.body[0],
            "col_indent": fn_indent,
            "class_decorated": cls_decorated,
            "header_lines_exact": {h.expandtabs(4) for h in hdr_block if h.strip()},
        },
        post_lines,
        False,
    )


def _empty_module_bindings() -> dict[str, Any]:
    return {
        "from_imports": {},          # local_name -> list[(rel_level, mod_dotted, orig_attr)]
        "mod_imports": {},           # local_name -> list[full_mod_dotted]
        "dotted_mod_imports": {},    # "pkg.sub" -> list["pkg.sub"] for `import pkg.sub`
        "has_star_import": False,
        "has_unparseable_import": False,
        "has_dynamic_reflection": False,
        "module_value_writes": set(),
        "module_def_counts": {},     # top-level def/class name -> count
        "conditional_module_defs": set(),
        "decorated_classes": set(),  # top-level classes with decorators or class keywords
        "class_body_writes": {},     # class_name -> set[attr_name]
        "class_method_counts": {},   # class_name -> {method_name: count}
    }


def _update_py_multiline_state(
    delim_stack: list[str],
    triple_quote: str | None,
    line: str,
) -> str | None:
    """Update delimiter stack and triple-quote state across a comment-stripped Python line."""
    i = 0
    n = len(line)
    in_quote: str | None = None
    escaped = False
    while i < n:
        ch = line[i]
        if triple_quote is not None:
            if escaped:
                escaped = False
                i += 1
                continue
            if ch == "\\":
                escaped = True
                i += 1
                continue
            if line[i : i + 3] == triple_quote:
                triple_quote = None
                i += 3
                continue
            i += 1
            continue
        if escaped:
            escaped = False
            i += 1
            continue
        if in_quote is not None:
            if ch == "\\":
                escaped = True
            elif ch == in_quote:
                in_quote = None
            i += 1
            continue
        if line[i : i + 3] in ('"' * 3, "'" * 3):
            triple_quote = line[i : i + 3]
            i += 3
            continue
        if ch in ('"', "'"):
            in_quote = ch
            i += 1
            continue
        if ch == "#":
            break
        if ch in ("(", "[", "{"):
            delim_stack.append(ch)
        elif ch in (")", "]", "}") and delim_stack:
            delim_stack.pop()
        i += 1
    return triple_quote


_PY_CONT_CLAUSE_RE = re.compile(r"^(?:elif\b|else\s*:|except\b|finally\s*:|case\b)")


def _split_col0_py_chunks(raw_lines: list[str]) -> list[list[str]]:
    """Split raw (tab-expanded) lines into col-0 top-level Python statement chunks."""
    chunks: list[list[str]] = []
    cur: list[str] = []
    delim_stack: list[str] = []
    triple_quote: str | None = None
    prev_was_decorator = False

    for ln in raw_lines:
        stripped = ln.strip()
        ind = len(ln) - len(ln.lstrip(" "))
        at_top = (not delim_stack) and (triple_quote is None)

        if not cur:
            if not stripped:
                continue
            if ind > 0:
                # Trailing body line from an earlier construct outside this hunk
                triple_quote = _update_py_multiline_state(delim_stack, triple_quote, ln)
                continue
            cur = [ln]
            prev_was_decorator = stripped.startswith("@")
            triple_quote = _update_py_multiline_state(delim_stack, triple_quote, ln)
            continue

        if not stripped:
            cur.append(ln)
            continue

        if at_top and ind == 0:
            is_cont = bool(_PY_CONT_CLAUSE_RE.match(stripped))
            if not is_cont and not prev_was_decorator:
                chunks.append(cur)
                cur = [ln]
                prev_was_decorator = stripped.startswith("@")
                triple_quote = _update_py_multiline_state(delim_stack, triple_quote, ln)
                continue
            cur.append(ln)
            prev_was_decorator = stripped.startswith("@")
            triple_quote = _update_py_multiline_state(delim_stack, triple_quote, ln)
            continue

        cur.append(ln)
        if at_top and ind == 0:
            prev_was_decorator = stripped.startswith("@")
        elif at_top and ind > 0:
            prev_was_decorator = False
        triple_quote = _update_py_multiline_state(delim_stack, triple_quote, ln)

    if cur:
        chunks.append(cur)
    return chunks


def _analyze_py_file_module_bindings(
    file_hunks: list[dict[str, Any]],
    side_key: str = "new_side_code",
) -> dict[str, Any]:
    """Analyze module-level (col_indent == 0) imports, defs, and writes across all hunks of a Python file."""
    info = _empty_module_bindings()
    match_as_cls = getattr(ast, "MatchAs", None)
    match_star_cls = getattr(ast, "MatchStar", None)
    match_map_cls = getattr(ast, "MatchMapping", None)

    def _record_target_writes(node: ast.AST, dest: set[str]) -> None:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                dest.update(_target_root_names(t))
        elif isinstance(node, ast.AnnAssign):
            if node.value is not None or not isinstance(node.target, ast.Name):
                dest.update(_target_root_names(node.target))
        elif isinstance(node, ast.AugAssign):
            dest.update(_target_root_names(node.target))
        elif isinstance(node, ast.Delete):
            for t in node.targets:
                dest.update(_target_root_names(t))
        elif isinstance(node, ast.NamedExpr):
            dest.update(_target_root_names(node.target))
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            dest.update(_target_root_names(node.target))
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    dest.update(_target_root_names(item.optional_vars))
        elif isinstance(node, ast.ExceptHandler) and node.name:
            dest.add(node.name)
        elif match_as_cls is not None and isinstance(node, match_as_cls) and node.name:
            dest.add(node.name)
        elif match_star_cls is not None and isinstance(node, match_star_cls) and node.name:
            dest.add(node.name)
        elif match_map_cls is not None and isinstance(node, match_map_cls) and node.rest:
            dest.add(node.rest)

    def _walk_class_body(stmts: list[ast.stmt], dest: set[str], nested: bool) -> None:
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if nested:
                    dest.add(st.name)
                continue
            if isinstance(st, ast.Import):
                for al in st.names:
                    dest.add(al.asname or al.name.split(".", 1)[0])
                continue
            if isinstance(st, ast.ImportFrom):
                for al in st.names:
                    if al.name != "*":
                        dest.add(al.asname or al.name)
                continue
            _record_target_writes(st, dest)
            for child in ast.iter_child_nodes(st):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        dest.add(child.name)
                    continue
                if isinstance(child, ast.stmt):
                    _walk_class_body([child], dest, True)
                else:
                    for sub in ast.walk(child):
                        if isinstance(sub, ast.NamedExpr):
                            dest.update(_target_root_names(sub.target))
                        elif isinstance(sub, ast.Name) and sub.id in _DYNAMIC_PY_BUILTINS:
                            info["has_dynamic_reflection"] = True

    def _walk_nested_module_stmt(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            info["conditional_module_defs"].add(node.name)
            return
        if isinstance(node, ast.Lambda):
            return
        if isinstance(node, ast.Name) and node.id in _DYNAMIC_PY_BUILTINS:
            info["has_dynamic_reflection"] = True
            return
        if isinstance(node, ast.Import):
            for al in node.names:
                info["module_value_writes"].add(al.asname or al.name.split(".", 1)[0])
            return
        if isinstance(node, ast.ImportFrom):
            for al in node.names:
                if al.name == "*":
                    info["has_star_import"] = True
                else:
                    info["module_value_writes"].add(al.asname or al.name)
            return
        _record_target_writes(node, info["module_value_writes"])
        for child in ast.iter_child_nodes(node):
            _walk_nested_module_stmt(child)

    dyn_re = re.compile(
        r"\b(?:" + "|".join(sorted(_DYNAMIC_PY_BUILTINS)) + r")\b"
    )

    for hunk in file_hunks:
        raw_lines = [code.expandtabs(4) for _k, _ln, code in (hunk.get(side_key) or [])]
        if not raw_lines:
            continue
        for chunk in _split_col0_py_chunks(raw_lines):
            chunk_text = "\n".join(chunk)
            if not chunk_text.strip():
                continue
            try:
                tree = ast.parse(chunk_text)
            except SyntaxError:
                # Conservative fallback for truncated col-0 chunks
                first_s = chunk[0].strip()
                if re.match(r"^(?:from\s+\S*\s+import\b|import\s+)", first_s):
                    info["has_unparseable_import"] = True
                saw_dec = False
                for ln in chunk:
                    ls = ln.strip()
                    if re.match(r"^from\s+\S*\s+import\s+\*", ls):
                        info["has_star_import"] = True
                    if dyn_re.search(ls):
                        info["has_dynamic_reflection"] = True
                    if ls.startswith("@"):
                        saw_dec = True
                    elif saw_dec:
                        m_dc = re.match(r"^class\s+([A-Za-z_][A-Za-z0-9_]*)\b", ls)
                        if m_dc:
                            info["decorated_classes"].add(m_dc.group(1))
                        saw_dec = False
                m_top_def = re.match(
                    r"^(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(|^class\s+([A-Za-z_][A-Za-z0-9_]*)\b",
                    first_s,
                )
                if m_top_def:
                    nm = m_top_def.group(1) or m_top_def.group(2)
                    if nm:
                        info["module_def_counts"][nm] = info["module_def_counts"].get(nm, 0) + 1
                elif re.match(r"^(?:if\b|elif\b|else\s*:|try\s*:|except\b|finally\s*:|with\b|async\s+with\b|for\b|async\s+for\b|while\b|match\b)", first_s):
                    for ln in chunk[1:]:
                        ls = ln.strip()
                        m_cd = re.match(
                            r"^(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(|^class\s+([A-Za-z_][A-Za-z0-9_]*)\b",
                            ls,
                        )
                        if m_cd:
                            nm = m_cd.group(1) or m_cd.group(2)
                            if nm:
                                info["conditional_module_defs"].add(nm)
                        m_asgn = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?::[^=]+)?=", ls)
                        if m_asgn:
                            info["module_value_writes"].add(m_asgn.group(1))
                else:
                    m_asgn = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?::[^=]+)?=", first_s)
                    if m_asgn:
                        info["module_value_writes"].add(m_asgn.group(1))
                    m_del = re.match(r"^del\s+([A-Za-z_][A-Za-z0-9_]*)\b", first_s)
                    if m_del:
                        info["module_value_writes"].add(m_del.group(1))
                continue

            for st in tree.body:
                if isinstance(st, ast.ImportFrom):
                    rel_level = int(st.level or 0)
                    mod_dotted = st.module or ""
                    for al in st.names:
                        if al.name == "*":
                            info["has_star_import"] = True
                            continue
                        local_name = al.asname or al.name
                        info["from_imports"].setdefault(local_name, []).append(
                            (rel_level, mod_dotted, al.name)
                        )
                elif isinstance(st, ast.Import):
                    for al in st.names:
                        full_mod = al.name
                        if al.asname:
                            info["mod_imports"].setdefault(al.asname, []).append(full_mod)
                        elif "." in full_mod:
                            top_pkg = full_mod.split(".", 1)[0]
                            existing_top = info["mod_imports"].setdefault(top_pkg, [])
                            if top_pkg not in existing_top:
                                existing_top.append(top_pkg)
                            info["dotted_mod_imports"].setdefault(full_mod, []).append(full_mod)
                        else:
                            info["mod_imports"].setdefault(full_mod, []).append(full_mod)
                elif isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    info["module_def_counts"][st.name] = (
                        info["module_def_counts"].get(st.name, 0) + 1
                    )
                elif isinstance(st, ast.ClassDef):
                    info["module_def_counts"][st.name] = (
                        info["module_def_counts"].get(st.name, 0) + 1
                    )
                    if st.decorator_list or st.keywords:
                        info["decorated_classes"].add(st.name)
                    cls_methods = info["class_method_counts"].setdefault(st.name, {})
                    for mem in st.body:
                        if isinstance(mem, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            cls_methods[mem.name] = cls_methods.get(mem.name, 0) + 1
                    cls_writes = info["class_body_writes"].setdefault(st.name, set())
                    _walk_class_body(st.body, cls_writes, False)
                else:
                    _walk_nested_module_stmt(st)

    return info


def _normalize_concrete_py_path(path_str: str) -> PurePosixPath | None:
    if not path_str or not isinstance(path_str, str):
        return None
    norm = path_str.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.lstrip("/")
    if not norm:
        return None
    p = PurePosixPath(norm)
    if p.suffix.lower() != ".py":
        return None
    if any(part in ("", ".", "..") for part in p.parts):
        return None
    return p


def _py_path_to_module_parts(p: PurePosixPath) -> tuple[str, ...]:
    parts = list(p.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return tuple(parts)


def _module_spec_matches_file(
    caller_file: str,
    rel_level: int,
    mod_dotted: str,
    target_file: str,
) -> bool:
    """Strictly verify whether a Python import spec in caller_file resolves to target_file."""
    caller_p = _normalize_concrete_py_path(caller_file)
    target_p = _normalize_concrete_py_path(target_file)
    if caller_p is None or target_p is None:
        return False
    if caller_p == target_p:
        return False

    target_parts = _py_path_to_module_parts(target_p)
    if not target_parts:
        return False

    caller_dir_parts = caller_p.parent.parts
    if rel_level > 0:
        up = rel_level - 1
        if up > len(caller_dir_parts):
            return False
        base_parts = caller_dir_parts[: len(caller_dir_parts) - up]
        mod_parts = tuple(p for p in (mod_dotted or "").split(".") if p)
        expected_parts = tuple(base_parts) + mod_parts
        return bool(expected_parts) and target_parts == expected_parts

    expected_parts = tuple(p for p in (mod_dotted or "").split(".") if p)
    if not expected_parts:
        return False
    if target_parts == expected_parts:
        return True
    if (
        len(target_parts) > len(expected_parts)
        and target_parts[-len(expected_parts) :] == expected_parts
        and target_parts[: -len(expected_parts)] == ("src",)
        and caller_dir_parts[:1] == ("src",)
    ):
        return True
    return False


def _extract_imported_modules_from_side(
    side_code: list[tuple[str, int, str]],
) -> dict[str, str]:
    """Return {local_name: full_mod_dotted} preserving full dotted module paths."""
    b = _analyze_py_file_module_bindings([{"new_side_code": side_code}])
    mods: dict[str, str] = {}
    for local_name, specs in b["mod_imports"].items():
        if len(specs) == 1:
            mods[local_name] = specs[0]
    for dotted_name, specs in b["dotted_mod_imports"].items():
        if len(specs) == 1:
            mods[dotted_name] = specs[0]
    return mods


def _collect_direct_returns(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[tuple[list[tuple[list[ast.stmt], int, bool]], ast.Return]]:
    """Collect all direct `return` statements inside fn_node (excluding nested def/class/lambda)."""
    results: list[tuple[list[tuple[list[ast.stmt], int, bool]], ast.Return]] = []
    try_star_cls = getattr(ast, "TryStar", None)
    match_cls = getattr(ast, "Match", None)

    def _walk_block(
        stmts: list[ast.stmt],
        parent_chain: list[tuple[list[ast.stmt], int, bool]],
        crossed_loop: bool,
    ) -> None:
        for idx, st in enumerate(stmts):
            cur_chain = parent_chain + [(stmts, idx, crossed_loop)]
            if isinstance(st, ast.Return):
                results.append((cur_chain, st))
            elif isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            elif isinstance(st, ast.If):
                _walk_block(st.body, cur_chain, False)
                _walk_block(st.orelse, cur_chain, False)
            elif isinstance(st, (ast.For, ast.AsyncFor, ast.While)):
                _walk_block(st.body, cur_chain, True)
                _walk_block(st.orelse, cur_chain, False)
            elif isinstance(st, (ast.With, ast.AsyncWith)):
                _walk_block(st.body, cur_chain, False)
            elif isinstance(st, ast.Try):
                _walk_block(st.body, cur_chain, False)
                for h in st.handlers:
                    _walk_block(h.body, cur_chain, False)
                _walk_block(st.orelse, cur_chain, False)
                _walk_block(st.finalbody, cur_chain, False)
            elif try_star_cls is not None and isinstance(st, try_star_cls):
                _walk_block(st.body, cur_chain, False)
                for h in st.handlers:
                    _walk_block(h.body, cur_chain, False)
                _walk_block(st.orelse, cur_chain, False)
                _walk_block(st.finalbody, cur_chain, False)
            elif match_cls is not None and isinstance(st, match_cls):
                for case in st.cases:
                    _walk_block(case.body, cur_chain, False)

    _walk_block(fn_node.body, [], False)
    return results


def _stmts_always_return(stmts: list[ast.stmt]) -> bool:
    """Return True iff every control-flow path through stmts exits via return or raise."""
    try_star_cls = getattr(ast, "TryStar", None)
    for st in stmts:
        if isinstance(st, (ast.Return, ast.Raise)):
            return True
        if isinstance(st, ast.If):
            if (
                st.body
                and st.orelse
                and _stmts_always_return(st.body)
                and _stmts_always_return(st.orelse)
            ):
                return True
        elif isinstance(st, (ast.With, ast.AsyncWith)):
            if st.body and _stmts_always_return(st.body):
                return True
        elif isinstance(st, ast.Try) or (try_star_cls is not None and isinstance(st, try_star_cls)):
            if st.finalbody and _stmts_always_return(st.finalbody):
                return True
            body_ret = _stmts_always_return(st.body) or (
                bool(st.orelse) and _stmts_always_return(st.orelse)
            )
            if body_ret and all(_stmts_always_return(h.body) for h in st.handlers):
                return True
    return False


def _fn_contains_direct_yield(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> bool:
    def _walk(node: ast.AST) -> bool:
        if isinstance(node, (ast.Yield, ast.YieldFrom)):
            return True
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            if _walk(child):
                return True
        return False

    return any(_walk(st) for st in fn_node.body)


def _node_mentions_name(node: ast.AST, name: str) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and sub.id == name:
            return True
        if isinstance(sub, ast.arg) and sub.arg == name:
            return True
        if isinstance(sub, ast.ExceptHandler) and sub.name == name:
            return True
        if isinstance(sub, (ast.Global, ast.Nonlocal)) and name in sub.names:
            return True
        if isinstance(sub, ast.alias):
            bound = sub.asname or sub.name.split(".", 1)[0]
            if bound == name:
                return True
    return False


def _fn_global_or_nonlocal_names(fn_node: ast.AST) -> set[str]:
    names: set[str] = set()
    for sub in ast.walk(fn_node):
        if isinstance(sub, (ast.Global, ast.Nonlocal)):
            names.update(sub.names)
    return names


def _resolve_straight_line_var(
    expr: ast.expr,
    block_chain: list[tuple[list[ast.stmt], int, bool]],
    fn_node: ast.AST,
) -> ast.expr | None:
    """Resolve `expr` directly or via a provably single-use unaliased local assignment."""
    if not isinstance(expr, ast.Name):
        return expr
    var_name = expr.id
    if isinstance(fn_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        args_spec = fn_node.args
        param_names: set[str] = {
            a.arg
            for a in (
                list(args_spec.posonlyargs)
                + list(args_spec.args)
                + list(args_spec.kwonlyargs)
            )
        }
        if args_spec.vararg:
            param_names.add(args_spec.vararg.arg)
        if args_spec.kwarg:
            param_names.add(args_spec.kwarg.arg)
        if var_name in param_names:
            return None
    if var_name in _fn_global_or_nonlocal_names(fn_node):
        return None

    forbidden_enclosing: tuple[type[ast.AST], ...] = (
        ast.Try,
        ast.With,
        ast.AsyncWith,
        ast.For,
        ast.AsyncFor,
        ast.While,
    )
    try_star_cls = getattr(ast, "TryStar", None)
    if try_star_cls is not None:
        forbidden_enclosing = forbidden_enclosing + (try_star_cls,)
    match_cls = getattr(ast, "Match", None)
    if match_cls is not None:
        forbidden_enclosing = forbidden_enclosing + (match_cls,)

    for pos in range(len(block_chain)):
        p_stmts, p_idx, p_crossed = block_chain[pos]
        if p_crossed:
            return None
        if pos < len(block_chain) - 1:
            if isinstance(p_stmts[p_idx], forbidden_enclosing):
                return None

    found_target: ast.Name | None = None
    found_value: ast.expr | None = None

    for depth, (stmts, idx, crossed_loop) in enumerate(reversed(block_chain)):
        for i in range(idx - 1, -1, -1):
            st = stmts[i]
            if (
                isinstance(st, ast.Assign)
                and len(st.targets) == 1
                and isinstance(st.targets[0], ast.Name)
                and st.targets[0].id == var_name
            ):
                if _node_mentions_name(st.value, var_name):
                    return None
                found_target = st.targets[0]
                found_value = st.value
                break
            if (
                isinstance(st, ast.AnnAssign)
                and isinstance(st.target, ast.Name)
                and st.target.id == var_name
                and st.value is not None
            ):
                if _node_mentions_name(st.value, var_name):
                    return None
                found_target = st.target
                found_value = st.value
                break
            if _node_mentions_name(st, var_name):
                return None
        if found_target is not None:
            break

        if crossed_loop:
            return None
        parent_pos = len(block_chain) - 2 - depth
        if parent_pos >= 0:
            p_stmts, p_idx, _ = block_chain[parent_pos]
            enclosing_st = p_stmts[p_idx]
            if isinstance(enclosing_st, ast.If) and _node_mentions_name(enclosing_st.test, var_name):
                return None

    if found_target is None or found_value is None:
        return None

    # Enforce strict 2-occurrence single-use unaliased local invariant across entire fn_node
    total_refs = 0
    seen_target = False
    seen_expr = False
    match_as_cls = getattr(ast, "MatchAs", None)
    match_star_cls = getattr(ast, "MatchStar", None)
    match_map_cls = getattr(ast, "MatchMapping", None)

    for sub in ast.walk(fn_node):
        if isinstance(sub, ast.Name) and sub.id == var_name:
            total_refs += 1
            if sub is found_target and isinstance(sub.ctx, ast.Store):
                seen_target = True
            elif sub is expr and isinstance(sub.ctx, ast.Load):
                seen_expr = True
        elif isinstance(sub, ast.arg) and sub.arg == var_name:
            total_refs += 1
        elif isinstance(sub, ast.ExceptHandler) and sub.name == var_name:
            total_refs += 1
        elif isinstance(sub, ast.alias):
            bound = sub.asname or sub.name.split(".", 1)[0]
            if bound == var_name:
                total_refs += 1
        elif isinstance(sub, (ast.Global, ast.Nonlocal)):
            for nm in sub.names:
                if nm == var_name:
                    total_refs += 1
        elif (
            sub is not fn_node
            and isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and sub.name == var_name
        ):
            total_refs += 1
        elif match_as_cls is not None and isinstance(sub, match_as_cls) and sub.name == var_name:
            total_refs += 1
        elif match_star_cls is not None and isinstance(sub, match_star_cls) and sub.name == var_name:
            total_refs += 1
        elif match_map_cls is not None and isinstance(sub, match_map_cls) and sub.rest == var_name:
            total_refs += 1

    if total_refs != 2 or not seen_target or not seen_expr:
        return None
    return found_value


def _extract_unique_dict_key_value(
    dict_node: ast.Dict,
    sym: str,
) -> ast.expr | None:
    """Return the unique AST value expression for string key `sym`, ensuring no later overwrite."""
    hit_idx: int | None = None
    for idx, k in enumerate(dict_node.keys):
        if isinstance(k, ast.Constant) and type(k.value) is str and k.value == sym:
            if hit_idx is not None:
                return None
            hit_idx = idx
    if hit_idx is None:
        return None
    for k in dict_node.keys[hit_idx + 1 :]:
        if k is None:
            return None
        if not (isinstance(k, ast.Constant) and type(k.value) is str):
            return None
    return dict_node.values[hit_idx]


def _extract_call_info(
    call_node: ast.Call,
    imported_mods: set[str] | dict[str, Any],
) -> tuple[str, ast.Call, str | None] | None:
    """Validate call_node has no splats/duplicate kwargs and extract (callee, call, receiver_or_mod)."""
    if any(isinstance(a, ast.Starred) for a in call_node.args):
        return None
    seen_kw: set[str] = set()
    for kw in call_node.keywords:
        if kw.arg is None or kw.arg in seen_kw:
            return None
        seen_kw.add(kw.arg)
    if isinstance(call_node.func, ast.Name):
        return call_node.func.id, call_node, None
    if isinstance(call_node.func, ast.Attribute):
        parts: list[str] = []
        cur: ast.AST = call_node.func.value
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
            parts.reverse()
            base = ".".join(parts)
            if (len(parts) == 1 and base in ("self", "cls")) or base in imported_mods:
                return call_node.func.attr, call_node, base
    return None


def _extract_helper_call_from_return(
    ret_expr: ast.expr,
    block_chain: list[tuple[list[ast.stmt], int, bool]],
    fn_node: ast.AST,
    sym: str,
    imported_mods: set[str] | dict[str, Any],
) -> tuple[str, ast.Call, str | None, bool] | None:
    """Extract propagated helper call from a caller return expression."""
    resolved = _resolve_straight_line_var(ret_expr, block_chain, fn_node)
    if resolved is None:
        return None

    is_awaited = False
    inner = resolved
    if isinstance(inner, ast.Await):
        is_awaited = True
        inner = inner.value

    if isinstance(inner, ast.Call):
        info = _extract_call_info(inner, imported_mods)
        if info is None:
            return None
        return info[0], info[1], info[2], is_awaited

    if isinstance(inner, ast.Dict) and not is_awaited:
        last_unpack_idx: int | None = None
        for idx, k in enumerate(inner.keys):
            if k is None:
                last_unpack_idx = idx
        if last_unpack_idx is None:
            return None
        for k in inner.keys[last_unpack_idx + 1 :]:
            if k is None:
                return None
            if not (isinstance(k, ast.Constant) and type(k.value) is str):
                return None
            if k.value == sym:
                return None
        unpack_val = _resolve_straight_line_var(inner.values[last_unpack_idx], block_chain, fn_node)
        if unpack_val is None:
            return None
        unpack_awaited = False
        if isinstance(unpack_val, ast.Await):
            unpack_awaited = True
            unpack_val = unpack_val.value
        if not isinstance(unpack_val, ast.Call):
            return None
        info = _extract_call_info(unpack_val, imported_mods)
        if info is None:
            return None
        return info[0], info[1], info[2], unpack_awaited

    return None


def _target_root_names(target: ast.AST) -> set[str]:
    names: set[str] = set()
    if isinstance(target, ast.Name):
        names.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            names.update(_target_root_names(elt))
    elif isinstance(target, ast.Starred):
        names.update(_target_root_names(target.value))
    elif isinstance(target, (ast.Subscript, ast.Attribute)):
        cur: ast.AST = target
        while isinstance(cur, (ast.Subscript, ast.Attribute)):
            cur = cur.value
        if isinstance(cur, ast.Name):
            names.add(cur.id)
    return names


def _collect_fn_bound_names(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """Collect all parameter and locally bound/declared names anywhere in fn_node."""
    bound: set[str] = set()
    args_spec = fn_node.args
    for a in list(args_spec.posonlyargs) + list(args_spec.args) + list(args_spec.kwonlyargs):
        bound.add(a.arg)
    if args_spec.vararg:
        bound.add(args_spec.vararg.arg)
    if args_spec.kwarg:
        bound.add(args_spec.kwarg.arg)

    match_as_cls = getattr(ast, "MatchAs", None)
    match_star_cls = getattr(ast, "MatchStar", None)
    match_map_cls = getattr(ast, "MatchMapping", None)

    def _walk(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
            return
        if isinstance(node, ast.Lambda):
            return
        if isinstance(node, ast.Assign):
            for t in node.targets:
                bound.update(_target_root_names(t))
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            bound.update(_target_root_names(node.target))
        elif isinstance(node, ast.NamedExpr):
            bound.update(_target_root_names(node.target))
        elif isinstance(node, ast.Delete):
            for t in node.targets:
                bound.update(_target_root_names(t))
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            bound.update(_target_root_names(node.target))
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    bound.update(_target_root_names(item.optional_vars))
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, ast.Import):
            for al in node.names:
                bound.add(al.asname or al.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            for al in node.names:
                if al.name != "*":
                    bound.add(al.asname or al.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)
        elif match_as_cls is not None and isinstance(node, match_as_cls) and node.name:
            bound.add(node.name)
        elif match_star_cls is not None and isinstance(node, match_star_cls) and node.name:
            bound.add(node.name)
        elif match_map_cls is not None and isinstance(node, match_map_cls) and node.rest:
            bound.add(node.rest)

        for child in ast.iter_child_nodes(node):
            _walk(child)

    for st in fn_node.body:
        _walk(st)
    return bound


def _name_written_in_fn_body(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    target_name: str,
) -> bool:
    """Return True iff target_name is assigned, deleted, re-bound, or mutated in fn_node.body."""
    match_as_cls = getattr(ast, "MatchAs", None)
    match_star_cls = getattr(ast, "MatchStar", None)
    match_map_cls = getattr(ast, "MatchMapping", None)

    def _walk(node: ast.AST) -> bool:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            return node.name == target_name
        if isinstance(node, ast.Lambda):
            return False
        if isinstance(node, ast.Assign):
            if any(target_name in _target_root_names(t) for t in node.targets):
                return True
        elif isinstance(node, ast.AnnAssign):
            if (node.value is not None or not isinstance(node.target, ast.Name)) and (
                target_name in _target_root_names(node.target)
            ):
                return True
        elif isinstance(node, ast.AugAssign):
            if target_name in _target_root_names(node.target):
                return True
        elif isinstance(node, ast.Delete):
            if any(target_name in _target_root_names(t) for t in node.targets):
                return True
        elif isinstance(node, ast.NamedExpr):
            if target_name in _target_root_names(node.target):
                return True
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            if target_name in _target_root_names(node.target):
                return True
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None and target_name in _target_root_names(item.optional_vars):
                    return True
        elif isinstance(node, ast.ExceptHandler) and node.name == target_name:
            return True
        elif isinstance(node, (ast.Global, ast.Nonlocal)) and target_name in node.names:
            return True
        elif isinstance(node, ast.Import):
            for al in node.names:
                if (al.asname or al.name.split(".", 1)[0]) == target_name:
                    return True
        elif isinstance(node, ast.ImportFrom):
            for al in node.names:
                if al.name != "*" and (al.asname or al.name) == target_name:
                    return True
        elif match_as_cls is not None and isinstance(node, match_as_cls) and node.name == target_name:
            return True
        elif match_star_cls is not None and isinstance(node, match_star_cls) and node.name == target_name:
            return True
        elif match_map_cls is not None and isinstance(node, match_map_cls) and node.rest == target_name:
            return True
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _MUTATING_METHODS
            and target_name in _target_root_names(node.func.value)
        ):
            return True

        for child in ast.iter_child_nodes(node):
            if _walk(child):
                return True
        return False

    return any(_walk(st) for st in fn_node.body)


def _analyze_helper_writes_and_aliases(
    helper_fn: ast.FunctionDef | ast.AsyncFunctionDef,
) -> tuple[bool, set[str], dict[str, str]]:
    """Return (param_mutated, local_writes, pure_local_aliases_to_param) for helper_fn."""
    args_spec = helper_fn.args
    param_names: set[str] = set()
    for a in list(args_spec.posonlyargs) + list(args_spec.args) + list(args_spec.kwonlyargs):
        param_names.add(a.arg)
    if args_spec.vararg:
        param_names.add(args_spec.vararg.arg)
    if args_spec.kwarg:
        param_names.add(args_spec.kwarg.arg)

    write_counts: dict[str, int] = {}
    global_or_nonlocal: set[str] = set()
    param_mutated = False
    match_cls = getattr(ast, "Match", None)
    match_as_cls = getattr(ast, "MatchAs", None)
    match_star_cls = getattr(ast, "MatchStar", None)
    match_map_cls = getattr(ast, "MatchMapping", None)

    def _record_writes(names: set[str]) -> None:
        nonlocal param_mutated
        for nm in names:
            write_counts[nm] = write_counts.get(nm, 0) + 1
            if nm in param_names:
                param_mutated = True

    def _walk(node: ast.AST) -> None:
        nonlocal param_mutated
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            global_or_nonlocal.update(node.names)
            if set(node.names) & param_names:
                param_mutated = True
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            _record_writes({node.name})
            for sub in ast.walk(node):
                if isinstance(sub, (ast.Global, ast.Nonlocal)):
                    global_or_nonlocal.update(sub.names)
                    if set(sub.names) & param_names:
                        param_mutated = True
            return
        if isinstance(node, ast.Lambda):
            return
        if isinstance(node, ast.Assign):
            for t in node.targets:
                _record_writes(_target_root_names(t))
        elif isinstance(node, ast.AnnAssign):
            if node.value is not None or not isinstance(node.target, ast.Name):
                _record_writes(_target_root_names(node.target))
        elif isinstance(node, ast.AugAssign):
            _record_writes(_target_root_names(node.target))
        elif isinstance(node, ast.Delete):
            for t in node.targets:
                _record_writes(_target_root_names(t))
        elif isinstance(node, ast.NamedExpr):
            _record_writes(_target_root_names(node.target))
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            _record_writes(_target_root_names(node.target))
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    _record_writes(_target_root_names(item.optional_vars))
        elif isinstance(node, ast.ExceptHandler) and node.name:
            _record_writes({node.name})
        elif match_as_cls is not None and isinstance(node, match_as_cls) and node.name:
            _record_writes({node.name})
        elif match_star_cls is not None and isinstance(node, match_star_cls) and node.name:
            _record_writes({node.name})
        elif match_map_cls is not None and isinstance(node, match_map_cls) and node.rest:
            _record_writes({node.rest})
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _MUTATING_METHODS
        ):
            _record_writes(_target_root_names(node.func.value))

        for child in ast.iter_child_nodes(node):
            _walk(child)

    for st in helper_fn.body:
        _walk(st)

    if param_mutated:
        return True, set(write_counts), {}

    pure_aliases: dict[str, str] = {}
    for st in helper_fn.body:
        if isinstance(st, (ast.Return, ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try)) or (
            match_cls is not None and isinstance(st, match_cls)
        ):
            break
        lhs_name: str | None = None
        rhs_node: ast.expr | None = None
        if (
            isinstance(st, ast.Assign)
            and len(st.targets) == 1
            and isinstance(st.targets[0], ast.Name)
        ):
            lhs_name = st.targets[0].id
            rhs_node = st.value
        elif (
            isinstance(st, ast.AnnAssign)
            and isinstance(st.target, ast.Name)
            and st.value is not None
        ):
            lhs_name = st.target.id
            rhs_node = st.value
        if (
            lhs_name
            and isinstance(rhs_node, ast.Name)
            and lhs_name not in param_names
            and lhs_name not in global_or_nonlocal
            and write_counts.get(lhs_name, 0) == 1
        ):
            src = rhs_node.id
            if src in param_names:
                pure_aliases[lhs_name] = src
            elif src in pure_aliases:
                pure_aliases[lhs_name] = pure_aliases[src]

    return False, set(write_counts), pure_aliases


def _bind_py_call_args(
    args_spec: ast.arguments,
    call_node: ast.Call,
    receiver_name: str | None = None,
) -> dict[str, tuple[ast.expr, bool]] | None:
    """Bind call_node args/keywords to helper_fn's ast.arguments. Returns {param: (expr, from_default)}."""
    call_pos: list[ast.expr] = []
    if receiver_name is not None:
        call_pos.append(ast.Name(id=receiver_name, ctx=ast.Load()))
    call_pos.extend(call_node.args)

    posonly = list(args_spec.posonlyargs)
    regular = list(args_spec.args)
    positional = posonly + regular
    kwonly = list(args_spec.kwonlyargs)
    posonly_names = {a.arg for a in posonly}
    regular_names = {a.arg for a in regular}
    kwonly_names = {a.arg for a in kwonly}
    default_offset = len(positional) - len(args_spec.defaults)

    bound: dict[str, tuple[ast.expr, bool]] = {}
    extra_pos: list[ast.expr] = []
    extra_kw: dict[str, ast.expr] = {}

    for idx, arg_expr in enumerate(call_pos):
        if idx < len(positional):
            bound[positional[idx].arg] = (arg_expr, False)
        elif args_spec.vararg is not None:
            extra_pos.append(arg_expr)
        else:
            return None

    for kw in call_node.keywords:
        kname = kw.arg
        if kname is None:
            return None
        if kname in posonly_names:
            if args_spec.kwarg is not None:
                extra_kw[kname] = kw.value
            else:
                return None
        elif kname in regular_names or kname in kwonly_names:
            if kname in bound:
                return None
            bound[kname] = (kw.value, False)
        elif args_spec.kwarg is not None:
            extra_kw[kname] = kw.value
        else:
            return None

    for idx, a in enumerate(positional):
        if a.arg not in bound:
            if idx >= default_offset:
                bound[a.arg] = (args_spec.defaults[idx - default_offset], True)
            else:
                return None

    for idx, a in enumerate(kwonly):
        if a.arg not in bound:
            if idx < len(args_spec.kw_defaults) and args_spec.kw_defaults[idx] is not None:
                bound[a.arg] = (args_spec.kw_defaults[idx], True)
            else:
                return None

    if args_spec.vararg is not None:
        bound[args_spec.vararg.arg] = (ast.Tuple(elts=list(extra_pos), ctx=ast.Load()), False)
    if args_spec.kwarg is not None:
        bound[args_spec.kwarg.arg] = (
            ast.Dict(
                keys=[ast.Constant(value=k) for k in extra_kw],
                values=list(extra_kw.values()),
            ),
            False,
        )
    return bound


def _expr_free_names(node: ast.AST) -> set[str]:
    """Collect free ast.Name ids in an expression (excluding lambda/comprehension targets)."""
    free: set[str] = set()

    def _walk(cur: ast.AST, shadowed: frozenset[str]) -> None:
        if isinstance(cur, ast.Name):
            if isinstance(cur.ctx, ast.Load) and cur.id not in shadowed:
                free.add(cur.id)
            return
        if isinstance(cur, ast.Lambda):
            lbound = set(shadowed)
            for a in list(cur.args.posonlyargs) + list(cur.args.args) + list(cur.args.kwonlyargs):
                lbound.add(a.arg)
            if cur.args.vararg:
                lbound.add(cur.args.vararg.arg)
            if cur.args.kwarg:
                lbound.add(cur.args.kwarg.arg)
            for d in cur.args.defaults:
                _walk(d, shadowed)
            for d in cur.args.kw_defaults:
                if d is not None:
                    _walk(d, shadowed)
            _walk(cur.body, frozenset(lbound))
            return
        if isinstance(cur, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            cur_s = set(shadowed)
            for gen in cur.generators:
                _walk(gen.iter, frozenset(cur_s))
                cur_s.update(_target_root_names(gen.target))
                for cond in gen.ifs:
                    _walk(cond, frozenset(cur_s))
            if isinstance(cur, ast.DictComp):
                _walk(cur.key, frozenset(cur_s))
                _walk(cur.value, frozenset(cur_s))
            else:
                _walk(cur.elt, frozenset(cur_s))
            return
        for child in ast.iter_child_nodes(cur):
            _walk(child, shadowed)

    _walk(node, frozenset())
    return free


def _rename_ast_names(expr: ast.expr, rename_map: dict[str, str]) -> ast.expr:
    """Return a deep copy of expr with free Load ast.Name nodes renamed via rename_map."""
    cloned = copy.deepcopy(expr)
    if not rename_map:
        return cloned

    def _xform(node: ast.AST, shadowed: frozenset[str]) -> ast.AST:
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load) and node.id not in shadowed and node.id in rename_map:
                node.id = rename_map[node.id]
            return node
        if isinstance(node, ast.Lambda):
            lbound = set(shadowed)
            for a in list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs):
                lbound.add(a.arg)
            if node.args.vararg:
                lbound.add(node.args.vararg.arg)
            if node.args.kwarg:
                lbound.add(node.args.kwarg.arg)
            node.args.defaults = [_xform(d, shadowed) for d in node.args.defaults]
            node.args.kw_defaults = [
                _xform(d, shadowed) if d is not None else None for d in node.args.kw_defaults
            ]
            node.body = _xform(node.body, frozenset(lbound))
            return node
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            cur_s = set(shadowed)
            for gen in node.generators:
                gen.iter = _xform(gen.iter, frozenset(cur_s))
                cur_s.update(_target_root_names(gen.target))
                gen.ifs = [_xform(cond, frozenset(cur_s)) for cond in gen.ifs]
            if isinstance(node, ast.DictComp):
                node.key = _xform(node.key, frozenset(cur_s))
                node.value = _xform(node.value, frozenset(cur_s))
            else:
                node.elt = _xform(node.elt, frozenset(cur_s))
            return node
        for field, val in ast.iter_fields(node):
            if isinstance(val, list):
                setattr(
                    node,
                    field,
                    [_xform(item, shadowed) if isinstance(item, ast.AST) else item for item in val],
                )
            elif isinstance(val, ast.AST):
                setattr(node, field, _xform(val, shadowed))
        return node

    return _xform(cloned, frozenset())


def _collect_module_shadowed_names(mod_bindings: dict[str, Any]) -> set[str]:
    """Collect all module-level bound/imported/assigned names that could shadow Python builtins."""
    names: set[str] = set()
    names.update((mod_bindings.get("module_def_counts") or {}).keys())
    names.update((mod_bindings.get("from_imports") or {}).keys())
    names.update((mod_bindings.get("mod_imports") or {}).keys())
    names.update(mod_bindings.get("module_value_writes") or set())
    names.update(mod_bindings.get("conditional_module_defs") or set())
    return names


def _extract_fn_param_names(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> set[str]:
    args_spec = fn_node.args
    params: set[str] = {
        a.arg
        for a in (
            list(args_spec.posonlyargs)
            + list(args_spec.args)
            + list(args_spec.kwonlyargs)
        )
    }
    if args_spec.vararg:
        params.add(args_spec.vararg.arg)
    if args_spec.kwarg:
        params.add(args_spec.kwarg.arg)
    return params


def _extract_fn_unmutated_params(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> set[str]:
    all_params = _extract_fn_param_names(fn_node)
    return {p for p in all_params if not _name_written_in_fn_body(fn_node, p)}


def _extract_fn_param_defaults(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> dict[str, ast.expr]:
    """Map parameter name -> default AST expression for all params with defaults in fn_node."""
    defaults_map: dict[str, ast.expr] = {}
    args_spec = fn_node.args
    positional = list(args_spec.posonlyargs) + list(args_spec.args)
    if args_spec.defaults:
        offset = len(positional) - len(args_spec.defaults)
        for idx, d_expr in enumerate(args_spec.defaults):
            p_idx = offset + idx
            if 0 <= p_idx < len(positional):
                defaults_map[positional[p_idx].arg] = d_expr
    for kw_arg, kw_def in zip(args_spec.kwonlyargs, args_spec.kw_defaults):
        if kw_def is not None:
            defaults_map[kw_arg.arg] = kw_def
    return defaults_map


def _fn_defaults_pure_and_compatible(
    old_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    new_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    shadowed_mod: set[str] | frozenset[str],
) -> tuple[bool, str]:
    """Verify every default expr is provably pure (no globals/impure calls/attrs) and unchanged for existing params."""
    old_defs = _extract_fn_param_defaults(old_fn)
    new_defs = _extract_fn_param_defaults(new_fn)
    for pname, d_expr in old_defs.items():
        if not _is_provably_pure_value_expr(d_expr, frozenset(), shadowed_mod):
            return False, f"parameter '{pname}' has non-pure or global default expression"
        if pname in new_defs:
            if ast.dump(d_expr, include_attributes=False) != ast.dump(
                new_defs[pname], include_attributes=False
            ):
                return False, f"parameter '{pname}' default value changed"
    old_posonly = list(old_fn.args.posonlyargs)
    new_posonly = list(new_fn.args.posonlyargs)
    for i in range(min(len(old_posonly), len(new_posonly))):
        op_nm = old_posonly[i].arg
        np_nm = new_posonly[i].arg
        if op_nm in old_defs and np_nm in new_defs:
            if ast.dump(old_defs[op_nm], include_attributes=False) != ast.dump(
                new_defs[np_nm], include_attributes=False
            ):
                return False, f"positional-only parameter slot {i} default value changed"
    for pname, d_expr in new_defs.items():
        if not _is_provably_pure_value_expr(d_expr, frozenset(), shadowed_mod):
            return False, f"parameter '{pname}' has non-pure or global default expression"
    return True, ""


def _value_ast_canon(expr: ast.AST) -> str:
    """Return a canonical AST representation for pure value and default comparisons."""
    return ast.dump(expr, include_attributes=False)


def _verify_fn_param_binding_compatibility(
    old_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    new_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    shadowed_mod: set[str] | frozenset[str] | None = None,
) -> tuple[bool, dict[str, str], str]:
    """Verify strict Python parameter call-binding compatibility between old_fn and new_fn.

    Returns `(is_compatible, param_slot_map, reason)` where `param_slot_map` maps
    existing `old_fn` parameter names to their bound `new_fn` parameter names.
    """
    if type(old_fn) is not type(new_fn):
        return False, {}, "sync/async calling convention changed"
    if _decorator_signature(old_fn) != _decorator_signature(new_fn):
        return False, {}, "function decorators changed"

    old_all_params = _extract_fn_param_names(old_fn)
    new_all_params = _extract_fn_param_names(new_fn)
    param_names = old_all_params | new_all_params
    default_shadowed = param_names | (set(shadowed_mod) if shadowed_mod else set())

    for d_expr in list(old_fn.args.defaults) + list(new_fn.args.defaults):
        if not _is_provably_pure_value_expr(d_expr, frozenset(), default_shadowed):
            return False, {}, "impure default expression"
    for d_expr in list(old_fn.args.kw_defaults) + list(new_fn.args.kw_defaults):
        if d_expr is not None and not _is_provably_pure_value_expr(
            d_expr, frozenset(), default_shadowed
        ):
            return False, {}, "impure default expression"

    def _build_pos_defaults(
        pos_args: list[ast.arg],
        defaults: list[ast.expr],
    ) -> dict[int, ast.expr]:
        out: dict[int, ast.expr] = {}
        if defaults:
            offset = len(pos_args) - len(defaults)
            for idx, d_expr in enumerate(defaults):
                slot = offset + idx
                if 0 <= slot < len(pos_args):
                    out[slot] = d_expr
        return out

    raw_old_pos = list(old_fn.args.posonlyargs) + list(old_fn.args.args)
    raw_new_pos = list(new_fn.args.posonlyargs) + list(new_fn.args.args)
    old_n_posonly = len(old_fn.args.posonlyargs)
    new_n_posonly = len(new_fn.args.posonlyargs)
    old_pos_defs = _build_pos_defaults(raw_old_pos, list(old_fn.args.defaults))
    new_pos_defs = _build_pos_defaults(raw_new_pos, list(new_fn.args.defaults))

    param_slot_map: dict[str, str] = {}
    if (
        raw_old_pos
        and raw_new_pos
        and raw_old_pos[0].arg == raw_new_pos[0].arg
        and raw_old_pos[0].arg in ("self", "cls")
        and (old_n_posonly > 0) == (new_n_posonly > 0)
        and 0 not in old_pos_defs
        and 0 not in new_pos_defs
    ):
        receiver_name = raw_old_pos[0].arg
        param_slot_map[receiver_name] = receiver_name
        old_pos = raw_old_pos[1:]
        new_pos = raw_new_pos[1:]
        old_n_posonly = max(0, old_n_posonly - 1)
        new_n_posonly = max(0, new_n_posonly - 1)
        old_pos_defs = {k - 1: v for k, v in old_pos_defs.items()}
        new_pos_defs = {k - 1: v for k, v in new_pos_defs.items()}
    else:
        old_pos = raw_old_pos
        new_pos = raw_new_pos

    # (a) Dropped positional parameter (including positional -> kwonly)
    if len(new_pos) < len(old_pos):
        return False, {}, "positional parameter dropped or moved to keyword-only"

    # (b) Existing *args preserved and no positional param inserted before *args
    if old_fn.args.vararg is not None:
        if new_fn.args.vararg is None:
            return False, {}, "removed *vararg parameter"
        if len(new_pos) != len(old_pos):
            return False, {}, "inserted positional parameter before *vararg"

    # (c) Existing **kwargs preserved
    if old_fn.args.kwarg is not None and new_fn.args.kwarg is None:
        return False, {}, "removed **kwarg parameter"

    # (d) Existing positional slots 0 .. len(old_pos) - 1
    for i in range(len(old_pos)):
        op = old_pos[i]
        np = new_pos[i]
        op_kind = "posonly" if i < old_n_posonly else "pos_or_kw"
        np_kind = "posonly" if i < new_n_posonly else "pos_or_kw"
        if op_kind == "pos_or_kw":
            if np_kind != "pos_or_kw":
                return (
                    False,
                    {},
                    f"parameter '{op.arg}' changed kind from pos_or_kw to {np_kind}",
                )
            if np.arg != op.arg:
                return (
                    False,
                    {},
                    f"positional parameter at slot {i} shifted/renamed ('{op.arg}' -> '{np.arg}')",
                )
            param_slot_map[op.arg] = np.arg
        else:
            if np_kind not in ("posonly", "pos_or_kw"):
                return (
                    False,
                    {},
                    f"posonly parameter '{op.arg}' changed to incompatible kind {np_kind}",
                )
            if old_fn.args.kwarg is not None and np_kind == "pos_or_kw":
                return (
                    False,
                    {},
                    f"posonly parameter '{op.arg}' widened to pos_or_kw with **kwargs present",
                )
            param_slot_map[op.arg] = np.arg

        if i in old_pos_defs:
            if i not in new_pos_defs:
                return False, {}, f"optional parameter '{op.arg}' became required"
            if _value_ast_canon(old_pos_defs[i]) != _value_ast_canon(new_pos_defs[i]):
                return False, {}, f"default value changed for parameter '{op.arg}'"

    # (e) Appended positional parameters len(old_pos) .. len(new_pos) - 1 (old vararg is None)
    for j in range(len(old_pos), len(new_pos)):
        np = new_pos[j]
        np_kind = "posonly" if j < new_n_posonly else "pos_or_kw"
        if j not in new_pos_defs:
            return False, {}, f"added required positional parameter '{np.arg}'"
        if np.arg in old_all_params:
            return (
                False,
                {},
                f"appended positional parameter '{np.arg}' collides with existing parameter",
            )
        if old_fn.args.kwarg is not None and np_kind == "pos_or_kw":
            return (
                False,
                {},
                f"appended pos_or_kw parameter '{np.arg}' steals key from **kwargs",
            )

    # (f) Keyword-only parameters
    old_kw_defs: dict[str, ast.expr | None] = {
        kw.arg: d_expr
        for kw, d_expr in zip(old_fn.args.kwonlyargs, old_fn.args.kw_defaults)
    }
    new_kw_defs: dict[str, ast.expr | None] = {
        kw.arg: d_expr
        for kw, d_expr in zip(new_fn.args.kwonlyargs, new_fn.args.kw_defaults)
    }
    for okw in old_fn.args.kwonlyargs:
        if okw.arg not in new_kw_defs:
            return False, {}, f"keyword-only parameter '{okw.arg}' removed or changed kind"
        d_old = old_kw_defs[okw.arg]
        d_new = new_kw_defs[okw.arg]
        if d_old is not None:
            if d_new is None:
                return (
                    False,
                    {},
                    f"optional keyword-only parameter '{okw.arg}' became required",
                )
            if _value_ast_canon(d_old) != _value_ast_canon(d_new):
                return (
                    False,
                    {},
                    f"default value changed for keyword-only parameter '{okw.arg}'",
                )
        param_slot_map[okw.arg] = okw.arg

    for nkw in new_fn.args.kwonlyargs:
        if nkw.arg in old_kw_defs:
            continue
        if new_kw_defs[nkw.arg] is None:
            return False, {}, f"added required keyword-only parameter '{nkw.arg}'"
        if old_fn.args.kwarg is not None:
            return (
                False,
                {},
                f"added keyword-only parameter '{nkw.arg}' steals key from **kwargs",
            )
        if nkw.arg in old_all_params:
            return (
                False,
                {},
                f"added keyword-only parameter '{nkw.arg}' collides with existing parameter",
            )

    # (g) Map preserved *vararg and **kwarg names
    if old_fn.args.vararg is not None and new_fn.args.vararg is not None:
        param_slot_map[old_fn.args.vararg.arg] = new_fn.args.vararg.arg
    if old_fn.args.kwarg is not None and new_fn.args.kwarg is not None:
        param_slot_map[old_fn.args.kwarg.arg] = new_fn.args.kwarg.arg

    return True, param_slot_map, ""


def _is_provably_pure_value_expr(
    expr: ast.AST,
    allowed_params: set[str] | frozenset[str],
    shadowed_names: set[str] | frozenset[str],
) -> bool:
    """Return True iff expr depends only on allowed_params and unshadowed _PURE_VALUE_BUILTINS."""
    forbidden_expr = (
        ast.Await,
        ast.Yield,
        ast.YieldFrom,
        ast.NamedExpr,
        ast.IfExp,
        ast.Lambda,
        ast.Attribute,
    )
    allowed_free_builtins = _SAFE_PY_BUILTINS - set(shadowed_names)

    def _walk(node: ast.AST, comp_bound: frozenset[str]) -> bool:
        if isinstance(node, forbidden_expr):
            return False
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                return False
            fname = node.func.id
            if (
                fname not in _PURE_VALUE_BUILTINS
                or fname in allowed_params
                or fname in shadowed_names
                or fname in comp_bound
            ):
                return False
            for arg in node.args:
                if not _walk(arg, comp_bound):
                    return False
            for kw in node.keywords:
                if not _walk(kw.value, comp_bound):
                    return False
            return True
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                if node.id in comp_bound:
                    return True
                if node.id in allowed_params:
                    return True
                if node.id in allowed_free_builtins:
                    return True
                return False
            return True
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            cur_bound = set(comp_bound)
            for gen in node.generators:
                if getattr(gen, "is_async", 0):
                    return False
                if not _walk(gen.iter, frozenset(cur_bound)):
                    return False
                cur_bound.update(_target_root_names(gen.target))
                for cond in gen.ifs:
                    if not _walk(cond, frozenset(cur_bound)):
                        return False
            if isinstance(node, ast.DictComp):
                return _walk(node.key, frozenset(cur_bound)) and _walk(
                    node.value, frozenset(cur_bound)
                )
            return _walk(node.elt, frozenset(cur_bound))
        for child in ast.iter_child_nodes(node):
            if not _walk(child, comp_bound):
                return False
        return True

    return _walk(expr, frozenset())


def _expr_has_only_pure_calls(
    expr: ast.AST,
    shadowed_names: set[str] | frozenset[str],
    allowed_params: set[str] | frozenset[str] = frozenset(),
) -> bool:
    """Return True iff expr has no forbidden expr nodes and every ast.Call is an unshadowed _PURE_VALUE_BUILTINS."""
    forbidden_expr = (
        ast.Await,
        ast.Yield,
        ast.YieldFrom,
        ast.NamedExpr,
        ast.IfExp,
        ast.Lambda,
        ast.Attribute,
    )
    for sub in ast.walk(expr):
        if isinstance(sub, forbidden_expr):
            return False
        if isinstance(sub, ast.Call):
            if not isinstance(sub.func, ast.Name):
                return False
            fname = sub.func.id
            if (
                fname not in _PURE_VALUE_BUILTINS
                or fname in allowed_params
                or fname in shadowed_names
            ):
                return False
    return True


def _inline_local_bindings(
    expr: ast.expr,
    bindings: dict[str, ast.expr],
) -> ast.expr:
    """Return a deep copy of expr with free Load ast.Name nodes replaced via bindings."""
    cloned = copy.deepcopy(expr)
    if not bindings:
        return cloned

    def _xform(node: ast.AST, shadowed: frozenset[str]) -> ast.AST:
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load) and node.id not in shadowed and node.id in bindings:
                return copy.deepcopy(bindings[node.id])
            return node
        if isinstance(node, ast.Lambda):
            lbound = set(shadowed)
            for a in list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs):
                lbound.add(a.arg)
            if node.args.vararg:
                lbound.add(node.args.vararg.arg)
            if node.args.kwarg:
                lbound.add(node.args.kwarg.arg)
            node.args.defaults = [_xform(d, shadowed) for d in node.args.defaults]
            node.args.kw_defaults = [
                _xform(d, shadowed) if d is not None else None for d in node.args.kw_defaults
            ]
            node.body = _xform(node.body, frozenset(lbound))
            return node
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            cur_s = set(shadowed)
            for gen in node.generators:
                gen.iter = _xform(gen.iter, frozenset(cur_s))
                cur_s.update(_target_root_names(gen.target))
                gen.ifs = [_xform(cond, frozenset(cur_s)) for cond in gen.ifs]
            if isinstance(node, ast.DictComp):
                node.key = _xform(node.key, frozenset(cur_s))
                node.value = _xform(node.value, frozenset(cur_s))
            else:
                node.elt = _xform(node.elt, frozenset(cur_s))
            return node
        for field, val in ast.iter_fields(node):
            if isinstance(val, list):
                setattr(
                    node,
                    field,
                    [_xform(item, shadowed) if isinstance(item, ast.AST) else item for item in val],
                )
            elif isinstance(val, ast.AST):
                setattr(node, field, _xform(val, shadowed))
        return node

    return _xform(cloned, frozenset())


def _analyze_straight_line_fn_body(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    shadowed_module_names: set[str] | frozenset[str],
    *,
    allowed_impure_stmt_idx: int | None = None,
) -> tuple[set[str], set[str], dict[str, ast.expr]] | None:
    """Validate straight-line non-return statements in fn_node and collect pure single-assignment bindings.

    Returns `(allowed_params, eff_shadowed, pure_bindings)` or `None` if fn_node.body contains
    non-return side-effecting statements or impure calls.
    """
    if not fn_node.body or not isinstance(fn_node.body[-1], ast.Return):
        return None
    if any(isinstance(st, ast.Return) for st in fn_node.body[:-1]):
        return None

    all_params = _extract_fn_param_names(fn_node)
    allowed_params = _extract_fn_unmutated_params(fn_node)
    mutated_params = all_params - allowed_params
    local_bound = _collect_fn_bound_names(fn_node) - all_params
    eff_shadowed = set(shadowed_module_names) | local_bound | mutated_params

    write_counts: dict[str, int] = {}
    for st in fn_node.body:
        for sub in ast.walk(st):
            if isinstance(sub, ast.Assign):
                for t in sub.targets:
                    for nm in _target_root_names(t):
                        write_counts[nm] = write_counts.get(nm, 0) + 1
            elif isinstance(sub, ast.AnnAssign):
                if sub.value is not None or not isinstance(sub.target, ast.Name):
                    for nm in _target_root_names(sub.target):
                        write_counts[nm] = write_counts.get(nm, 0) + 1
            elif isinstance(sub, ast.AugAssign):
                for nm in _target_root_names(sub.target):
                    write_counts[nm] = write_counts.get(nm, 0) + 1
            elif isinstance(sub, ast.NamedExpr):
                for nm in _target_root_names(sub.target):
                    write_counts[nm] = write_counts.get(nm, 0) + 1
            elif (
                isinstance(sub, ast.Call)
                and isinstance(sub.func, ast.Attribute)
                and sub.func.attr in _MUTATING_METHODS
            ):
                for nm in _target_root_names(sub.func.value):
                    write_counts[nm] = write_counts.get(nm, 0) + 1

    pure_bindings: dict[str, ast.expr] = {}
    for idx, st in enumerate(fn_node.body[:-1]):
        if allowed_impure_stmt_idx is not None and idx == allowed_impure_stmt_idx:
            continue
        if isinstance(st, ast.Pass):
            continue
        if (
            idx == 0
            and isinstance(st, ast.Expr)
            and isinstance(st.value, ast.Constant)
            and isinstance(st.value.value, str)
        ):
            continue
        if (
            isinstance(st, ast.Assign)
            and len(st.targets) == 1
            and isinstance(st.targets[0], ast.Name)
        ):
            lhs = st.targets[0].id
            rhs = st.value
            if not _expr_has_only_pure_calls(rhs, eff_shadowed, allowed_params):
                return None
            if lhs not in all_params and write_counts.get(lhs, 0) == 1:
                resolved_rhs = _inline_local_bindings(rhs, pure_bindings)
                if _is_provably_pure_value_expr(resolved_rhs, allowed_params, eff_shadowed):
                    pure_bindings[lhs] = resolved_rhs
            continue
        if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
            lhs = st.target.id
            if st.value is not None:
                if not _expr_has_only_pure_calls(st.value, eff_shadowed, allowed_params):
                    return None
                if lhs not in all_params and write_counts.get(lhs, 0) == 1:
                    resolved_rhs = _inline_local_bindings(st.value, pure_bindings)
                    if _is_provably_pure_value_expr(resolved_rhs, allowed_params, eff_shadowed):
                        pure_bindings[lhs] = resolved_rhs
            continue
        return None

    return allowed_params, eff_shadowed, pure_bindings


def _resolve_and_verify_pure_fn_key_value(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef,
    key_name: str,
    shadowed_module_names: set[str] | frozenset[str],
) -> ast.expr | None:
    """Resolve and verify that fn_node unconditionally returns key_name with a provably pure value expr."""
    if not _is_in_provable_return_subset(fn_node):
        return None
    if _fn_references_dynamic_builtins(fn_node):
        return None
    returns = _collect_direct_returns(fn_node)
    if len(returns) != 1:
        return None
    b_chain, ret_st = returns[0]
    if not fn_node.body or ret_st is not fn_node.body[-1] or ret_st.value is None:
        return None

    body_info = _analyze_straight_line_fn_body(fn_node, shadowed_module_names)
    if body_info is None:
        return None
    allowed_params, eff_shadowed, pure_bindings = body_info

    res_dict = _resolve_straight_line_var(ret_st.value, b_chain, fn_node)
    if not isinstance(res_dict, ast.Dict):
        return None
    val_ast = _extract_unique_dict_key_value(res_dict, key_name)
    if val_ast is None:
        return None
    inlined_val = _inline_local_bindings(val_ast, pure_bindings)
    if not _is_provably_pure_value_expr(inlined_val, allowed_params, eff_shadowed):
        return None
    return inlined_val


def _find_caller_return_helper_stmt_idx(
    caller_new_fn: ast.FunctionDef | ast.AsyncFunctionDef,
    ret_st: ast.Return,
) -> int | None:
    """If ret_st returns or unpacks a single-assigned local var, return its statement index."""
    target_var: str | None = None
    if isinstance(ret_st.value, ast.Name):
        target_var = ret_st.value.id
    elif isinstance(ret_st.value, ast.Dict):
        for k, v in zip(ret_st.value.keys, ret_st.value.values):
            if k is None and isinstance(v, ast.Name):
                target_var = v.id
    if target_var is None:
        return None
    hit_idx: int | None = None
    for idx, st in enumerate(caller_new_fn.body[:-1]):
        if (
            isinstance(st, ast.Assign)
            and len(st.targets) == 1
            and isinstance(st.targets[0], ast.Name)
            and st.targets[0].id == target_var
        ) or (
            isinstance(st, ast.AnnAssign)
            and isinstance(st.target, ast.Name)
            and st.target.id == target_var
            and st.value is not None
        ):
            if hit_idx is not None:
                return None
            hit_idx = idx
    return hit_idx


_NON_PY_CF_KWS = frozenset({"if", "else", "switch", "case", "while", "for"})


def _has_non_py_control_flow_change(hunk: dict[str, Any], *, is_c: bool) -> bool:
    """Return True iff removed_code or added_code in a non-Python hunk modifies control-flow syntax."""
    _ = is_c
    changed_lines = (hunk.get("removed_code") or []) + (hunk.get("added_code") or [])
    for line in changed_lines:
        toks = _tokenize_code_line(line, is_c=True)
        if toks is None:
            if re.search(r"\b(?:if|else|switch|case|while|for)\b|\?", line):
                return True
            continue
        for tk, tv in toks:
            if (tk == "KW" and tv in _NON_PY_CF_KWS) or (tk == "OP" and tv == "?"):
                return True
    return False


_C_JSON_EMIT_FUNCS = frozenset({
    "printf", "fprintf", "sprintf", "snprintf", "asprintf", "dprintf", "vprintf", "vsnprintf",
})


def _c_json_key_semantically_changed(
    hunk: dict[str, Any],
    file_path: str,
    old_c: dict[str, Any],
    new_c: dict[str, Any],
    key_name: str,
    *,
    is_local_rename: bool,
    mutated_vars: set[str],
) -> tuple[bool, str]:
    """Conservatively check whether a C escaped-JSON key may have changed value/callee/macro semantics."""
    old_c_funcs = old_c.get("c_funcs") or {}
    new_c_funcs = new_c.get("c_funcs") or {}
    if set(old_c_funcs.keys()) != set(new_c_funcs.keys()):
        return (
            True,
            f"key '{key_name}' is in C hunk with modified function signature/parameter bindings",
        )
    for cf_name, old_f in old_c_funcs.items():
        new_f = new_c_funcs.get(cf_name)
        if new_f is None:
            return (
                True,
                f"key '{key_name}' is in C hunk with modified function signature/parameter bindings",
            )
        old_cf_params = old_f.get("params") or []
        new_cf_params = new_f.get("params") or []
        if (
            old_f.get("ret") != new_f.get("ret")
            or len(old_cf_params) != len(new_cf_params)
            or [t for t, _ in old_cf_params] != [t for t, _ in new_cf_params]
            or old_cf_params != new_cf_params
        ):
            return (
                True,
                f"key '{key_name}' is in C hunk with modified function signature/parameter bindings",
            )
    if is_local_rename:
        return False, ""
    if _has_non_py_control_flow_change(hunk, is_c=True):
        return True, f"key '{key_name}' is in C hunk with modified control-flow/branch logic"
    for bucket, val_key in (("c_macros", "body"), ("c_enums", "val")):
        for cname, oitem in old_c[bucket].items():
            nitem = new_c[bucket].get(cname)
            if nitem is None or nitem[val_key] != oitem[val_key]:
                return True, f"key '{key_name}' is in C hunk with modified macro/enum '{cname}'"
    if mutated_vars:
        return True, f"key '{key_name}' is in C hunk with modified variable(s) {sorted(mutated_vars)}"
    changed_lines = (hunk.get("removed_code") or []) + (hunk.get("added_code") or [])
    for ln in changed_lines:
        if re.search(r"\breturn\b", ln) and not _ESCAPED_JSON_KEY_RE.search(ln):
            return True, f"key '{key_name}' is in C hunk with modified function return logic"

    key_pat = re.compile(r'\\"' + re.escape(key_name) + r'\\"\s*:')
    old_stmts = [
        re.sub(r"\s+", " ", st.strip())
        for st, _t, _ind in _build_logical_statements_with_indent(
            hunk.get("old_side_code") or [], file_path
        )
        if key_pat.search(st)
    ]
    new_stmts = [
        re.sub(r"\s+", " ", st.strip())
        for st, _t, _ind in _build_logical_statements_with_indent(
            hunk.get("new_side_code") or [], file_path
        )
        if key_pat.search(st)
    ]
    if old_stmts != new_stmts:
        return True, f"key '{key_name}' C output statement changed"

    for st in new_stmts:
        toks = _tokenize_code_line(st, is_c=True)
        if toks is None:
            return True, f"key '{key_name}' C output statement could not be tokenized"
        start_idx = 0
        if (
            len(toks) >= 2
            and toks[0][0] == "IDENT"
            and toks[0][1] in _C_JSON_EMIT_FUNCS
            and toks[1] == ("OP", "(")
        ):
            start_idx = 2
        for idx in range(start_idx, len(toks)):
            tk, tv = toks[idx]
            nxt = toks[idx + 1] if idx + 1 < len(toks) else None
            if tk == "IDENT" and nxt == ("OP", "("):
                return True, f"key '{key_name}' C output invokes helper function '{tv}'"
            if tk == "IDENT" and re.fullmatch(r"[A-Z][A-Z0-9_]{1,}", tv):
                return True, f"key '{key_name}' C output references macro/constant '{tv}'"
    return False, ""


def _hunk_has_opaque_body_or_const_edit(
    hunk: dict[str, Any],
    file_path: str,
    old_c: dict[str, Any],
    new_c: dict[str, Any],
    *,
    is_local_rename: bool,
    mutated_vars: set[str],
    h_breaking: list[dict[str, Any]],
    h_preserved: list[dict[str, Any]],
    h_additive: list[dict[str, Any]],
    h_value_changed: list[dict[str, Any]],
    h_ambiguous: list[dict[str, Any]],
    file_py_shadowed_mod: set[str] | frozenset[str],
) -> tuple[bool, bool]:
    """Return (has_opaque_body_edit, has_const_modification) for a hunk."""
    has_const_mod = False
    for bucket, val_key in (("py_consts", "val"), ("c_macros", "body"), ("c_enums", "val")):
        for cname, oitem in old_c[bucket].items():
            nitem = new_c[bucket].get(cname)
            if nitem is None or nitem[val_key] != oitem[val_key]:
                has_const_mod = True
                break
        if has_const_mod:
            break

    if h_value_changed or h_ambiguous:
        return True, has_const_mod
    if is_local_rename:
        return False, has_const_mod

    removed_code = hunk.get("removed_code") or []
    added_code = hunk.get("added_code") or []
    is_additive_imports_only = bool(
        not removed_code
        and added_code
        and all(_ADDITIVE_IMPORT_RE.match(line) for line in added_code)
    )
    if is_additive_imports_only:
        return False, has_const_mod

    ext = _file_ext(file_path)
    if ext in {".py", ".pyi"}:
        h_hdr_ctx = hunk.get("header_context") or ""
        h_hdr_ind = hunk.get("header_context_indent")
        old_funcs = _parse_py_side_functions(
            hunk.get("old_side_code") or [], h_hdr_ctx, h_hdr_ind
        )
        new_funcs = _parse_py_side_functions(
            hunk.get("new_side_code") or [], h_hdr_ctx, h_hdr_ind
        )
        preserved_syms = {p["symbol"] for p in h_preserved}

        # 1. Check any function present on both sides for body or async convention changes
        for fn_name in sorted(set(old_funcs) & set(new_funcs)):
            o_list = old_funcs[fn_name]
            n_list = new_funcs[fn_name]
            if len(o_list) != 1 or len(n_list) != 1:
                return True, has_const_mod
            o_info, n_info = o_list[0], n_list[0]
            o_fn, n_fn = o_info["node"], n_info["node"]
            if isinstance(o_fn, ast.AsyncFunctionDef) != isinstance(n_fn, ast.AsyncFunctionDef):
                return True, has_const_mod
            if o_info.get("sig_unprovable") or n_info.get("sig_unprovable"):
                return True, has_const_mod
            bind_ok, slot_map_op, _bind_reason = _verify_fn_param_binding_compatibility(
                o_fn, n_fn, file_py_shadowed_mod
            )
            if not bind_ok:
                return True, has_const_mod
            old_body_dump = [ast.dump(s, include_attributes=False) for s in o_fn.body]
            new_body_dump = [ast.dump(s, include_attributes=False) for s in n_fn.body]
            if old_body_dump == new_body_dump:
                continue

            # Body changed: allow ONLY if it is exclusively a pure return-dict key add/remove
            # or a proven helper delegation preserving all old dict keys.
            if (
                o_info["sig_unprovable"]
                or n_info["sig_unprovable"]
                or not _is_in_provable_return_subset(o_fn)
                or _fn_references_dynamic_builtins(o_fn)
                or _fn_references_dynamic_builtins(n_fn)
            ):
                return True, has_const_mod

            o_rets = _collect_direct_returns(o_fn)
            if len(o_rets) != 1 or not o_fn.body or o_rets[0][1] is not o_fn.body[-1] or o_rets[0][1].value is None:
                return True, has_const_mod
            o_res = _resolve_straight_line_var(o_rets[0][1].value, o_rets[0][0], o_fn)
            if not isinstance(o_res, ast.Dict):
                return True, has_const_mod
            if any(k is None or not (isinstance(k, ast.Constant) and type(k.value) is str) for k in o_res.keys):
                return True, has_const_mod
            old_keys = [k.value for k in o_res.keys if isinstance(k, ast.Constant) and type(k.value) is str]

            if _is_in_provable_return_subset(n_fn):
                n_rets = _collect_direct_returns(n_fn)
                n_res = (
                    _resolve_straight_line_var(n_rets[0][1].value, n_rets[0][0], n_fn)
                    if (
                        len(n_rets) == 1
                        and n_fn.body
                        and n_rets[0][1] is n_fn.body[-1]
                        and n_rets[0][1].value is not None
                    )
                    else None
                )
                if isinstance(n_res, ast.Dict) and not any(
                    k is None or not (isinstance(k, ast.Constant) and type(k.value) is str)
                    for k in n_res.keys
                ):
                    new_keys = [k.value for k in n_res.keys if isinstance(k, ast.Constant) and type(k.value) is str]
                    old_prefix = [ast.dump(s, include_attributes=False) for s in o_fn.body[:-1]]
                    new_prefix = [ast.dump(s, include_attributes=False) for s in n_fn.body[:-1]]
                    if old_prefix != new_prefix:
                        return True, has_const_mod
                    shared_keys = set(old_keys) & set(new_keys)
                    all_shared_pure_eq = True
                    for sk in shared_keys:
                        ov = _resolve_and_verify_pure_fn_key_value(o_fn, sk, file_py_shadowed_mod)
                        nv = _resolve_and_verify_pure_fn_key_value(n_fn, sk, file_py_shadowed_mod)
                        if ov is None or nv is None:
                            all_shared_pure_eq = False
                            break
                        ov_cmp = _rename_ast_names(ov, slot_map_op)
                        if _value_ast_canon(ov_cmp) != _value_ast_canon(nv):
                            all_shared_pure_eq = False
                            break
                    if all_shared_pure_eq and (shared_keys or set(old_keys) != set(new_keys)):
                        continue

            # Check if proven helper delegation preserved every old dict key
            if (
                old_keys
                and all(k in preserved_syms for k in old_keys)
                and _is_in_provable_return_subset(
                    n_fn, allow_top_level_return_await=isinstance(n_fn, ast.AsyncFunctionDef)
                )
            ):
                continue

            return True, has_const_mod

        # 1b. Truncated-body Python functions present on both sides in contract extraction
        #     (`-U3` / `-U0` hunks where `_parse_py_side_functions` hit SyntaxError):
        #     verify header stub parameter bindings, decorators, and identical truncated body tail.
        verified_stub_lines: set[str] = set()
        shared_truncated_fns = (
            (set(old_c.get("py_funcs") or {}) & set(new_c.get("py_funcs") or {}))
            - (set(old_funcs) & set(new_funcs))
        )
        for fn_name in sorted(shared_truncated_fns):
            o_stub_info, o_tail, o_bad = _extract_py_stub_fn_from_side(
                hunk.get("old_side_code") or [], fn_name
            )
            n_stub_info, n_tail, n_bad = _extract_py_stub_fn_from_side(
                hunk.get("new_side_code") or [], fn_name
            )
            if o_bad or n_bad or o_stub_info is None or n_stub_info is None:
                return True, has_const_mod
            o_stub, n_stub = o_stub_info["node"], n_stub_info["node"]
            if isinstance(o_stub, ast.AsyncFunctionDef) != isinstance(n_stub, ast.AsyncFunctionDef):
                return True, has_const_mod
            bind_ok_st, slot_map_st, _bind_r_st = _verify_fn_param_binding_compatibility(
                o_stub, n_stub, file_py_shadowed_mod
            )
            if not bind_ok_st:
                return True, has_const_mod
            if any(k != v for k, v in slot_map_st.items()):
                return True, has_const_mod
            if (
                o_stub_info["class_decorated"]
                or n_stub_info["class_decorated"]
                or _has_non_transparent_decorator(o_stub)
                or _has_non_transparent_decorator(n_stub)
                or _decorator_signature(o_stub) != _decorator_signature(n_stub)
            ):
                return True, has_const_mod
            if o_tail != n_tail:
                return True, has_const_mod
            verified_stub_lines.update(o_stub_info["header_lines_exact"])
            verified_stub_lines.update(n_stub_info["header_lines_exact"])

        # 2. Check col-0 non-import/non-def/non-class/non-__all__ modified lines
        for line in removed_code + added_code:
            exp = line.expandtabs(4)
            ind = len(exp) - len(exp.lstrip(" "))
            if ind == 0:
                stripped = exp.strip()
                if (
                    not stripped
                    or _ADDITIVE_IMPORT_RE.match(stripped)
                    or _PY_ALL_RE.match(stripped)
                    or _PY_DEF_RE.match(stripped)
                    or re.match(r"^class\s+[A-Za-z_][A-Za-z0-9_]*\b", stripped)
                    or stripped in ("@staticmethod", "@classmethod")
                    or exp in verified_stub_lines
                ):
                    continue
                return True, has_const_mod

        # 3. Check changed indented lines not covered by any parsed function
        if not old_funcs and not new_funcs:
            if any(
                (
                    ln.expandtabs(4)
                    and (len(ln.expandtabs(4)) - len(ln.expandtabs(4).lstrip(" "))) > 0
                    and ln.expandtabs(4) not in verified_stub_lines
                )
                for ln in removed_code + added_code
            ):
                return True, has_const_mod
        else:
            # Check leading changed indented lines before any col-0 def/class
            for side_key, chg_kind in (("old_side_code", "-"), ("new_side_code", "+")):
                for kind, _ln, code in hunk.get(side_key) or []:
                    if not code.strip():
                        continue
                    exp = code.expandtabs(4)
                    ind = len(exp) - len(exp.lstrip(" "))
                    if ind == 0:
                        break
                    if kind == chg_kind and not h_hdr_ctx:
                        return True, has_const_mod

        return False, has_const_mod

    # Non-Python (C / C++ / JS / etc.)
    is_c = ext in _C_SOURCE_EXTS
    if _has_non_py_control_flow_change(hunk, is_c=is_c):
        return True, has_const_mod
    if removed_code and mutated_vars:
        return True, has_const_mod
    if not (h_breaking or h_preserved or h_additive):
        return True, has_const_mod
    if is_c:
        for line in removed_code + added_code:
            if re.search(r"\breturn\b", line) and not _ESCAPED_JSON_KEY_RE.search(line):
                return True, has_const_mod
    return False, has_const_mod


def _substitute_helper_val_expr(
    helper_val_ast: ast.expr,
    bound_args: dict[str, tuple[ast.expr, bool]],
    pure_aliases: dict[str, str],
    helper_local_writes: set[str],
    caller_bound_names: set[str],
    cross_file: bool,
    *,
    helper_shadowed_names: set[str] | frozenset[str] = frozenset(),
) -> ast.expr | None:
    """Substitute helper params (and pure local aliases) with caller args, rejecting unsafe free vars."""
    _ = (caller_bound_names, cross_file)
    if any(isinstance(sub, ast.NamedExpr) for sub in ast.walk(helper_val_ast)):
        return None
    cloned = copy.deepcopy(helper_val_ast)
    failed = False
    eff_helper_shadowed = set(helper_local_writes) | set(helper_shadowed_names)

    def _is_safe_non_param(name: str) -> bool:
        if name in eff_helper_shadowed:
            return False
        return name in _SAFE_PY_BUILTINS

    def _xform(node: ast.AST, shadowed: frozenset[str]) -> ast.AST:
        nonlocal failed
        if failed:
            return node
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load) and node.id not in shadowed:
                target = pure_aliases.get(node.id, node.id)
                if target in bound_args:
                    arg_expr, from_default = bound_args[target]
                    if from_default:
                        if not _is_provably_pure_value_expr(
                            arg_expr, frozenset(), eff_helper_shadowed
                        ):
                            failed = True
                            return node
                        for fnm in _expr_free_names(arg_expr):
                            if not _is_safe_non_param(fnm):
                                failed = True
                                return node
                    return copy.deepcopy(arg_expr)
                if not _is_safe_non_param(node.id):
                    failed = True
                    return node
            return node
        if isinstance(node, ast.Lambda):
            lbound = set(shadowed)
            for a in list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs):
                lbound.add(a.arg)
            if node.args.vararg:
                lbound.add(node.args.vararg.arg)
            if node.args.kwarg:
                lbound.add(node.args.kwarg.arg)
            node.args.defaults = [_xform(d, shadowed) for d in node.args.defaults]
            node.args.kw_defaults = [
                _xform(d, shadowed) if d is not None else None for d in node.args.kw_defaults
            ]
            node.body = _xform(node.body, frozenset(lbound))
            return node
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            cur_s = set(shadowed)
            for gen in node.generators:
                gen.iter = _xform(gen.iter, frozenset(cur_s))
                cur_s.update(_target_root_names(gen.target))
                gen.ifs = [_xform(cond, frozenset(cur_s)) for cond in gen.ifs]
            if isinstance(node, ast.DictComp):
                node.key = _xform(node.key, frozenset(cur_s))
                node.value = _xform(node.value, frozenset(cur_s))
            else:
                node.elt = _xform(node.elt, frozenset(cur_s))
            return node
        for field, val in ast.iter_fields(node):
            if isinstance(val, list):
                setattr(
                    node,
                    field,
                    [_xform(item, shadowed) if isinstance(item, ast.AST) else item for item in val],
                )
            elif isinstance(val, ast.AST):
                setattr(node, field, _xform(val, shadowed))
        return node

    out = _xform(cloned, frozenset())
    if failed:
        return None
    return out


def _is_same_hunk_cross_function_key_migration(
    hunk: dict[str, Any],
    sym: str,
) -> bool:
    """Return True iff `sym` disappeared from a function in `hunk` and moved to another function in `hunk`."""
    header_ctx = hunk.get("header_context") or ""
    header_indent = hunk.get("header_context_indent")
    old_funcs = _parse_py_side_functions(hunk.get("old_side_code") or [], header_ctx, header_indent)
    new_funcs = _parse_py_side_functions(hunk.get("new_side_code") or [], header_ctx, header_indent)
    lost_fns: set[str] = set()
    for fname, fn_list in old_funcs.items():
        if any(_fn_direct_has_dict_key(fi["node"], sym) for fi in fn_list):
            new_list = new_funcs.get(fname) or []
            if not any(_fn_direct_has_dict_key(fi["node"], sym) for fi in new_list):
                lost_fns.add(fname)
    if not lost_fns:
        return False
    for fname, fn_list in new_funcs.items():
        if fname in lost_fns:
            if any(_fn_nested_defs_have_key_candidate(fi["node"], sym) for fi in fn_list):
                return True
            continue
        if any(_ast_has_key_candidate(fi["node"], sym) for fi in fn_list):
            return True
    return False


def _prove_python_helper_return_contract_preserved(
    caller_hunk: dict[str, Any],
    all_hunks: list[dict[str, Any]],
    sym: str,
    rename_map: dict[str, str],
    mutated_vars: set[str],
    tainted_vars: set[str],
    *,
    import_aliases: dict[str, set[str]] | None = None,
    detail_out: dict[str, Any] | None = None,
) -> str:
    """Prove end-to-end helper return-value propagation, field ownership, and value-semantics equivalence.

    Enforces an explicit conservative provable Python subset; anything outside it degrades to `"ambiguous"`.

    Returns:
        - "preserved": all proof parts succeeded within the provable subset
        - "not_migrated": sym does not appear in any other hunk/function's new_side_code
        - "ambiguous": candidate migration detected, but proof could not be completed soundly
    """
    _ = import_aliases  # Module import resolution uses full AST module bindings below.

    def _set_detail(**kwargs: Any) -> None:
        if detail_out is not None:
            detail_out.update(kwargs)

    # Normalize all_hunks (accepts raw hunk dicts or patch_hunk_pool records)
    entries: list[tuple[str, dict[str, Any]]] = []
    caller_file = ""
    caller_in_entries = False
    for item in all_hunks or []:
        if isinstance(item, dict) and isinstance(item.get("hunk"), dict):
            fpath = str(item.get("file") or "")
            h = item["hunk"]
        elif isinstance(item, dict):
            fpath = ""
            h = item
        else:
            continue
        if id(h) == id(caller_hunk):
            caller_in_entries = True
            caller_file = fpath
        entries.append((fpath, h))
    if not caller_in_entries:
        entries.insert(0, (caller_file, caller_hunk))

    header_ctx = caller_hunk.get("header_context") or ""
    header_indent = caller_hunk.get("header_context_indent")
    old_funcs = _parse_py_side_functions(caller_hunk.get("old_side_code") or [], header_ctx, header_indent)
    new_funcs = _parse_py_side_functions(caller_hunk.get("new_side_code") or [], header_ctx, header_indent)

    # Identify candidate caller function(s) that owned `sym` in old_side and lost it in new_side
    caller_candidates: list[str] = []
    for fname, fn_list in old_funcs.items():
        if any(_fn_direct_has_dict_key(fi["node"], sym) for fi in fn_list):
            new_list = new_funcs.get(fname) or []
            if not any(_fn_direct_has_dict_key(fi["node"], sym) for fi in new_list):
                caller_candidates.append(fname)

    # Step 1: Detect Candidate Cross-Hunk (or Cross-Function) Migration
    cand_file: str | None = None
    cand_hunk: dict[str, Any] | None = None
    for fpath, h in entries:
        if id(h) == id(caller_hunk):
            continue
        if _side_has_py_key_candidate(h.get("new_side_code") or [], sym):
            cand_file = fpath
            cand_hunk = h
            break

    if cand_hunk is None:
        # Check another function (or nested def) defined inside caller_hunk's new_side
        exclude_set = set(caller_candidates)
        for fname, fn_list in new_funcs.items():
            if fname in exclude_set:
                if any(_fn_nested_defs_have_key_candidate(fi["node"], sym) for fi in fn_list):
                    cand_file = caller_file
                    cand_hunk = caller_hunk
                    break
                continue
            if any(_ast_has_key_candidate(fi["node"], sym) for fi in fn_list):
                cand_file = caller_file
                cand_hunk = caller_hunk
                break

    if cand_hunk is None:
        return "not_migrated"

    _set_detail(candidate_file=cand_file, candidate_hunk=cand_hunk)

    # Part 1: Caller Original Return Dict Extraction (old_side of caller_hunk)
    if len(caller_candidates) != 1:
        _set_detail(reason="ambiguous or unknown enclosing caller function")
        return "ambiguous"
    caller_fn_name = caller_candidates[0]
    old_fn_list = old_funcs.get(caller_fn_name) or []
    new_fn_list = new_funcs.get(caller_fn_name) or []
    if len(old_fn_list) != 1 or len(new_fn_list) != 1:
        _set_detail(reason=f"ambiguous definition of caller function '{caller_fn_name}'")
        return "ambiguous"

    caller_old_info = old_fn_list[0]
    caller_new_info = new_fn_list[0]
    caller_old_fn = caller_old_info["node"]
    caller_new_fn = caller_new_info["node"]
    caller_is_partial = bool(caller_old_info["from_header"] or caller_new_info["from_header"])

    if isinstance(caller_old_fn, ast.AsyncFunctionDef) != isinstance(caller_new_fn, ast.AsyncFunctionDef):
        _set_detail(reason=f"caller '{caller_fn_name}' changed sync/async calling convention")
        return "ambiguous"
    caller_is_async = isinstance(caller_new_fn, ast.AsyncFunctionDef)

    if caller_old_info["sig_unprovable"] or caller_new_info["sig_unprovable"]:
        _set_detail(reason=f"caller '{caller_fn_name}' has truncated or unprovable header signature")
        return "ambiguous"
    if caller_old_info["class_decorated"] or caller_new_info["class_decorated"]:
        _set_detail(reason=f"caller '{caller_fn_name}' enclosing class has decorator or metaclass")
        return "ambiguous"
    if (
        _has_non_transparent_decorator(caller_old_fn)
        or _has_non_transparent_decorator(caller_new_fn)
        or _decorator_signature(caller_old_fn) != _decorator_signature(caller_new_fn)
    ):
        _set_detail(reason=f"caller '{caller_fn_name}' has non-transparent or modified decorator")
        return "ambiguous"

    if not _is_in_provable_return_subset(caller_old_fn):
        _set_detail(reason=f"old caller '{caller_fn_name}' uses construct outside provable return subset")
        return "ambiguous"
    if not _is_in_provable_return_subset(
        caller_new_fn, allow_top_level_return_await=caller_is_async
    ):
        _set_detail(reason=f"caller '{caller_fn_name}' uses construct outside provable return subset")
        return "ambiguous"
    if _fn_references_dynamic_builtins(caller_old_fn) or _fn_references_dynamic_builtins(caller_new_fn):
        _set_detail(reason=f"caller '{caller_fn_name}' references dynamic reflection/mutation builtins")
        return "ambiguous"

    file_hunks_map: dict[str, list[dict[str, Any]]] = {}
    for fp, h in entries:
        file_hunks_map.setdefault(fp, []).append(h)

    file_bindings: dict[str, dict[str, Any]] = {
        fp: _analyze_py_file_module_bindings(hlist, side_key="new_side_code")
        for fp, hlist in file_hunks_map.items()
    }
    file_old_bindings: dict[str, dict[str, Any]] = {
        fp: _analyze_py_file_module_bindings(hlist, side_key="old_side_code")
        for fp, hlist in file_hunks_map.items()
    }
    caller_bindings = file_bindings.get(caller_file) or _empty_module_bindings()
    caller_old_bindings = file_old_bindings.get(caller_file) or _empty_module_bindings()
    if caller_bindings["has_star_import"]:
        _set_detail(reason=f"caller file '{caller_file}' uses wildcard import")
        return "ambiguous"
    if caller_bindings["has_unparseable_import"]:
        _set_detail(reason=f"caller file '{caller_file}' has unparseable/truncated import")
        return "ambiguous"
    if caller_bindings["has_dynamic_reflection"]:
        _set_detail(reason=f"caller file '{caller_file}' uses module-level dynamic reflection/mutation")
        return "ambiguous"

    caller_shadowed_mod = (
        _collect_module_shadowed_names(caller_bindings)
        | _collect_module_shadowed_names(caller_old_bindings)
    )

    caller_sig_ok, caller_param_slot_map, caller_sig_reason = (
        _verify_fn_param_binding_compatibility(
            caller_old_fn, caller_new_fn, caller_shadowed_mod
        )
    )
    if not caller_sig_ok:
        _set_detail(reason=f"caller '{caller_fn_name}': {caller_sig_reason}")
        return "ambiguous"

    old_val_ast = _resolve_and_verify_pure_fn_key_value(
        caller_old_fn, sym, caller_shadowed_mod
    )
    if old_val_ast is None:
        _set_detail(reason=f"old '{caller_fn_name}' key '{sym}' is not a provably pure return value")
        return "ambiguous"

    # Part 2: Caller New Return-Value Propagation & Strict Module Binding Analysis
    new_returns = _collect_direct_returns(caller_new_fn)
    if (
        len(new_returns) != 1
        or not caller_new_fn.body
        or new_returns[0][1] is not caller_new_fn.body[-1]
        or new_returns[0][1].value is None
        or not _stmts_always_return(caller_new_fn.body)
    ):
        _set_detail(reason=f"caller '{caller_fn_name}' does not unconditionally return helper result")
        return "ambiguous"

    allowed_impure_stmt_idx = _find_caller_return_helper_stmt_idx(
        caller_new_fn, new_returns[0][1]
    )
    caller_new_body_info = _analyze_straight_line_fn_body(
        caller_new_fn,
        caller_shadowed_mod,
        allowed_impure_stmt_idx=allowed_impure_stmt_idx,
    )
    if caller_new_body_info is None:
        _set_detail(
            reason=f"caller '{caller_fn_name}' contains non-pure or side-effecting statements before return"
        )
        return "ambiguous"
    caller_new_allowed_params, caller_new_eff_shadowed, caller_new_pure_bindings = caller_new_body_info

    caller_from_imports = caller_bindings["from_imports"]
    caller_mod_imports = caller_bindings["mod_imports"]
    caller_dotted_mod_imports = caller_bindings["dotted_mod_imports"]
    caller_mod_writes = caller_bindings["module_value_writes"]
    caller_mod_def_counts = caller_bindings["module_def_counts"]
    caller_cond_defs = caller_bindings["conditional_module_defs"]

    # Reject if caller function (or its enclosing class) is rebound, conditionally defined, or redefined
    caller_scope_check = caller_new_info["scope"]
    if caller_scope_check == "module":
        expected_caller_defs = 0 if caller_new_info["from_header"] else 1
        if (
            caller_fn_name in caller_mod_writes
            or caller_fn_name in caller_cond_defs
            or caller_fn_name in caller_from_imports
            or caller_fn_name in caller_mod_imports
            or caller_mod_def_counts.get(caller_fn_name, 0) != expected_caller_defs
        ):
            _set_detail(reason=f"caller '{caller_fn_name}' is rebound or ambiguously defined in caller file")
            return "ambiguous"
    elif caller_scope_check.startswith("class:"):
        caller_cls = caller_scope_check[len("class:") :]
        if (
            caller_cls in caller_bindings["decorated_classes"]
            or caller_cls in caller_mod_writes
            or caller_cls in caller_cond_defs
            or caller_cls in caller_from_imports
            or caller_cls in caller_mod_imports
            or caller_mod_def_counts.get(caller_cls, 0) != 1
            or caller_fn_name in caller_bindings["class_body_writes"].get(caller_cls, set())
            or caller_bindings["class_method_counts"].get(caller_cls, {}).get(caller_fn_name, 0) != 1
        ):
            _set_detail(reason=f"caller method '{caller_cls}.{caller_fn_name}' is rebound or ambiguously defined")
            return "ambiguous"

    valid_mod_aliases = (
        set(caller_mod_imports.keys())
        | set(caller_dotted_mod_imports.keys())
        | set(caller_from_imports.keys())
    )

    caller_propagated_calls: list[tuple[str, ast.Call, str | None, bool]] = []
    for block_chain, ret_node in new_returns:
        if ret_node.value is None:
            _set_detail(reason=f"bare return in new '{caller_fn_name}'")
            return "ambiguous"
        res_ret_node = _resolve_straight_line_var(ret_node.value, block_chain, caller_new_fn)
        if isinstance(res_ret_node, ast.Dict):
            for dk, dv in zip(res_ret_node.keys, res_ret_node.values):
                if dk is not None and not _expr_has_only_pure_calls(
                    dv, caller_new_eff_shadowed, caller_new_allowed_params
                ):
                    _set_detail(
                        reason=f"caller '{caller_fn_name}' dict unpack return contains impure sibling expression"
                    )
                    return "ambiguous"
        call_info = _extract_helper_call_from_return(
            ret_node.value, block_chain, caller_new_fn, sym, valid_mod_aliases
        )
        if call_info is None:
            _set_detail(
                reason=f"caller '{caller_fn_name}' does not propagate helper return value for '{sym}'"
            )
            return "ambiguous"
        caller_propagated_calls.append(call_info)

    # Part 3: Helper Return Ownership & Argument-to-Parameter Value-Semantics Equivalence
    explicit_helpers: dict[str, list[tuple[str, dict[str, Any], dict[str, Any]]]] = {}
    for fpath, h in entries:
        h_funcs = _parse_py_side_functions(
            h.get("new_side_code") or [],
            h.get("header_context") or "",
            h.get("header_context_indent"),
        )
        for fn_name, fn_items in h_funcs.items():
            for fn_info in fn_items:
                if fn_info["from_header"] or fn_info["sig_unprovable"]:
                    continue
                if (
                    id(h) == id(caller_hunk)
                    and fn_name == caller_fn_name
                    and fn_info["scope"] == caller_new_info["scope"]
                ):
                    continue
                explicit_helpers.setdefault(fn_name, []).append((fpath, h, fn_info))

    caller_old_params = _extract_fn_param_names(caller_old_fn)
    safe_local_rename = {
        k: v for k, v in (rename_map or {}).items() if k not in caller_old_params
    }
    combined_rename = {**caller_param_slot_map, **safe_local_rename}
    old_renamed = _rename_ast_names(old_val_ast, combined_rename)
    if not _is_provably_pure_value_expr(
        old_renamed, caller_new_allowed_params, caller_new_eff_shadowed
    ):
        _set_detail(
            reason=f"old '{caller_fn_name}' value expression for '{sym}' is not provably pure under caller params"
        )
        return "ambiguous"
    old_renamed_dump = _value_ast_canon(old_renamed)
    caller_new_bound_names = _collect_fn_bound_names(caller_new_fn)
    caller_bound_names = _collect_fn_bound_names(caller_old_fn) | caller_new_bound_names
    caller_scope = caller_new_info["scope"]
    unmapped_mutated = set(mutated_vars or set()) - set((rename_map or {}).values())
    forbidden_taint = set(tainted_vars or set()) | unmapped_mutated

    resolved_helper_names: set[str] = set()
    matched_helper_file = ""
    matched_helper_hunk: dict[str, Any] | None = None

    def _helper_module_binding_clean(fpath: str, attr_name: str) -> bool:
        h_bind = file_bindings.get(fpath) or _empty_module_bindings()
        if (
            h_bind["has_star_import"]
            or h_bind["has_unparseable_import"]
            or h_bind["has_dynamic_reflection"]
        ):
            return False
        if h_bind["module_def_counts"].get(attr_name, 0) != 1:
            return False
        if attr_name in h_bind["module_value_writes"]:
            return False
        if attr_name in h_bind["conditional_module_defs"]:
            return False
        if attr_name in h_bind["from_imports"] or attr_name in h_bind["mod_imports"]:
            return False
        return True

    for callee_name, call_node, receiver_or_mod, is_awaited in caller_propagated_calls:
        # Strict local shadowing guard
        if receiver_or_mod is None and callee_name in caller_new_bound_names:
            _set_detail(reason=f"callee '{callee_name}' is locally shadowed in '{caller_fn_name}'")
            return "ambiguous"
        if receiver_or_mod not in (None, "self", "cls"):
            mod_root = receiver_or_mod.split(".", 1)[0]
            if mod_root in caller_new_bound_names:
                _set_detail(reason=f"module alias '{mod_root}' is locally shadowed in '{caller_fn_name}'")
                return "ambiguous"

        cand_defs: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

        if receiver_or_mod is None:
            # Bare call: caller must be module-scoped and callee must not be module-rebound/conditional
            if caller_scope != "module":
                _set_detail(reason=f"caller '{caller_fn_name}' is not module-scoped ({caller_scope})")
                return "ambiguous"
            if (
                callee_name in caller_mod_writes
                or callee_name in caller_cond_defs
                or callee_name in caller_mod_imports
            ):
                _set_detail(reason=f"callee '{callee_name}' is reassigned or conditionally defined in caller file")
                return "ambiguous"

            if callee_name in caller_from_imports:
                from_specs = caller_from_imports[callee_name]
                if len(from_specs) != 1 or caller_mod_def_counts.get(callee_name, 0) != 0:
                    _set_detail(reason=f"imported callee '{callee_name}' is ambiguously bound in caller file")
                    return "ambiguous"
                rel_level, mod_dotted, orig_attr = from_specs[0]
                for fpath, h, fn_info in explicit_helpers.get(orig_attr, ()):
                    if fpath == caller_file:
                        continue
                    if fn_info["scope"] != "module":
                        continue
                    if not _module_spec_matches_file(caller_file, rel_level, mod_dotted, fpath):
                        continue
                    if not _helper_module_binding_clean(fpath, orig_attr):
                        continue
                    cand_defs.append((fpath, h, fn_info))
            else:
                # No visible import: match ONLY same-file unique module-level def
                if caller_mod_def_counts.get(callee_name, 0) != 1:
                    _set_detail(reason=f"same-file helper '{callee_name}' is not uniquely defined at module scope")
                    return "ambiguous"
                for fpath, h, fn_info in explicit_helpers.get(callee_name, ()):
                    if fpath != caller_file:
                        continue
                    if fn_info["scope"] != "module":
                        continue
                    cand_defs.append((fpath, h, fn_info))

        elif receiver_or_mod in ("self", "cls"):
            # Method call: caller and helper must share exact visible top-level class:<ClassName> in caller_file
            if not caller_scope.startswith("class:"):
                _set_detail(reason=f"method call '{receiver_or_mod}.{callee_name}' outside visible top-level class")
                return "ambiguous"
            caller_pos_params = list(caller_new_fn.args.posonlyargs) + list(caller_new_fn.args.args)
            if not caller_pos_params or caller_pos_params[0].arg != receiver_or_mod:
                _set_detail(reason=f"receiver '{receiver_or_mod}' is not first positional param of '{caller_fn_name}'")
                return "ambiguous"
            if _name_written_in_fn_body(caller_new_fn, receiver_or_mod):
                _set_detail(reason=f"receiver '{receiver_or_mod}' is mutated or reassigned in '{caller_fn_name}'")
                return "ambiguous"
            class_name = caller_scope[len("class:") :]
            if (
                caller_mod_def_counts.get(class_name, 0) != 1
                or class_name in caller_bindings["decorated_classes"]
                or class_name in caller_cond_defs
                or class_name in caller_mod_writes
                or callee_name in caller_bindings["class_body_writes"].get(class_name, set())
                or caller_bindings["class_method_counts"].get(class_name, {}).get(callee_name, 0) != 1
            ):
                _set_detail(reason=f"class '{class_name}' or method '{callee_name}' is ambiguously defined")
                return "ambiguous"
            for fpath, h, fn_info in explicit_helpers.get(callee_name, ()):
                if fpath != caller_file:
                    continue
                if fn_info["scope"] != caller_scope or fn_info["class_decorated"]:
                    continue
                cand_defs.append((fpath, h, fn_info))

        else:
            # Module attribute call: mod_alias.fn(...)
            if caller_scope == "nested":
                _set_detail(reason=f"caller '{caller_fn_name}' is nested; module alias '{receiver_or_mod}' may be shadowed")
                return "ambiguous"
            mod_root = receiver_or_mod.split(".", 1)[0]
            if (
                mod_root in caller_mod_writes
                or mod_root in caller_cond_defs
                or caller_mod_def_counts.get(mod_root, 0) != 0
            ):
                _set_detail(reason=f"module alias '{mod_root}' is reassigned or redefined in caller file")
                return "ambiguous"

            resolved_mod_specs: list[tuple[int, str]] = []
            if "." in receiver_or_mod:
                if (
                    mod_root not in caller_from_imports
                    and caller_mod_imports.get(mod_root) == [mod_root]
                    and len(caller_dotted_mod_imports.get(receiver_or_mod, [])) == 1
                ):
                    resolved_mod_specs.append((0, caller_dotted_mod_imports[receiver_or_mod][0]))
            else:
                for full_mod in caller_mod_imports.get(receiver_or_mod, []):
                    resolved_mod_specs.append((0, full_mod))
                for rl, md, attr in caller_from_imports.get(receiver_or_mod, []):
                    combined_mod = f"{md}.{attr}" if md else attr
                    resolved_mod_specs.append((rl, combined_mod))

            if len(resolved_mod_specs) != 1:
                _set_detail(reason=f"module alias '{receiver_or_mod}' is not uniquely resolved in caller file")
                return "ambiguous"

            rel_level, target_mod_dotted = resolved_mod_specs[0]
            for fpath, h, fn_info in explicit_helpers.get(callee_name, ()):
                if fpath == caller_file:
                    continue
                if fn_info["scope"] != "module":
                    continue
                if not _module_spec_matches_file(caller_file, rel_level, target_mod_dotted, fpath):
                    continue
                if not _helper_module_binding_clean(fpath, callee_name):
                    continue
                cand_defs.append((fpath, h, fn_info))

        if len(cand_defs) != 1:
            _set_detail(reason=f"helper '{callee_name}' not uniquely resolved in provable scope")
            return "ambiguous"

        helper_file, helper_hunk, helper_info = cand_defs[0]
        helper_fn = helper_info["node"]

        if not _is_in_provable_return_subset(helper_fn):
            _set_detail(reason=f"helper '{helper_fn.name}' uses construct outside provable return subset")
            return "ambiguous"
        if _fn_references_dynamic_builtins(helper_fn):
            _set_detail(reason=f"helper '{helper_fn.name}' references dynamic reflection/mutation builtins")
            return "ambiguous"

        # Reject non-trivial decorators that could transform the returned dict
        is_staticmethod = False
        for dec in helper_fn.decorator_list:
            if isinstance(dec, ast.Name) and dec.id == "staticmethod":
                is_staticmethod = True
            elif isinstance(dec, ast.Name) and dec.id == "classmethod":
                continue
            else:
                _set_detail(reason=f"helper '{helper_fn.name}' has non-transparent decorator")
                return "ambiguous"

        # Verify async/await consistency across caller and helper calling conventions
        helper_is_async = isinstance(helper_fn, ast.AsyncFunctionDef)
        if not caller_is_async:
            if is_awaited or helper_is_async:
                _set_detail(
                    reason=(
                        f"sync caller '{caller_fn_name}' cannot await or delegate to "
                        f"async helper '{helper_fn.name}'"
                    )
                )
                return "ambiguous"
        else:
            if helper_is_async != is_awaited:
                _set_detail(reason=f"async/await mismatch calling helper '{helper_fn.name}'")
                return "ambiguous"

        # Reject parameter reassignment/mutation and collect verified pure local aliases
        param_mutated, helper_local_writes, pure_aliases = _analyze_helper_writes_and_aliases(
            helper_fn
        )
        if param_mutated:
            _set_detail(reason=f"helper '{helper_fn.name}' mutates or reassigns parameter(s)")
            return "ambiguous"

        helper_mod_bindings = file_bindings.get(helper_file) or _empty_module_bindings()
        helper_old_mod_bindings = file_old_bindings.get(helper_file) or _empty_module_bindings()
        helper_shadowed_mod = (
            _collect_module_shadowed_names(helper_mod_bindings)
            | _collect_module_shadowed_names(helper_old_mod_bindings)
        )

        helper_defs_ok, _helper_slot_map, helper_defs_reason = (
            _verify_fn_param_binding_compatibility(
                helper_fn, helper_fn, helper_shadowed_mod
            )
        )
        if not helper_defs_ok:
            _set_detail(reason=f"helper '{helper_fn.name}': {helper_defs_reason}")
            return "ambiguous"

        # Resolve and verify helper return contract purity + local binding inlining
        inlined_helper_val = _resolve_and_verify_pure_fn_key_value(
            helper_fn, sym, helper_shadowed_mod
        )
        if inlined_helper_val is None:
            _set_detail(
                reason=f"helper '{helper_fn.name}' return value for '{sym}' is not provably pure"
            )
            return "ambiguous"

        # Inline straight-line pure local bindings in caller call arguments before binding
        inlined_call_node = copy.deepcopy(call_node)
        inlined_call_node.args = [
            _inline_local_bindings(a, caller_new_pure_bindings)
            for a in inlined_call_node.args
        ]
        for kw in inlined_call_node.keywords:
            kw.value = _inline_local_bindings(kw.value, caller_new_pure_bindings)

        # Bind formal parameters to caller call arguments
        eff_receiver = (
            receiver_or_mod
            if (receiver_or_mod in ("self", "cls") and not is_staticmethod)
            else None
        )
        bound_args = _bind_py_call_args(
            helper_fn.args, inlined_call_node, receiver_name=eff_receiver
        )
        if bound_args is None:
            _set_detail(reason=f"failed to bind call arguments to helper '{helper_fn.name}'")
            return "ambiguous"

        cross_file = bool(caller_file and helper_file and caller_file != helper_file)

        substituted_new_val_ast = _substitute_helper_val_expr(
            inlined_helper_val,
            bound_args,
            pure_aliases,
            helper_local_writes,
            caller_bound_names,
            cross_file or caller_is_partial,
            helper_shadowed_names=helper_shadowed_mod,
        )
        if substituted_new_val_ast is None:
            _set_detail(
                reason=f"helper '{helper_fn.name}' value for '{sym}' uses unresolved local or global"
            )
            return "ambiguous"

        if not _is_provably_pure_value_expr(
            substituted_new_val_ast, caller_new_allowed_params, caller_new_eff_shadowed
        ):
            _set_detail(
                reason=f"helper '{helper_fn.name}' substituted value for '{sym}' is not provably pure"
            )
            return "ambiguous"

        if _value_ast_canon(substituted_new_val_ast) != old_renamed_dump:
            _set_detail(
                reason=f"helper '{helper_fn.name}' value expression for '{sym}' is not equivalent"
            )
            return "ambiguous"

        if _expr_free_names(substituted_new_val_ast) & forbidden_taint:
            _set_detail(
                reason=f"helper '{helper_fn.name}' argument for '{sym}' depends on mutated/tainted var"
            )
            return "ambiguous"

        resolved_helper_names.add(helper_fn.name)
        matched_helper_file = helper_file
        matched_helper_hunk = helper_hunk

    helper_label = sorted(resolved_helper_names)[0] if len(resolved_helper_names) == 1 else ""
    _set_detail(
        helper_fn=helper_label,
        helper_file=matched_helper_file,
        helper_hunk=matched_helper_hunk,
    )
    return "preserved"


def _analyze_compatibility_hunks(
    claimed_file: str,
    matched_hunks: list[dict[str, Any]],
    claimed_targets: list[str],
    all_file_hunks: list[dict[str, Any]] | None = None,
    parsed_diff: dict[str, dict[str, Any]] | None = None,
    line_in_matched_hunk: bool = True,
) -> tuple[str, list[str], list[str], str]:
    """Compare old vs new public interface contracts across hunks and patch files.

    Returns (verdict, checked_materials, missing_materials, rationale).
    """
    file_hunks = all_file_hunks if all_file_hunks is not None else matched_hunks
    matched_ids = {id(h) for h in matched_hunks}
    claimed_is_test = _is_test_path(claimed_file)
    import_aliases = _extract_import_aliases(file_hunks)

    # Pre-extract contracts & helper emitters across all effective hunks in claimed_file and patch
    file_hunk_records: list[dict[str, Any]] = []
    patch_hunk_pool: list[dict[str, Any]] = []
    for fh in file_hunks:
        rec = {
            "file": claimed_file,
            "hunk": fh,
            "old_c": _extract_side_contracts(fh["old_side_code"], fh, claimed_file),
            "new_c": _extract_side_contracts(fh["new_side_code"], fh, claimed_file),
            "emitters": _extract_helper_emitters(fh, claimed_file),
        }
        file_hunk_records.append(rec)
        patch_hunk_pool.append(rec)

    if isinstance(parsed_diff, dict):
        for other_path, entry in parsed_diff.items():
            if other_path == claimed_file:
                continue
            if not claimed_is_test and _is_test_path(other_path):
                continue
            for oh in entry.get("hunks") or []:
                if not oh.get("has_effective_code_change"):
                    continue
                patch_hunk_pool.append({
                    "file": other_path,
                    "hunk": oh,
                    "old_c": _extract_side_contracts(oh["old_side_code"], oh, other_path),
                    "new_c": _extract_side_contracts(oh["new_side_code"], oh, other_path),
                    "emitters": _extract_helper_emitters(oh, other_path),
                })

    breaking: list[dict[str, Any]] = []
    ambiguous_migrated: list[dict[str, Any]] = []
    value_changed: list[dict[str, Any]] = []
    preserved: list[dict[str, Any]] = []
    additive: list[dict[str, Any]] = []
    untouched_preserved: list[dict[str, Any]] = []
    extra_checked_spans: list[str] = []
    matched_local_rename_syms: set[str] = set()
    old_side_code_all: list[str] = []
    removed_code_all: list[str] = []
    added_code_all: list[str] = []
    all_file_hunks_safe = True
    matched_hunks_have_opaque_or_const = False
    other_patch_hunks_opaque_or_const = False
    claimed_is_c = _file_ext(claimed_file) in _C_SOURCE_EXTS
    claimed_is_py = _file_ext(claimed_file) in {".py", ".pyi"}
    file_py_mod_bindings = (
        _analyze_py_file_module_bindings(file_hunks, side_key="new_side_code")
        if claimed_is_py
        else _empty_module_bindings()
    )
    file_py_old_mod_bindings = (
        _analyze_py_file_module_bindings(file_hunks, side_key="old_side_code")
        if claimed_is_py
        else _empty_module_bindings()
    )
    file_py_shadowed_mod = (
        _collect_module_shadowed_names(file_py_mod_bindings)
        | _collect_module_shadowed_names(file_py_old_mod_bindings)
        if claimed_is_py
        else set()
    )

    for rec in file_hunk_records:
        hunk = rec["hunk"]
        old_c = rec["old_c"]
        new_c = rec["new_c"]
        is_matched = id(hunk) in matched_ids

        h_breaking: list[dict[str, Any]] = []
        h_ambiguous: list[dict[str, Any]] = []
        h_value_changed: list[dict[str, Any]] = []
        h_preserved: list[dict[str, Any]] = []
        h_additive: list[dict[str, Any]] = []
        h_untouched: list[dict[str, Any]] = []
        h_extra_spans: list[str] = []
        hunk_sig_broken = False
        is_local_rename, rename_map = _analyze_pure_local_rename_hunk(
            hunk, claimed_file, old_c, new_c
        )
        rename_syms = (
            set(rename_map.keys()) | set(rename_map.values())
            if is_local_rename
            else set()
        )
        if is_local_rename:
            mutated_vars: set[str] = set()
            tainted_vars: set[str] = set()
        else:
            mutated_vars, tainted_vars = _extract_hunk_tainted_vars(hunk, claimed_file)

        # 1. Python function signatures (exact call-binding compatibility)
        hunk_old_py_funcs = (
            _parse_py_side_functions(
                hunk.get("old_side_code") or [],
                hunk.get("header_context") or "",
                hunk.get("header_context_indent"),
            )
            if claimed_is_py
            else {}
        )
        hunk_new_py_funcs = (
            _parse_py_side_functions(
                hunk.get("new_side_code") or [],
                hunk.get("header_context") or "",
                hunk.get("header_context_indent"),
            )
            if claimed_is_py
            else {}
        )
        for fname in sorted(set(old_c["py_funcs"]) | set(new_c["py_funcs"])):
            old_f = old_c["py_funcs"].get(fname)
            new_f = new_c["py_funcs"].get(fname)
            if not ((old_f and old_f["touched"]) or (new_f and new_f["touched"])):
                if old_f and new_f and not hunk["removed_code"]:
                    fn_body_unchanged = True
                    if claimed_is_py:
                        o_items = hunk_old_py_funcs.get(fname) or []
                        n_items = hunk_new_py_funcs.get(fname) or []
                        if len(o_items) != 1 or len(n_items) != 1:
                            fn_body_unchanged = False
                        else:
                            o_node = o_items[0]["node"]
                            n_node = n_items[0]["node"]
                            if ast.dump(o_node, include_attributes=False) != ast.dump(
                                n_node, include_attributes=False
                            ):
                                fn_body_unchanged = False
                    if fn_body_unchanged:
                        h_untouched.append({
                            "symbol": fname,
                            "kind": "function",
                            "text": f"function '{fname}'",
                        })
                continue
            if old_f and not new_f:
                h_breaking.append({
                    "symbol": fname,
                    "kind": "function",
                    "text": f"removed function '{fname}'",
                })
                hunk_sig_broken = True
            elif new_f and not old_f:
                h_additive.append({
                    "symbol": fname,
                    "kind": "function",
                    "text": f"function '{fname}'",
                })
            elif old_f and new_f:
                old_params_full = list(old_f["params"])
                new_params_full = list(new_f["params"])
                stripped_receivers: list[str] = []
                if (
                    old_params_full
                    and new_params_full
                    and old_params_full[0]["name"] == new_params_full[0]["name"]
                    and old_params_full[0]["name"] in ("self", "cls")
                    and old_params_full[0]["kind"] in ("posonly", "pos_or_kw")
                    and new_params_full[0]["kind"] in ("posonly", "pos_or_kw")
                    and not old_params_full[0]["has_default"]
                    and not new_params_full[0]["has_default"]
                ):
                    stripped_receivers.append(old_params_full[0]["name"])
                    old_params = old_params_full[1:]
                    new_params = new_params_full[1:]
                else:
                    old_params = old_params_full
                    new_params = new_params_full

                old_pos = [p for p in old_params if p["kind"] in ("posonly", "pos_or_kw")]
                new_pos = [p for p in new_params if p["kind"] in ("posonly", "pos_or_kw")]
                old_var_pos = next((p for p in old_params if p["kind"] == "var_pos"), None)
                new_var_pos = next((p for p in new_params if p["kind"] == "var_pos"), None)
                old_var_kw = next((p for p in old_params if p["kind"] == "var_kw"), None)
                new_var_kw = next((p for p in new_params if p["kind"] == "var_kw"), None)
                old_kw_map = {
                    p["name"]: p for p in old_params if p["kind"] in ("pos_or_kw", "kwonly")
                }
                new_kw_map = {
                    p["name"]: p for p in new_params if p["kind"] in ("pos_or_kw", "kwonly")
                }

                fn_breaking: list[dict[str, Any]] = []
                if bool(old_f.get("is_async", False)) != bool(new_f.get("is_async", False)):
                    old_cc = "async" if old_f.get("is_async", False) else "sync"
                    new_cc = "async" if new_f.get("is_async", False) else "sync"
                    fn_breaking.append({
                        "symbol": fname,
                        "kind": "function",
                        "text": f"changed calling convention of '{fname}' ({old_cc} -> {new_cc})",
                    })
                opt_to_req: list[str] = []
                kind_restricted: list[str] = []
                pos_reordered: list[str] = []
                pos_renamed_or_shifted: list[str] = []
                pos_renamed_related: list[str] = []
                kw_removed: list[str] = []
                added_required: list[str] = []
                added_optional: list[str] = []

                # (a) Removed *args / **kwargs
                if old_var_pos is not None and new_var_pos is None:
                    fn_breaking.append({
                        "symbol": fname,
                        "kind": "function",
                        "related_symbols": [old_var_pos["name"], f"*{old_var_pos['name']}"],
                        "text": f"removed *{old_var_pos['name']} on '{fname}'",
                    })
                if old_var_kw is not None and new_var_kw is None:
                    fn_breaking.append({
                        "symbol": fname,
                        "kind": "function",
                        "related_symbols": [old_var_kw["name"], f"**{old_var_kw['name']}"],
                        "text": f"removed **{old_var_kw['name']} on '{fname}'",
                    })

                # (b) Positional arity & *args binding shift
                if new_var_pos is None and len(new_pos) < len(old_pos):
                    dropped = [p["name"] for p in old_pos[len(new_pos):]]
                    fn_breaking.append({
                        "symbol": fname,
                        "kind": "function",
                        "related_symbols": list(dropped),
                        "text": f"removed positional param(s) {dropped} on '{fname}'",
                    })
                if old_var_pos is not None and len(new_pos) > len(old_pos):
                    inserted_before_varpos = [p["name"] for p in new_pos[len(old_pos):]]
                    rel_varpos = list(
                        dict.fromkeys(
                            inserted_before_varpos
                            + [old_var_pos["name"], f"*{old_var_pos['name']}"]
                            + (
                                [new_var_pos["name"], f"*{new_var_pos['name']}"]
                                if new_var_pos is not None
                                else []
                            )
                        )
                    )
                    fn_breaking.append({
                        "symbol": fname,
                        "kind": "function",
                        "related_symbols": rel_varpos,
                        "text": (
                            f"inserted positional param(s) {inserted_before_varpos} "
                            f"before *{old_var_pos['name']} on '{fname}'"
                        ),
                    })
                if new_var_pos is not None and len(new_pos) < len(old_pos):
                    dropped_breaking = [
                        p["name"]
                        for p in old_pos[len(new_pos):]
                        if p["has_default"] or p["kind"] == "pos_or_kw"
                    ]
                    if dropped_breaking:
                        fn_breaking.append({
                            "symbol": fname,
                            "kind": "function",
                            "related_symbols": list(dropped_breaking),
                            "text": (
                                f"dropped positional param(s) {dropped_breaking} "
                                f"before *{new_var_pos['name']} on '{fname}'"
                            ),
                        })

                # (c) Slot-by-slot positional compatibility
                for i in range(min(len(old_pos), len(new_pos))):
                    op = old_pos[i]
                    np = new_pos[i]
                    if op["has_default"] and not np["has_default"]:
                        if op["name"] not in opt_to_req:
                            opt_to_req.append(op["name"])
                        if np["name"] != op["name"] and np["name"] not in opt_to_req:
                            opt_to_req.append(np["name"])
                    if op["kind"] == "pos_or_kw":
                        if np["name"] != op["name"]:
                            pos_renamed_or_shifted.append(f"{op['name']}->{np['name']}")
                            pos_renamed_related.extend([op["name"], np["name"]])
                        elif np["kind"] != "pos_or_kw":
                            if op["name"] not in kind_restricted:
                                kind_restricted.append(op["name"])
                    elif op["kind"] == "posonly":
                        other_old_pos_names = {
                            p["name"] for j, p in enumerate(old_pos) if j != i
                        }
                        other_new_pos_names = {
                            p["name"] for j, p in enumerate(new_pos) if j != i
                        }
                        if np["name"] != op["name"] and (
                            np["name"] in other_old_pos_names
                            or op["name"] in other_new_pos_names
                        ):
                            pos_reordered.extend([op["name"], np["name"]])

                # (d) Appended positional params (when old_var_pos is None)
                if old_var_pos is None and len(new_pos) > len(old_pos):
                    for np in new_pos[len(old_pos):]:
                        if not np["has_default"]:
                            was_req_kw = (
                                np["name"] in old_kw_map
                                and not old_kw_map[np["name"]]["has_default"]
                            )
                            if not was_req_kw and np["name"] not in added_required:
                                added_required.append(np["name"])
                        else:
                            if np["name"] not in old_kw_map and np["name"] not in added_optional:
                                added_optional.append(np["name"])

                # (e) Keyword-callable params (old_kw_map vs new_kw_map)
                for kname, op in old_kw_map.items():
                    if kname not in new_kw_map:
                        if kname not in kw_removed:
                            kw_removed.append(kname)
                    else:
                        np = new_kw_map[kname]
                        if op["kind"] == "pos_or_kw" and np["kind"] == "kwonly":
                            if kname not in kind_restricted:
                                kind_restricted.append(kname)
                        if op["has_default"] and not np["has_default"]:
                            if kname not in opt_to_req:
                                opt_to_req.append(kname)

                for kname, np in new_kw_map.items():
                    if kname not in old_kw_map and np["kind"] == "kwonly":
                        if not np["has_default"]:
                            if kname not in added_required:
                                added_required.append(kname)
                        else:
                            if kname not in added_optional:
                                added_optional.append(kname)

                if opt_to_req:
                    uniq_o2r = list(dict.fromkeys(opt_to_req))
                    fn_breaking.append({
                        "symbol": fname,
                        "kind": "function",
                        "related_symbols": uniq_o2r,
                        "text": f"changed optional param(s) {uniq_o2r} to required on '{fname}'",
                    })
                if kind_restricted:
                    uniq_kr = list(dict.fromkeys(kind_restricted))
                    fn_breaking.append({
                        "symbol": fname,
                        "kind": "function",
                        "related_symbols": uniq_kr,
                        "text": f"restricted calling convention for param(s) {uniq_kr} on '{fname}'",
                    })
                if pos_reordered:
                    fn_breaking.append({
                        "symbol": fname,
                        "kind": "function",
                        "related_symbols": list(
                            dict.fromkeys(pos_reordered + [p["name"] for p in old_pos])
                        ),
                        "text": f"reordered positional params on '{fname}'",
                    })
                if pos_renamed_or_shifted:
                    fn_breaking.append({
                        "symbol": fname,
                        "kind": "function",
                        "related_symbols": list(dict.fromkeys(pos_renamed_related)),
                        "text": (
                            f"renamed or shifted positional param(s) "
                            f"{pos_renamed_or_shifted} on '{fname}'"
                        ),
                    })
                if kw_removed:
                    uniq_kw = list(dict.fromkeys(kw_removed))
                    fn_breaking.append({
                        "symbol": fname,
                        "kind": "function",
                        "related_symbols": uniq_kw,
                        "text": f"removed or restricted param(s) {uniq_kw} on '{fname}'",
                    })
                if added_required:
                    uniq_ar = list(dict.fromkeys(added_required))
                    fn_breaking.append({
                        "symbol": fname,
                        "kind": "function",
                        "related_symbols": uniq_ar,
                        "text": f"added required param(s) {uniq_ar} on '{fname}'",
                    })

                if fn_breaking:
                    h_breaking.extend(fn_breaking)
                    hunk_sig_broken = True
                else:
                    pres_rel: list[str] = list(stripped_receivers)
                    for p in old_params:
                        pres_rel.append(p["name"])
                        if p["kind"] == "var_pos":
                            pres_rel.append(f"*{p['name']}")
                        elif p["kind"] == "var_kw":
                            pres_rel.append(f"**{p['name']}")
                    for p in new_params:
                        pres_rel.append(p["name"])
                        if p["kind"] == "var_pos":
                            pres_rel.append(f"*{p['name']}")
                        elif p["kind"] == "var_kw":
                            pres_rel.append(f"**{p['name']}")
                    uniq_pres_rel = list(dict.fromkeys(pres_rel))

                    fn_sem_changed = False
                    fn_sem_reason = ""
                    if claimed_is_py:
                        o_fn_items = hunk_old_py_funcs.get(fname) or []
                        n_fn_items = hunk_new_py_funcs.get(fname) or []
                        if len(o_fn_items) == 1 and len(n_fn_items) == 1:
                            o_fi, n_fi = o_fn_items[0], n_fn_items[0]
                            o_fn_node, n_fn_node = o_fi["node"], n_fi["node"]
                            bind_ok, _slot_map, bind_reason = _verify_fn_param_binding_compatibility(
                                o_fn_node, n_fn_node, file_py_shadowed_mod
                            )
                            if o_fi.get("sig_unprovable") or n_fi.get("sig_unprovable"):
                                fn_sem_changed = True
                                fn_sem_reason = f"function '{fname}' has truncated or unprovable signature"
                            elif not bind_ok:
                                fn_sem_changed = True
                                fn_sem_reason = f"function '{fname}': {bind_reason}"
                            elif (
                                o_fi["class_decorated"]
                                or n_fi["class_decorated"]
                                or _has_non_transparent_decorator(o_fn_node)
                                or _has_non_transparent_decorator(n_fn_node)
                                or _decorator_signature(o_fn_node) != _decorator_signature(n_fn_node)
                                or _fn_references_dynamic_builtins(o_fn_node)
                                or _fn_references_dynamic_builtins(n_fn_node)
                            ):
                                fn_sem_changed = True
                                fn_sem_reason = f"function '{fname}' has non-transparent decorator or dynamic reflection"
                            else:
                                o_body_d = [ast.dump(s, include_attributes=False) for s in o_fn_node.body]
                                n_body_d = [ast.dump(s, include_attributes=False) for s in n_fn_node.body]
                                if o_body_d != n_body_d:
                                    if (
                                        not _is_in_provable_return_subset(o_fn_node)
                                        or not _is_in_provable_return_subset(n_fn_node)
                                    ):
                                        fn_sem_changed = True
                                        fn_sem_reason = f"function '{fname}' body modified outside provable subset"
                                    else:
                                        n_body_info = _analyze_straight_line_fn_body(
                                            n_fn_node, file_py_shadowed_mod
                                        )
                                        if n_body_info is None:
                                            fn_sem_changed = True
                                            fn_sem_reason = f"function '{fname}' body contains non-pure or side-effecting statements"
                                        else:
                                            n_allowed_p, n_eff_sh, n_pure_b = n_body_info
                                            n_ret_val = n_fn_node.body[-1].value if isinstance(n_fn_node.body[-1], ast.Return) else None
                                            if n_ret_val is None:
                                                fn_sem_changed = True
                                                fn_sem_reason = f"function '{fname}' body has bare return"
                                            else:
                                                inlined_n_ret = _inline_local_bindings(n_ret_val, n_pure_b)
                                                if not _is_provably_pure_value_expr(
                                                    inlined_n_ret, n_allowed_p, n_eff_sh
                                                ):
                                                    fn_sem_changed = True
                                                    fn_sem_reason = f"function '{fname}' modified body returns non-pure expression"
                                                else:
                                                    added_new_param_names = set(added_optional)
                                                    if old_var_pos is None and new_var_pos is not None:
                                                        added_new_param_names.add(new_var_pos["name"])
                                                    if old_var_kw is None and new_var_kw is not None:
                                                        added_new_param_names.add(new_var_kw["name"])
                                                    o_ret_val = (
                                                        o_fn_node.body[-1].value
                                                        if (
                                                            o_fn_node.body
                                                            and isinstance(o_fn_node.body[-1], ast.Return)
                                                        )
                                                        else None
                                                    )
                                                    param_rename_map: dict[str, str] = {}
                                                    for pi in range(min(len(old_pos), len(new_pos))):
                                                        if (
                                                            old_pos[pi]["kind"] == "posonly"
                                                            and old_pos[pi]["name"] != new_pos[pi]["name"]
                                                        ):
                                                            param_rename_map[old_pos[pi]["name"]] = new_pos[pi]["name"]
                                                    if (
                                                        old_var_pos is not None
                                                        and new_var_pos is not None
                                                        and old_var_pos["name"] != new_var_pos["name"]
                                                    ):
                                                        param_rename_map[old_var_pos["name"]] = new_var_pos["name"]
                                                    if (
                                                        old_var_kw is not None
                                                        and new_var_kw is not None
                                                        and old_var_kw["name"] != new_var_kw["name"]
                                                    ):
                                                        param_rename_map[old_var_kw["name"]] = new_var_kw["name"]

                                                    is_alpha_equiv_ret = False
                                                    if param_rename_map and o_ret_val is not None:
                                                        o_body_info = _analyze_straight_line_fn_body(
                                                            o_fn_node, file_py_shadowed_mod
                                                        )
                                                        if o_body_info is not None:
                                                            o_allowed_p, o_eff_sh, o_pure_b = o_body_info
                                                            inlined_o_ret = _inline_local_bindings(
                                                                o_ret_val, o_pure_b
                                                            )
                                                            if _is_provably_pure_value_expr(
                                                                inlined_o_ret, o_allowed_p, o_eff_sh
                                                            ):
                                                                renamed_o_ret = _rename_ast_names(
                                                                    inlined_o_ret, param_rename_map
                                                                )
                                                                if ast.dump(
                                                                    renamed_o_ret, include_attributes=False
                                                                ) == ast.dump(
                                                                    inlined_n_ret, include_attributes=False
                                                                ):
                                                                    is_alpha_equiv_ret = True

                                                    is_dict_ret_pair = isinstance(o_ret_val, ast.Dict) and isinstance(
                                                        inlined_n_ret, ast.Dict
                                                    )
                                                    is_additive_tuple_ret = False
                                                    if (
                                                        isinstance(o_ret_val, ast.Tuple)
                                                        and isinstance(inlined_n_ret, ast.Tuple)
                                                        and added_new_param_names
                                                    ):
                                                        o_elt_dumps = [
                                                            ast.dump(e, include_attributes=False)
                                                            for e in o_ret_val.elts
                                                        ]
                                                        n_elt_dumps = [
                                                            ast.dump(e, include_attributes=False)
                                                            for e in inlined_n_ret.elts
                                                        ]
                                                        o_elt_set = set(o_elt_dumps)
                                                        extra_elts = [
                                                            e
                                                            for e, d in zip(inlined_n_ret.elts, n_elt_dumps)
                                                            if d not in o_elt_set
                                                        ]
                                                        if (
                                                            all(d in n_elt_dumps for d in o_elt_dumps)
                                                            and extra_elts
                                                            and all(
                                                                isinstance(e, ast.Name)
                                                                and e.id in added_new_param_names
                                                                for e in extra_elts
                                                            )
                                                        ):
                                                            is_additive_tuple_ret = True
                                                    if not (
                                                        is_alpha_equiv_ret
                                                        or is_dict_ret_pair
                                                        or is_additive_tuple_ret
                                                    ):
                                                        fn_sem_changed = True
                                                        fn_sem_reason = f"function '{fname}' body return value changed"
                        else:
                            # Fallback when full function body failed AST parsing (e.g. git diff -U3/-U0
                            # cutting off mid-docstring, mid-dict, or mid-call): validate header stub AST,
                            # parameter call-binding compatibility, decorators, and identical truncated body tail.
                            if len(o_fn_items) > 1 or len(n_fn_items) > 1:
                                fn_sem_changed = True
                                fn_sem_reason = f"function '{fname}' has multiple definitions in hunk"
                            else:
                                o_stub_info, o_tail, o_bad = _extract_py_stub_fn_from_side(
                                    hunk.get("old_side_code") or [], fname
                                )
                                n_stub_info, n_tail, n_bad = _extract_py_stub_fn_from_side(
                                    hunk.get("new_side_code") or [], fname
                                )
                                if o_bad or n_bad or o_stub_info is None or n_stub_info is None:
                                    fn_sem_changed = True
                                    fn_sem_reason = f"function '{fname}' has truncated or unprovable signature"
                                else:
                                    o_stub = o_stub_info["node"]
                                    n_stub = n_stub_info["node"]
                                    bind_ok_s, slot_map_s, bind_reason_s = _verify_fn_param_binding_compatibility(
                                        o_stub, n_stub, file_py_shadowed_mod
                                    )
                                    if not bind_ok_s:
                                        fn_sem_changed = True
                                        fn_sem_reason = f"function '{fname}': {bind_reason_s}"
                                    elif any(k != v for k, v in slot_map_s.items()):
                                        fn_sem_changed = True
                                        fn_sem_reason = (
                                            f"function '{fname}' renames parameter(s) without parseable full body"
                                        )
                                    elif (
                                        o_stub_info["class_decorated"]
                                        or n_stub_info["class_decorated"]
                                        or _has_non_transparent_decorator(o_stub)
                                        or _has_non_transparent_decorator(n_stub)
                                        or _decorator_signature(o_stub) != _decorator_signature(n_stub)
                                    ):
                                        fn_sem_changed = True
                                        fn_sem_reason = (
                                            f"function '{fname}' has non-transparent or modified decorator"
                                        )
                                    elif o_tail != n_tail:
                                        fn_sem_changed = True
                                        fn_sem_reason = f"function '{fname}' has modified lines in truncated body"

                    if fn_sem_changed:
                        h_value_changed.append({
                            "symbol": fname,
                            "kind": "function",
                            "related_symbols": uniq_pres_rel,
                            "text": fn_sem_reason,
                        })
                    else:
                        h_preserved.append({
                            "symbol": fname,
                            "kind": "function",
                            "related_symbols": uniq_pres_rel,
                            "text": f"function '{fname}'",
                        })
                        for opt in added_optional:
                            h_additive.append({
                                "symbol": opt,
                                "kind": "optional_param",
                                "related_symbols": [fname],
                                "text": f"optional param '{opt}' on '{fname}'",
                            })
                        if old_var_pos is None and new_var_pos is not None:
                            h_additive.append({
                                "symbol": new_var_pos["name"],
                                "kind": "vararg_param",
                                "related_symbols": [fname, f"*{new_var_pos['name']}"],
                                "text": f"*{new_var_pos['name']} on '{fname}'",
                            })
                        if old_var_kw is None and new_var_kw is not None:
                            h_additive.append({
                                "symbol": new_var_kw["name"],
                                "kind": "vararg_param",
                                "related_symbols": [fname, f"**{new_var_kw['name']}"],
                                "text": f"**{new_var_kw['name']} on '{fname}'",
                            })

        # 2. C / C++ function signatures
        for fname in sorted(set(old_c["c_funcs"]) | set(new_c["c_funcs"])):
            old_f = old_c["c_funcs"].get(fname)
            new_f = new_c["c_funcs"].get(fname)
            if not ((old_f and old_f["touched"]) or (new_f and new_f["touched"])):
                if (
                    old_f
                    and new_f
                    and not hunk["removed_code"]
                    and not old_f.get("is_def", False)
                    and not new_f.get("is_def", False)
                    and not _has_non_py_control_flow_change(hunk, is_c=True)
                    and not any(re.search(r"\breturn\b", ln) for ln in (hunk.get("added_code") or []))
                ):
                    h_untouched.append({
                        "symbol": fname,
                        "kind": "c_function",
                        "text": f"C function '{fname}'",
                    })
                continue
            if old_f and not new_f:
                h_breaking.append({
                    "symbol": fname,
                    "kind": "c_function",
                    "text": f"removed C function '{fname}'",
                })
                hunk_sig_broken = True
            elif new_f and not old_f:
                h_additive.append({
                    "symbol": fname,
                    "kind": "c_function",
                    "text": f"C function '{fname}'",
                })
            elif old_f and new_f:
                old_types = [t for t, _ in old_f["params"]]
                new_types = [t for t, _ in new_f["params"]]
                old_pnames = [n for _, n in old_f["params"] if n]
                new_pnames = [n for _, n in new_f["params"] if n]
                removed_pnames = [n for n in old_pnames if n not in new_pnames]
                if old_f["ret"] != new_f["ret"]:
                    h_breaking.append({
                        "symbol": fname,
                        "kind": "c_function",
                        "text": f"changed return type of '{fname}' ({old_f['ret']} -> {new_f['ret']})",
                    })
                    hunk_sig_broken = True
                elif len(old_types) != len(new_types):
                    h_breaking.append({
                        "symbol": fname,
                        "kind": "c_function",
                        "related_symbols": removed_pnames,
                        "text": (
                            f"changed C parameter count of '{fname}' "
                            f"({len(old_types)} -> {len(new_types)})"
                        ),
                    })
                    hunk_sig_broken = True
                elif old_types != new_types:
                    h_breaking.append({
                        "symbol": fname,
                        "kind": "c_function",
                        "text": f"changed C parameter types of '{fname}'",
                    })
                    hunk_sig_broken = True
                else:
                    c_def_body_dirty = bool(
                        (old_f.get("is_def", False) or new_f.get("is_def", False))
                        and (
                            _has_non_py_control_flow_change(hunk, is_c=True)
                            or mutated_vars
                            or old_f["params"] != new_f["params"]
                            or any(
                                re.search(r"\breturn\b", ln)
                                for ln in (hunk.get("removed_code") or []) + (hunk.get("added_code") or [])
                            )
                        )
                    )
                    if c_def_body_dirty:
                        h_value_changed.append({
                            "symbol": fname,
                            "kind": "c_function",
                            "related_symbols": list(dict.fromkeys(old_pnames + new_pnames)),
                            "text": f"C function '{fname}' body/control-flow changed",
                        })
                    else:
                        h_preserved.append({
                            "symbol": fname,
                            "kind": "c_function",
                            "related_symbols": list(dict.fromkeys(old_pnames + new_pnames)),
                            "text": f"C function '{fname}'",
                        })

        # 3. Dict / JSON keys & CLI flags (with value-expression equivalence & helper delegation)
        fn_names_with_key_drift: set[str] = set()
        for kind_label, bucket in (
            ("key", "keys"),
            ("flag", "flags"),
        ):
            old_map = old_c[bucket]
            new_map = new_c[bucket]
            for name in sorted(set(old_map) | set(new_map)):
                in_old = name in old_map
                in_new = name in new_map
                is_touched = bool(old_map.get(name, False) or new_map.get(name, False))

                # For dict keys present on both sides, verify value-expression equivalence & taint
                if bucket == "keys" and in_old and in_new and claimed_is_c:
                    c_val_chg, c_val_reason = _c_json_key_semantically_changed(
                        hunk,
                        claimed_file,
                        old_c,
                        new_c,
                        name,
                        is_local_rename=is_local_rename,
                        mutated_vars=mutated_vars,
                    )
                    if c_val_chg:
                        h_value_changed.append({
                            "symbol": name,
                            "kind": kind_label,
                            "text": c_val_reason,
                        })
                        continue
                if bucket == "keys" and in_old and in_new and not claimed_is_c:
                    if (
                        claimed_is_py
                        and is_touched
                        and _is_same_hunk_cross_function_key_migration(hunk, name)
                    ):
                        proof_detail: dict[str, Any] = {}
                        proof_status = _prove_python_helper_return_contract_preserved(
                            hunk,
                            patch_hunk_pool,
                            name,
                            rename_map if is_local_rename else {},
                            mutated_vars,
                            tainted_vars,
                            import_aliases=import_aliases,
                            detail_out=proof_detail,
                        )
                        if proof_status == "preserved" and not hunk_sig_broken:
                            helper_fn = proof_detail.get("helper_fn") or ""
                            other_file = proof_detail.get("helper_file") or claimed_file
                            other_hunk = proof_detail.get("helper_hunk")
                            h_preserved.append({
                                "symbol": name,
                                "kind": kind_label,
                                "related_symbols": [helper_fn] if helper_fn else [],
                                "text": (
                                    f"{kind_label} '{name}' (delegated to helper '{helper_fn}')"
                                    if helper_fn
                                    else f"{kind_label} '{name}'"
                                ),
                            })
                            if isinstance(other_hunk, dict) and id(other_hunk) != id(hunk):
                                span_ref = f"diff:{other_file}:{other_hunk['header']}"
                                if span_ref not in h_extra_spans:
                                    h_extra_spans.append(span_ref)
                        else:
                            cand_file = proof_detail.get("candidate_file") or claimed_file
                            cand_hunk = proof_detail.get("candidate_hunk")
                            reason = (
                                proof_detail.get("reason")
                                or "without proven helper return-value preservation"
                            )
                            loc_desc = (
                                f"{cand_file} ({cand_hunk['header']})"
                                if isinstance(cand_hunk, dict)
                                else claimed_file
                            )
                            h_ambiguous.append({
                                "symbol": name,
                                "kind": kind_label,
                                "text": f"{kind_label} '{name}' moved to {loc_desc} ({reason})",
                            })
                            for e_fn, e_items in hunk_old_py_funcs.items():
                                if any(_ast_has_dict_key(ei["node"], name) for ei in e_items):
                                    fn_names_with_key_drift.add(e_fn)
                            if isinstance(cand_hunk, dict) and id(cand_hunk) != id(hunk):
                                span_ref = f"diff:{cand_file}:{cand_hunk['header']}"
                                if span_ref not in h_extra_spans:
                                    h_extra_spans.append(span_ref)
                        continue

                    old_vals = old_c.get("key_values", {}).get(name, [])
                    new_vals = new_c.get("key_values", {}).get(name, [])
                    val_sem_changed = False
                    val_reason = ""
                    checked_enclosing_fn = False
                    py_surface_rename: dict[str, str] = {}
                    py_surface_rename_conflict = False

                    if claimed_is_py:
                        # Hardened same-function return-dict check within explicit provable subset
                        h_hdr_ctx = hunk.get("header_context") or ""
                        h_hdr_ind = hunk.get("header_context_indent")
                        old_funcs_in_hunk = _parse_py_side_functions(
                            hunk.get("old_side_code") or [], h_hdr_ctx, h_hdr_ind
                        )
                        new_funcs_in_hunk = _parse_py_side_functions(
                            hunk.get("new_side_code") or [], h_hdr_ctx, h_hdr_ind
                        )
                        for fn_name, old_fn_items in old_funcs_in_hunk.items():
                            old_had_key = any(
                                _fn_direct_has_dict_key(oi["node"], name)
                                or _ast_has_dict_key(oi["node"], name)
                                for oi in old_fn_items
                            )
                            if not old_had_key:
                                continue
                            checked_enclosing_fn = True
                            new_fn_items = new_funcs_in_hunk.get(fn_name) or []
                            if len(old_fn_items) != 1 or len(new_fn_items) != 1:
                                val_sem_changed = True
                                fn_names_with_key_drift.add(fn_name)
                                val_reason = (
                                    f"key '{name}' in '{fn_name}' has ambiguous function definition"
                                )
                                break
                            old_info = old_fn_items[0]
                            new_info = new_fn_items[0]
                            old_fn = old_info["node"]
                            new_fn = new_info["node"]

                            if (
                                old_info.get("from_header")
                                or new_info.get("from_header")
                                or old_info.get("sig_unprovable")
                                or new_info.get("sig_unprovable")
                            ):
                                val_sem_changed = True
                                fn_names_with_key_drift.add(fn_name)
                                val_reason = (
                                    f"key '{name}' in '{fn_name}' has header-only or unprovable "
                                    f"function signature"
                                )
                                break

                            if isinstance(old_fn, ast.AsyncFunctionDef) != isinstance(
                                new_fn, ast.AsyncFunctionDef
                            ):
                                val_sem_changed = True
                                fn_names_with_key_drift.add(fn_name)
                                val_reason = (
                                    f"key '{name}' enclosing function '{fn_name}' "
                                    f"changed sync/async calling convention"
                                )
                                break

                            sig_ok, param_slot_map, sig_reason = (
                                _verify_fn_param_binding_compatibility(
                                    old_fn, new_fn, file_py_shadowed_mod
                                )
                            )
                            if not sig_ok:
                                val_sem_changed = True
                                fn_names_with_key_drift.add(fn_name)
                                val_reason = (
                                    f"key '{name}' in '{fn_name}': {sig_reason}"
                                )
                                break

                            fn_scope = new_info["scope"]
                            binding_compromised = bool(
                                file_py_mod_bindings["has_dynamic_reflection"]
                                or file_py_mod_bindings["has_star_import"]
                                or file_py_mod_bindings["has_unparseable_import"]
                                or new_info["class_decorated"]
                                or old_info["class_decorated"] != new_info["class_decorated"]
                            )
                            if not binding_compromised and fn_scope == "module":
                                exp_defs = 0 if new_info["from_header"] else 1
                                if (
                                    fn_name in file_py_mod_bindings["module_value_writes"]
                                    or fn_name in file_py_mod_bindings["conditional_module_defs"]
                                    or fn_name in file_py_mod_bindings["from_imports"]
                                    or fn_name in file_py_mod_bindings["mod_imports"]
                                    or file_py_mod_bindings["module_def_counts"].get(fn_name, 0) != exp_defs
                                ):
                                    binding_compromised = True
                            elif not binding_compromised and fn_scope.startswith("class:"):
                                cls_nm = fn_scope[len("class:") :]
                                if (
                                    cls_nm in file_py_mod_bindings["decorated_classes"]
                                    or cls_nm in file_py_mod_bindings["module_value_writes"]
                                    or cls_nm in file_py_mod_bindings["conditional_module_defs"]
                                    or file_py_mod_bindings["module_def_counts"].get(cls_nm, 0) != 1
                                    or fn_name in file_py_mod_bindings["class_body_writes"].get(cls_nm, set())
                                    or file_py_mod_bindings["class_method_counts"].get(cls_nm, {}).get(fn_name, 0) != 1
                                ):
                                    binding_compromised = True

                            decorator_compromised = (
                                _has_non_transparent_decorator(old_fn)
                                or _has_non_transparent_decorator(new_fn)
                                or _decorator_signature(old_fn) != _decorator_signature(new_fn)
                            )

                            if binding_compromised:
                                val_sem_changed = True
                                val_reason = (
                                    f"key '{name}' in '{fn_name}' has compromised module/class binding or reflection"
                                )
                                break
                            if decorator_compromised:
                                val_sem_changed = True
                                val_reason = (
                                    f"key '{name}' in '{fn_name}' has non-transparent or modified decorator"
                                )
                                break
                            if (
                                not _is_in_provable_return_subset(old_fn)
                                or not _is_in_provable_return_subset(new_fn)
                                or _fn_references_dynamic_builtins(old_fn)
                                or _fn_references_dynamic_builtins(new_fn)
                            ):
                                val_sem_changed = True
                                val_reason = (
                                    f"key '{name}' in '{fn_name}' uses construct outside provable return subset"
                                )
                                break
                            if _stmts_always_return(old_fn.body) and not _stmts_always_return(new_fn.body):
                                val_sem_changed = True
                                val_reason = (
                                    f"key '{name}' in '{fn_name}' is no longer unconditionally returned"
                                )
                                break
                            old_inlined_val = _resolve_and_verify_pure_fn_key_value(
                                old_fn, name, file_py_shadowed_mod
                            )
                            new_inlined_val = _resolve_and_verify_pure_fn_key_value(
                                new_fn, name, file_py_shadowed_mod
                            )
                            if old_inlined_val is None or new_inlined_val is None:
                                val_sem_changed = True
                                fn_names_with_key_drift.add(fn_name)
                                val_reason = (
                                    f"key '{name}' in '{fn_name}' is not provably returned "
                                    f"with a pure value expression"
                                )
                                break
                            old_fn_params = _extract_fn_param_names(old_fn)
                            safe_local_ren = (
                                {
                                    k: v
                                    for k, v in rename_map.items()
                                    if k not in old_fn_params
                                }
                                if is_local_rename
                                else {}
                            )
                            combined_rename = {**param_slot_map, **safe_local_ren}
                            old_cmp_val = _rename_ast_names(old_inlined_val, combined_rename)
                            if _value_ast_canon(old_cmp_val) != _value_ast_canon(
                                new_inlined_val
                            ):
                                val_sem_changed = True
                                fn_names_with_key_drift.add(fn_name)
                                val_reason = (
                                    f"key '{name}' in '{fn_name}' value expression is not equivalent"
                                )
                                break
                            for rk, rv in combined_rename.items():
                                if rk in py_surface_rename and py_surface_rename[rk] != rv:
                                    py_surface_rename_conflict = True
                                else:
                                    py_surface_rename[rk] = rv
                        if not val_sem_changed and not checked_enclosing_fn:
                            raw_old_body = [
                                c.expandtabs(4) for _k, _ln, c in (hunk.get("old_side_code") or [])
                            ]
                            raw_new_body = [
                                c.expandtabs(4) for _k, _ln, c in (hunk.get("new_side_code") or [])
                            ]

                            def _leading_indented(lines: list[str]) -> list[str]:
                                out_l: list[str] = []
                                for ln in lines:
                                    if not ln.strip():
                                        out_l.append(ln)
                                        continue
                                    if (len(ln) - len(ln.lstrip(" "))) == 0:
                                        break
                                    out_l.append(ln)
                                return out_l

                            has_parsed_defs = bool(old_funcs_in_hunk or new_funcs_in_hunk)
                            old_part_lines = (
                                _leading_indented(raw_old_body) if has_parsed_defs else raw_old_body
                            )
                            new_part_lines = (
                                _leading_indented(raw_new_body) if has_parsed_defs else raw_new_body
                            )
                            nb_old = [ln for ln in old_part_lines if ln.strip()]
                            nb_new = [ln for ln in new_part_lines if ln.strip()]
                            has_indented_partial = bool(
                                (nb_old and min(len(ln) - len(ln.lstrip(" ")) for ln in nb_old) > 0)
                                or (nb_new and min(len(ln) - len(ln.lstrip(" ")) for ln in nb_new) > 0)
                            )
                            if has_indented_partial:
                                def _parse_partial_fn(lines: list[str]) -> ast.FunctionDef | None:
                                    nb = [ln for ln in lines if ln.strip()]
                                    if not nb:
                                        return None
                                    min_ind = min(len(ln) - len(ln.lstrip(" ")) for ln in nb)
                                    if min_ind <= 0:
                                        return None
                                    ded = "\n".join(
                                        ln[min_ind:] if ln.strip() else "" for ln in lines
                                    )
                                    try:
                                        syn_tree = ast.parse(
                                            "def _anon():\n" + textwrap.indent(ded, "    ") + "\n"
                                        )
                                    except SyntaxError:
                                        return None
                                    if len(syn_tree.body) == 1 and isinstance(
                                        syn_tree.body[0], ast.FunctionDef
                                    ):
                                        return syn_tree.body[0]
                                    return None

                                syn_old_fn = _parse_partial_fn(old_part_lines)
                                syn_new_fn = _parse_partial_fn(new_part_lines)
                                if syn_old_fn is None or syn_new_fn is None:
                                    val_sem_changed = True
                                    val_reason = (
                                        f"key '{name}' is in unparseable partial Python body"
                                    )
                                elif (
                                    not _is_in_provable_return_subset(syn_old_fn)
                                    or not _is_in_provable_return_subset(syn_new_fn)
                                    or _fn_references_dynamic_builtins(syn_old_fn)
                                    or _fn_references_dynamic_builtins(syn_new_fn)
                                    or file_py_mod_bindings["has_dynamic_reflection"]
                                    or file_py_mod_bindings["has_star_import"]
                                    or file_py_mod_bindings["has_unparseable_import"]
                                ):
                                    val_sem_changed = True
                                    val_reason = (
                                        f"key '{name}' is in partial body outside provable return subset"
                                    )
                                else:
                                    # Def-less partial hunk: require provably pure value expr without unverified free vars
                                    syn_old_val = _resolve_and_verify_pure_fn_key_value(
                                        syn_old_fn, name, file_py_shadowed_mod
                                    )
                                    syn_new_val = _resolve_and_verify_pure_fn_key_value(
                                        syn_new_fn, name, file_py_shadowed_mod
                                    )
                                    if syn_old_val is None or syn_new_val is None:
                                        val_sem_changed = True
                                        val_reason = (
                                            f"key '{name}' in def-less partial body is not provably pure "
                                            f"without enclosing function signature"
                                        )
                                    else:
                                        syn_old_cmp = _rename_ast_names(
                                            syn_old_val, rename_map if is_local_rename else {}
                                        )
                                        if ast.dump(syn_old_cmp, include_attributes=False) != ast.dump(
                                            syn_new_val, include_attributes=False
                                        ):
                                            val_sem_changed = True
                                            val_reason = (
                                                f"key '{name}' in partial body value expression is not equivalent"
                                            )
                            else:
                                # Module-level Python dict/key construct: reject control-flow, syntax errors, or impure calls
                                for mod_lines in (raw_old_body, raw_new_body):
                                    mod_txt = "\n".join(mod_lines)
                                    if not mod_txt.strip():
                                        continue
                                    try:
                                        m_tree = ast.parse(mod_txt)
                                    except SyntaxError:
                                        val_sem_changed = True
                                        val_reason = (
                                            f"key '{name}' is in unparseable Python block"
                                        )
                                        break
                                    for sub in ast.walk(m_tree):
                                        if isinstance(sub, (ast.If, ast.IfExp, ast.Raise, ast.Assert)):
                                            val_sem_changed = True
                                            val_reason = (
                                                f"key '{name}' is in module block with control-flow/branch logic"
                                            )
                                            break
                                    if val_sem_changed:
                                        break
                                    if not _expr_has_only_pure_calls(m_tree, file_py_shadowed_mod):
                                        val_sem_changed = True
                                        val_reason = (
                                            f"key '{name}' module block calls non-builtin or shadowed callable"
                                        )
                                        break

                    if not val_sem_changed and (old_vals or new_vals):
                        eff_surface_rename = (
                            py_surface_rename
                            if (
                                claimed_is_py
                                and checked_enclosing_fn
                                and not py_surface_rename_conflict
                            )
                            else (rename_map if is_local_rename else {})
                        )
                        if len(old_vals) != len(new_vals) or not all(
                            _expr_equivalent_under_rename(
                                ov, nv, eff_surface_rename, claimed_is_c
                            )
                            for ov, nv in zip(old_vals, new_vals)
                        ):
                            val_sem_changed = True
                            val_reason = f"key '{name}' value expression changed"
                        elif not is_local_rename and tainted_vars:
                            hit_vars: set[str] = set()
                            for nv in new_vals:
                                nv_toks = _tokenize_code_line(nv, claimed_is_c)
                                if nv_toks:
                                    for tk, tv in nv_toks:
                                        if tk == "IDENT" and tv in tainted_vars:
                                            hit_vars.add(tv)
                            if hit_vars:
                                val_sem_changed = True
                                val_reason = (
                                    f"key '{name}' depends on modified variable(s) "
                                    f"{sorted(hit_vars)}"
                                )
                    if not val_sem_changed and not claimed_is_py:
                        if _has_non_py_control_flow_change(hunk, is_c=False):
                            val_sem_changed = True
                            val_reason = (
                                f"key '{name}' is in hunk with modified control-flow/branch logic"
                            )
                    if val_sem_changed:
                        if claimed_is_py:
                            for e_fn, e_items in hunk_old_py_funcs.items():
                                if any(_ast_has_dict_key(ei["node"], name) for ei in e_items):
                                    fn_names_with_key_drift.add(e_fn)
                            for e_fn, e_items in hunk_new_py_funcs.items():
                                if any(_ast_has_dict_key(ei["node"], name) for ei in e_items):
                                    fn_names_with_key_drift.add(e_fn)
                        h_value_changed.append({
                            "symbol": name,
                            "kind": kind_label,
                            "text": val_reason,
                        })
                        continue

                if not is_touched:
                    if in_old and in_new:
                        h_untouched.append({
                            "symbol": name,
                            "kind": kind_label,
                            "text": f"{kind_label} '{name}'",
                        })
                    continue
                if in_old and not in_new:
                    if claimed_is_py and bucket == "keys":
                        proof_detail = {}
                        proof_status = _prove_python_helper_return_contract_preserved(
                            hunk,
                            patch_hunk_pool,
                            name,
                            rename_map if is_local_rename else {},
                            mutated_vars,
                            tainted_vars,
                            import_aliases=import_aliases,
                            detail_out=proof_detail,
                        )
                        if proof_status == "preserved" and not hunk_sig_broken:
                            helper_fn = proof_detail.get("helper_fn") or ""
                            other_file = proof_detail.get("helper_file") or claimed_file
                            other_hunk = proof_detail.get("helper_hunk")
                            h_preserved.append({
                                "symbol": name,
                                "kind": kind_label,
                                "related_symbols": [helper_fn] if helper_fn else [],
                                "text": (
                                    f"{kind_label} '{name}' (delegated to helper '{helper_fn}')"
                                    if helper_fn
                                    else f"{kind_label} '{name}'"
                                ),
                            })
                            if isinstance(other_hunk, dict) and id(other_hunk) != id(hunk):
                                span_ref = f"diff:{other_file}:{other_hunk['header']}"
                                if span_ref not in h_extra_spans:
                                    h_extra_spans.append(span_ref)
                        elif proof_status == "not_migrated":
                            h_breaking.append({
                                "symbol": name,
                                "kind": kind_label,
                                "text": f"removed {kind_label} '{name}'",
                            })
                        else:
                            cand_file = proof_detail.get("candidate_file") or claimed_file
                            cand_hunk = proof_detail.get("candidate_hunk")
                            reason = (
                                proof_detail.get("reason")
                                or "without proven helper return-value preservation"
                            )
                            loc_desc = (
                                f"{cand_file} ({cand_hunk['header']})"
                                if isinstance(cand_hunk, dict)
                                else claimed_file
                            )
                            h_ambiguous.append({
                                "symbol": name,
                                "kind": kind_label,
                                "text": f"{kind_label} '{name}' moved to {loc_desc} ({reason})",
                            })
                            for e_fn, e_items in hunk_old_py_funcs.items():
                                if any(_ast_has_dict_key(ei["node"], name) for ei in e_items):
                                    fn_names_with_key_drift.add(e_fn)
                            if isinstance(cand_hunk, dict) and id(cand_hunk) != id(hunk):
                                span_ref = f"diff:{cand_file}:{cand_hunk['header']}"
                                if span_ref not in h_extra_spans:
                                    h_extra_spans.append(span_ref)
                    else:
                        # Non-Python (C/CLI) hunks: never reject without local proof; keep ambiguous -> insufficient
                        migrated_match: tuple[str, dict[str, Any]] | None = None
                        for other_rec in patch_hunk_pool:
                            other_hunk = other_rec["hunk"]
                            if id(other_hunk) == id(hunk):
                                continue
                            other_file = other_rec["file"]
                            other_old_c = other_rec["old_c"]
                            other_new_c = other_rec["new_c"]
                            if name not in other_new_c[bucket]:
                                continue
                            other_emitters = other_rec["emitters"]
                            any_helper_emits = any(
                                name in em.get(bucket, set()) for em in other_emitters.values()
                            )
                            if migrated_match is None and (
                                any_helper_emits
                                or name not in other_old_c[bucket]
                                or other_new_c[bucket].get(name, False)
                            ):
                                migrated_match = (other_file, other_hunk)
                                break

                        if migrated_match is not None:
                            other_file, other_hunk = migrated_match
                            h_ambiguous.append({
                                "symbol": name,
                                "kind": kind_label,
                                "text": (
                                    f"{kind_label} '{name}' moved to {other_file} "
                                    f"({other_hunk['header']}) without local return-value proof"
                                ),
                            })
                            span_ref = f"diff:{other_file}:{other_hunk['header']}"
                            if span_ref not in h_extra_spans:
                                h_extra_spans.append(span_ref)
                        else:
                            h_breaking.append({
                                "symbol": name,
                                "kind": kind_label,
                                "text": f"removed {kind_label} '{name}'",
                            })
                elif in_old and in_new:
                    h_preserved.append({
                        "symbol": name,
                        "kind": kind_label,
                        "text": f"{kind_label} '{name}'",
                    })
                elif in_new and not in_old:
                    h_additive.append({
                        "symbol": name,
                        "kind": kind_label,
                        "text": f"{kind_label} '{name}'",
                    })

        if fn_names_with_key_drift:
            kept_preserved: list[dict[str, Any]] = []
            for item in h_preserved:
                if item.get("kind") == "function" and item.get("symbol") in fn_names_with_key_drift:
                    h_value_changed.append({
                        "symbol": item["symbol"],
                        "kind": "function",
                        "related_symbols": list(item.get("related_symbols") or []),
                        "text": f"function '{item['symbol']}' return dict key value semantics changed",
                    })
                else:
                    kept_preserved.append(item)
            h_preserved = kept_preserved
            h_additive = [
                item
                for item in h_additive
                if not (
                    item.get("kind") in ("optional_param", "vararg_param")
                    and any(rs in fn_names_with_key_drift for rs in (item.get("related_symbols") or []))
                )
            ]

        # 3b. Python __all__ exports & C EXPORT_SYMBOL (set semantics)
        for kind_label, bucket in (
            ("export", "py_exports"),
            ("export_symbol", "c_exports"),
        ):
            old_map = old_c[bucket]
            new_map = new_c[bucket]
            for name in sorted(set(old_map) | set(new_map)):
                in_old = name in old_map
                in_new = name in new_map
                if not (old_map.get(name, False) or new_map.get(name, False)):
                    if in_old and in_new:
                        h_untouched.append({
                            "symbol": name,
                            "kind": kind_label,
                            "text": f"{kind_label} '{name}'",
                        })
                    continue
                if in_old and not in_new:
                    h_breaking.append({
                        "symbol": name,
                        "kind": kind_label,
                        "text": f"removed {kind_label} '{name}'",
                    })
                elif in_old and in_new:
                    h_preserved.append({
                        "symbol": name,
                        "kind": kind_label,
                        "text": f"{kind_label} '{name}'",
                    })
                elif in_new and not in_old:
                    h_additive.append({
                        "symbol": name,
                        "kind": kind_label,
                        "text": f"{kind_label} '{name}'",
                    })

        # 3c. C macros, C enums, and Python column-0 public constants (value-aware semantics)
        for kind_label, bucket, val_key in (
            ("macro", "c_macros", "body"),
            ("enum", "c_enums", "val"),
            ("constant", "py_consts", "val"),
        ):
            old_map = old_c[bucket]
            new_map = new_c[bucket]
            for name in sorted(set(old_map) | set(new_map)):
                old_item = old_map.get(name)
                new_item = new_map.get(name)
                if not ((old_item and old_item["touched"]) or (new_item and new_item["touched"])):
                    if old_item and new_item and old_item[val_key] == new_item[val_key]:
                        h_untouched.append({
                            "symbol": name,
                            "kind": kind_label,
                            "text": f"{kind_label} '{name}'",
                        })
                    continue
                if old_item and not new_item:
                    h_breaking.append({
                        "symbol": name,
                        "kind": kind_label,
                        "text": f"removed {kind_label} '{name}'",
                    })
                elif new_item and not old_item:
                    h_additive.append({
                        "symbol": name,
                        "kind": kind_label,
                        "text": f"{kind_label} '{name}'",
                    })
                elif old_item and new_item:
                    if old_item[val_key] != new_item[val_key]:
                        h_breaking.append({
                            "symbol": name,
                            "kind": kind_label,
                            "text": (
                                f"changed {kind_label} '{name}' "
                                f"({old_item[val_key]} -> {new_item[val_key]})"
                            ),
                        })
                    else:
                        h_preserved.append({
                            "symbol": name,
                            "kind": kind_label,
                            "text": f"{kind_label} '{name}'",
                        })

        # 4. C / C++ struct / union fields
        for fname in sorted(set(old_c["c_fields"]) | set(new_c["c_fields"])):
            old_f = old_c["c_fields"].get(fname)
            new_f = new_c["c_fields"].get(fname)
            if not ((old_f and old_f["touched"]) or (new_f and new_f["touched"])):
                if old_f and new_f and old_f["type"] == new_f["type"]:
                    h_untouched.append({
                        "symbol": fname,
                        "kind": "struct_field",
                        "text": f"struct field '{fname}'",
                    })
                continue
            if old_f and not new_f:
                h_breaking.append({
                    "symbol": fname,
                    "kind": "struct_field",
                    "text": f"removed struct field '{fname}'",
                })
            elif new_f and not old_f:
                h_additive.append({
                    "symbol": fname,
                    "kind": "struct_field",
                    "text": f"struct field '{fname}'",
                })
            elif old_f and new_f:
                if old_f["type"] != new_f["type"]:
                    h_breaking.append({
                        "symbol": fname,
                        "kind": "struct_field",
                        "text": (
                            f"changed struct field '{fname}' type "
                            f"({old_f['type']} -> {new_f['type']})"
                        ),
                    })
                else:
                    h_preserved.append({
                        "symbol": fname,
                        "kind": "struct_field",
                        "text": f"struct field '{fname}'",
                    })

        # 5. Whole-hunk safety check (requires zero breaking/ambiguous/value-changed & no opaque edits)
        is_additive_imports_only = bool(
            not hunk["removed_code"]
            and hunk["added_code"]
            and all(_ADDITIVE_IMPORT_RE.match(line) for line in hunk["added_code"])
        )
        has_non_equiv_var_mutation = bool(
            not is_local_rename and hunk["removed_code"] and mutated_vars
        )
        hunk_has_opaque_body, hunk_has_const_mod = _hunk_has_opaque_body_or_const_edit(
            hunk,
            claimed_file,
            old_c,
            new_c,
            is_local_rename=is_local_rename,
            mutated_vars=mutated_vars,
            h_breaking=h_breaking,
            h_preserved=h_preserved,
            h_additive=h_additive,
            h_value_changed=h_value_changed,
            h_ambiguous=h_ambiguous,
            file_py_shadowed_mod=file_py_shadowed_mod,
        )
        hunk_safe = bool(
            not h_breaking
            and not h_ambiguous
            and not h_value_changed
            and not hunk_has_opaque_body
            and not hunk_has_const_mod
            and (
                is_local_rename
                or (
                    not has_non_equiv_var_mutation
                    and (h_preserved or h_additive or is_additive_imports_only)
                )
            )
        )
        if not hunk_safe:
            all_file_hunks_safe = False

        if is_matched:
            if hunk_has_opaque_body or hunk_has_const_mod:
                matched_hunks_have_opaque_or_const = True
            old_side_code_all.extend(code for _, _, code in hunk["old_side_code"] if code.strip())
            removed_code_all.extend(hunk["removed_code"])
            added_code_all.extend(hunk["added_code"])
            breaking.extend(h_breaking)
            ambiguous_migrated.extend(h_ambiguous)
            value_changed.extend(h_value_changed)
            preserved.extend(h_preserved)
            additive.extend(h_additive)
            untouched_preserved.extend(h_untouched)
            for sp in h_extra_spans:
                if sp not in extra_checked_spans:
                    extra_checked_spans.append(sp)
            if is_local_rename:
                matched_local_rename_syms.update(rename_syms)
        else:
            if hunk_has_opaque_body or hunk_has_const_mod:
                other_patch_hunks_opaque_or_const = True

    # Check other files' hunks in patch_hunk_pool for opaque function-body or constant modifications
    if not other_patch_hunks_opaque_or_const:
        other_file_hunks_map: dict[str, list[dict[str, Any]]] = {}
        for orec in patch_hunk_pool:
            if orec["file"] != claimed_file:
                other_file_hunks_map.setdefault(orec["file"], []).append(orec["hunk"])
        other_file_shadowed_cache: dict[str, set[str]] = {}
        for ofp, ohlist in other_file_hunks_map.items():
            if _file_ext(ofp) in {".py", ".pyi"}:
                other_file_shadowed_cache[ofp] = (
                    _collect_module_shadowed_names(
                        _analyze_py_file_module_bindings(ohlist, side_key="new_side_code")
                    )
                    | _collect_module_shadowed_names(
                        _analyze_py_file_module_bindings(ohlist, side_key="old_side_code")
                    )
                )
            else:
                other_file_shadowed_cache[ofp] = set()
        for orec in patch_hunk_pool:
            ofp = orec["file"]
            if ofp == claimed_file:
                continue
            oh = orec["hunk"]
            o_old_c = orec["old_c"]
            o_new_c = orec["new_c"]
            o_is_loc_ren, _ = _analyze_pure_local_rename_hunk(oh, ofp, o_old_c, o_new_c)
            if o_is_loc_ren:
                o_mut: set[str] = set()
            else:
                o_mut, _ = _extract_hunk_tainted_vars(oh, ofp)
            o_has_contract_touch = bool(
                any(
                    v.get("touched") if isinstance(v, dict) else bool(v)
                    for b in ("keys", "flags", "py_exports", "c_exports", "py_funcs", "c_funcs", "c_fields", "c_enums", "c_macros", "py_consts")
                    for side_c in (o_old_c, o_new_c)
                    for v in side_c[b].values()
                )
            )
            o_placeholder = [{"symbol": "_"}] if o_has_contract_touch else []
            o_opaque, o_const = _hunk_has_opaque_body_or_const_edit(
                oh,
                ofp,
                o_old_c,
                o_new_c,
                is_local_rename=o_is_loc_ren,
                mutated_vars=o_mut,
                h_breaking=o_placeholder,
                h_preserved=[],
                h_additive=[],
                h_value_changed=[],
                h_ambiguous=[],
                file_py_shadowed_mod=other_file_shadowed_cache.get(ofp, set()),
            )
            if o_opaque or o_const:
                other_patch_hunks_opaque_or_const = True
                break

    def _matches_target(item: dict[str, Any], target_set: set[str]) -> bool:
        if item["symbol"] in target_set:
            return True
        return any(sym in target_set for sym in item.get("related_symbols", ()))

    hunk_spans = _format_hunk_spans(matched_hunks)
    checked = [f"diff:{claimed_file}:{hunk_spans}"]
    for sp in extra_checked_spans:
        if sp not in checked:
            checked.append(sp)

    if claimed_targets:
        target_set = set(claimed_targets)
        matched_breaking: list[dict[str, Any]] = [
            b for b in breaking if _matches_target(b, target_set)
        ]

        if matched_breaking:
            texts = [b["text"] for b in matched_breaking]
            checked.append(f"breaking_changes:{'; '.join(texts)}")
            rationale = (
                f"Confirmed incompatible interface change for claimed target(s) in "
                f"{claimed_file} ({hunk_spans}): {'; '.join(texts)}."
            )
            return "support", checked, [], rationale

        matched_ambiguous: list[dict[str, Any]] = [
            a for a in ambiguous_migrated if _matches_target(a, target_set)
        ]
        if matched_ambiguous:
            texts = [a["text"] for a in matched_ambiguous]
            checked.append(f"ambiguous_migrations:{'; '.join(texts)}")
            missing = ["cross_hunk_callgraph_or_full_source_context"]
            rationale = (
                f"Claimed target(s) in {claimed_file} ({hunk_spans}) moved across hunks/files "
                f"without visible direct helper call wiring: {'; '.join(texts)}; "
                f"missing: {', '.join(missing)}."
            )
            return "insufficient", checked, missing, rationale

        matched_value_changed: list[dict[str, Any]] = [
            vc for vc in value_changed if _matches_target(vc, target_set)
        ]
        if matched_value_changed:
            texts = [vc["text"] for vc in matched_value_changed]
            checked.append(f"value_changed_contracts:{'; '.join(texts)}")
            missing = ["full_source_context_at_commit", "interface_contract_or_caller_evidence"]
            rationale = (
                f"Claimed target(s) in {claimed_file} ({hunk_spans}) retained contract name(s) "
                f"but underwent non-equivalent value/expression changes ({'; '.join(texts)}) "
                f"that require caller or semantic verification; missing: {', '.join(missing)}."
            )
            return "insufficient", checked, missing, rationale

        matched_preserved: list[dict[str, Any]] = [
            p for p in preserved if _matches_target(p, target_set)
        ]
        matched_preserved_syms = {p["symbol"] for p in matched_preserved}
        for p in untouched_preserved:
            if _matches_target(p, target_set) and p["symbol"] not in matched_preserved_syms:
                matched_preserved.append(p)
                matched_preserved_syms.add(p["symbol"])

        if matched_preserved:
            texts = [p["text"] for p in matched_preserved]
            checked.append(f"preserved_contracts:{'; '.join(texts)}")
            unrelated_note = (
                " Unrelated changes in the same hunk do not support the claim."
                if breaking
                else ""
            )
            rationale = (
                f"Claimed target(s) preserved in {claimed_file} ({hunk_spans}): "
                f"{'; '.join(texts)}.{unrelated_note}"
            )
            return "reject", checked, [], rationale

        matched_local_renames = [
            tok for tok in claimed_targets if tok in matched_local_rename_syms
        ]
        if (
            not breaking
            and not ambiguous_migrated
            and not value_changed
            and all_file_hunks_safe
            and matched_local_renames
        ):
            pres_texts = [p["text"] for p in preserved + untouched_preserved]
            checked.append(f"pure_local_renames:{', '.join(matched_local_renames)}")
            if pres_texts:
                checked.append(f"preserved_contracts:{'; '.join(pres_texts)}")
            pres_clause = (
                f" while public output contracts are preserved ({', '.join(pres_texts)})"
                if pres_texts
                else " while all public interface contracts are preserved"
            )
            rationale = (
                f"Only local variable name(s) changed ({', '.join(matched_local_renames)}) "
                f"in {claimed_file} ({hunk_spans}){pres_clause}."
            )
            return "reject", checked, [], rationale

        any_in_old = any(
            _token_in_code(tok, old_side_code_all) or _token_in_code(tok, removed_code_all)
            for tok in claimed_targets
        )
        any_in_added = any(
            _token_in_code(tok, added_code_all) for tok in claimed_targets
        )
        can_reject_absent = (
            line_in_matched_hunk
            and not value_changed
            and not ambiguous_migrated
            and not matched_hunks_have_opaque_or_const
            and not other_patch_hunks_opaque_or_const
        )
        if (
            can_reject_absent
            and not any_in_old
            and (not any_in_added or (not value_changed and all_file_hunks_safe))
        ):
            checked.append(f"claimed_targets_absent:{', '.join(claimed_targets)}")
            unrelated_note = (
                " Unrelated changes in the same hunk do not support the claim."
                if breaking
                else ""
            )
            rationale = (
                f"Claimed target symbol(s) ({', '.join(claimed_targets)}) were not removed "
                f"or altered in matched hunk(s) of {claimed_file} ({hunk_spans}).{unrelated_note}"
            )
            return "reject", checked, [], rationale

        if (
            line_in_matched_hunk
            and not breaking
            and not ambiguous_migrated
            and not value_changed
            and not matched_hunks_have_opaque_or_const
            and not other_patch_hunks_opaque_or_const
            and all_file_hunks_safe
            and (preserved or additive or matched_local_rename_syms)
        ):
            pres_texts = [p["text"] for p in preserved]
            add_texts = [a["text"] for a in additive]
            if pres_texts:
                checked.append(f"preserved_contracts:{'; '.join(pres_texts)}")
            if add_texts:
                checked.append(f"additive_contracts:{'; '.join(add_texts)}")
            if matched_local_rename_syms and not pres_texts and not add_texts:
                checked.append(
                    f"pure_local_renames:{', '.join(sorted(matched_local_rename_syms))}"
                )
            parts: list[str] = []
            if pres_texts:
                parts.append(f"preserved {', '.join(pres_texts)}")
            if add_texts:
                parts.append(f"strictly additive {', '.join(add_texts)}")
            if not parts and matched_local_rename_syms:
                parts.append(
                    f"pure local variable rename ({', '.join(sorted(matched_local_rename_syms))})"
                )
            rationale = (
                f"Backward-compatible change in {claimed_file} ({hunk_spans}): "
                f"{'; '.join(parts)}."
            )
            return "reject", checked, [], rationale
    else:
        if breaking:
            missing = ["specific_claimed_interface_symbol"]
            rationale = (
                f"Finding on {claimed_file} ({hunk_spans}) does not name a specific claimed "
                f"interface symbol; refusing to endorse vague compatibility claim without "
                f"targeted symbol binding; missing: {', '.join(missing)}."
            )
            return "insufficient", checked, missing, rationale

        if ambiguous_migrated:
            texts = [a["text"] for a in ambiguous_migrated]
            checked.append(f"ambiguous_migrations:{'; '.join(texts)}")
            missing = ["cross_hunk_callgraph_or_full_source_context"]
            rationale = (
                f"Contract symbol(s) in {claimed_file} ({hunk_spans}) moved across hunks/files "
                f"without visible direct helper call wiring: {'; '.join(texts)}; "
                f"missing: {', '.join(missing)}."
            )
            return "insufficient", checked, missing, rationale

        if value_changed:
            texts = [vc["text"] for vc in value_changed]
            checked.append(f"value_changed_contracts:{'; '.join(texts)}")
            missing = ["full_source_context_at_commit", "interface_contract_or_caller_evidence"]
            rationale = (
                f"Contract field(s) in {claimed_file} ({hunk_spans}) underwent non-equivalent "
                f"value/expression changes ({'; '.join(texts)}); missing: {', '.join(missing)}."
            )
            return "insufficient", checked, missing, rationale

        if (
            line_in_matched_hunk
            and not matched_hunks_have_opaque_or_const
            and not other_patch_hunks_opaque_or_const
            and all_file_hunks_safe
            and (preserved or additive or matched_local_rename_syms)
        ):
            pres_texts = [p["text"] for p in preserved]
            add_texts = [a["text"] for a in additive]
            if pres_texts:
                checked.append(f"preserved_contracts:{'; '.join(pres_texts)}")
            if add_texts:
                checked.append(f"additive_contracts:{'; '.join(add_texts)}")
            if matched_local_rename_syms and not pres_texts and not add_texts:
                checked.append(
                    f"pure_local_renames:{', '.join(sorted(matched_local_rename_syms))}"
                )
            parts = []
            if pres_texts:
                parts.append(f"preserved {', '.join(pres_texts)}")
            if add_texts:
                parts.append(f"strictly additive {', '.join(add_texts)}")
            if not parts and matched_local_rename_syms:
                parts.append(
                    f"pure local variable rename ({', '.join(sorted(matched_local_rename_syms))})"
                )
            rationale = (
                f"Backward-compatible change in {claimed_file} ({hunk_spans}): "
                f"{'; '.join(parts)}."
            )
            return "reject", checked, [], rationale

    missing = ["full_source_context_at_commit", "interface_contract_or_caller_evidence"]
    rationale = (
        f"Patch hunks in {claimed_file} ({hunk_spans}) contain opaque logic changes "
        f"without extracted public interface removals or preservation proof; "
        f"missing: {', '.join(missing)}."
    )
    return "insufficient", checked, missing, rationale


def _select_matched_hunks(
    effective_hunks: list[dict[str, Any]],
    claimed_line: int,
    evidence_tokens: list[str],
) -> list[dict[str, Any]]:
    line_matches: list[dict[str, Any]] = []
    if claimed_line > 0:
        for h in effective_hunks:
            if (h["old_start"] <= claimed_line <= h["old_end"]) or (
                h["new_start"] <= claimed_line <= h["new_end"]
            ):
                line_matches.append(h)

    token_matches: list[dict[str, Any]] = []
    if evidence_tokens:
        for h in effective_hunks:
            all_lines = (
                [t for _, t in h["removed"]]
                + [t for _, t in h["added"]]
                + [t for _, _, t in h["context"]]
            )
            if any(_token_in_code(tok, all_lines) for tok in evidence_tokens):
                token_matches.append(h)

    if line_matches and token_matches:
        both = [h for h in line_matches if h in token_matches]
        if both:
            return both
        return line_matches
    if line_matches:
        return line_matches
    if token_matches:
        return token_matches
    return effective_hunks


def _adjudicate_from_valid_patch(
    parsed_diff: dict[str, dict[str, Any]],
    sorted_files: list[str],
    patch_sha: str,
    fid: str,
    claimed_file: str,
    claimed_line: int,
    category: str,
    claimed_targets: list[str],
) -> tuple[str, list[str], list[str], str]:
    file_diff = _lookup_file_diff(parsed_diff, claimed_file)
    if file_diff is None:
        return (
            "reject",
            [f"diff_files:{sorted_files}"],
            [],
            (
                f"Claimed file {claimed_file!r} is absent from patch {patch_sha[:12]} "
                f"(modified files: {sorted_files})."
            ),
        )
    all_hunks = file_diff["hunks"]
    effective_hunks = [h for h in all_hunks if h["has_effective_code_change"]]
    if not effective_hunks:
        hunk_spans = _format_hunk_spans(all_hunks)
        if category in _DOC_ONLY_CATEGORIES:
            return (
                "insufficient",
                [f"diff:{claimed_file}:{hunk_spans}"],
                ["documentation_contract_context"],
                (
                    f"Documentation finding on {claimed_file} ({hunk_spans}) "
                    f"requires external documentation policy context."
                ),
            )
        return (
            "reject",
            [
                f"diff:{claimed_file}:{hunk_spans}",
                "effective_code_diff:empty",
            ],
            [],
            (
                f"All hunks in {claimed_file} ({hunk_spans}) modify only comments "
                f"or whitespace with zero effective code change."
            ),
        )
    matched_hunks = _select_matched_hunks(
        effective_hunks, claimed_line, claimed_targets
    )
    line_in_matched_hunk = (
        claimed_line <= 0
        or any(
            (h["old_start"] <= claimed_line <= h["old_end"])
            or (h["new_start"] <= claimed_line <= h["new_end"])
            for h in matched_hunks
        )
    )
    if _is_compatibility_category(category):
        return _analyze_compatibility_hunks(
            claimed_file,
            matched_hunks,
            claimed_targets,
            all_file_hunks=effective_hunks,
            parsed_diff=parsed_diff,
            line_in_matched_hunk=line_in_matched_hunk,
        )
    hunk_spans = _format_hunk_spans(matched_hunks)
    missing_materials = [
        "full_source_context_at_commit",
        "runtime_or_callgraph_evidence",
    ]
    return (
        "insufficient",
        [f"diff:{claimed_file}:{hunk_spans}"],
        missing_materials,
        (
            f"Category {category or 'unspecified'!r} on {claimed_file} ({hunk_spans}) "
            f"cannot be adjudicated from patch hunks alone; "
            f"missing: {', '.join(missing_materials)}."
        ),
    )


def normalize_recheck_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Map prior review claims to findings, without manufacturing evidence or lines.

    A suspected scope supplies a relative path followed by an optional description.
    The description and statement are claims, not evidence about the current tree.
    """
    normalized = []
    ids: set[str] = set()
    for item in findings:
        entry = dict(item)
        if "claim_id" in item or "suspected_scope" in item:
            claim_id = item.get("claim_id", item.get("id"))
            if not isinstance(claim_id, str) or not claim_id.strip():
                raise ValueError("missing recheck claim id")
            claim_id = claim_id.strip()
            if "id" in item and item["id"] != claim_id:
                raise ValueError("conflicting recheck ids")
            entry["id"] = claim_id
            if "suspected_scope" in item:
                scope = item["suspected_scope"]
                if not isinstance(scope, str):
                    raise ValueError("invalid recheck scope")
                path = scope.partition(":")[0].strip().replace("\\", "/")
                if (not path or path.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", scope.strip())
                        or any(part in ("", ".", "..") for part in path.split("/"))
                        or any(ord(ch) < 32 for ch in path)):
                    raise ValueError("invalid recheck scope path")
                if "file" in item and _normalize_path(item["file"]) != _normalize_path(path):
                    raise ValueError("conflicting recheck files")
                entry.setdefault("file", path)
            if "statement" in item:
                entry.setdefault("summary", item["statement"])
        if "id" in entry:
            if entry["id"] in ids:
                raise ValueError("duplicate recheck id")
            ids.add(entry["id"])
        normalized.append(entry)
    return normalized


def run_recheck(
    *,
    change_id: str,
    source_commit: str,
    patch_text: str,
    findings: list[dict[str, Any]],
    reviewer_session_id: str,
    recheck_session_id: str | None = None,
    evidence_materials: dict[str, dict[str, Any]] | None = None,
    prior_recheck: dict[str, Any] | None = None,
    session_receipt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    patch_sha = compute_patch_digest(patch_text)
    reviewer_sid = reviewer_session_id.strip() if isinstance(reviewer_session_id, str) else ""
    recheck_sid = recheck_session_id.strip() if isinstance(recheck_session_id, str) else ""

    independent = False
    session_receipt_verified = False
    downgrade_reason: str | None = None

    if not reviewer_sid:
        downgrade_reason = "missing_reviewer_session_id"
    elif not recheck_sid:
        downgrade_reason = "missing_recheck_session_id"
    elif reviewer_sid == recheck_sid:
        downgrade_reason = "same_reviewer_and_recheck_session"
    elif session_receipt is None:
        downgrade_reason = "missing_session_receipt"
    elif not isinstance(session_receipt, dict):
        downgrade_reason = "invalid_session_receipt_type"
    else:
        read_mats = session_receipt.get("read_materials_sha256")
        mats_values_valid = (
            isinstance(read_mats, dict)
            and bool(read_mats)
            and all(
                isinstance(k, str)
                and bool(k.strip())
                and isinstance(v, str)
                and bool(_SHA256_HEX_RE.match(v))
                for k, v in read_mats.items()
            )
        )
        if mats_values_valid:
            if "candidate.patch" in read_mats:
                mats_ok = read_mats["candidate.patch"] == patch_sha
            else:
                mats_ok = patch_sha in read_mats.values()
        else:
            mats_ok = False

        if (
            session_receipt.get("recheck_session_id") == recheck_sid
            and session_receipt.get("excluded_reviewer_session_id") == reviewer_sid
            and session_receipt.get("bound_change_id") == change_id
            and session_receipt.get("source_commit") == source_commit
            and session_receipt.get("patch_sha256") == patch_sha
            and mats_ok
        ):
            session_receipt_verified = True
            independent = True
            downgrade_reason = None
        else:
            downgrade_reason = "session_receipt_verification_failed"

    execution_mode = "independent_recheck" if independent else "self_check"

    # Check if a prior recheck conclusion has become stale due to commit or patch change
    stale_prior_ids: list[str] = []
    if prior_recheck:
        prior_commit = prior_recheck.get("source_commit")
        prior_patch_sha = prior_recheck.get("patch_sha256")
        if prior_commit != source_commit or prior_patch_sha != patch_sha:
            for item in prior_recheck.get("verdicts") or []:
                stale_prior_ids.append(item.get("finding_id", "unknown"))

    parsed_diff, parse_errors = _parse_unified_diff(patch_text)
    patch_valid = len(parse_errors) == 0
    is_empty_patch = (
        not isinstance(patch_text, str)
        or not patch_text.strip()
        or parse_errors == ["empty_or_no_hunks_patch"]
    )
    sorted_files = sorted(parsed_diff.keys())
    materials = evidence_materials if isinstance(evidence_materials, dict) else {}
    has_source_commit = isinstance(source_commit, str) and bool(source_commit.strip())
    verdicts: list[dict[str, Any]] = []

    for idx, f in enumerate(normalize_recheck_findings(findings), start=1):
        fid = f.get("id") or f"FINDING-{idx:03d}"
        claimed_file = _normalize_path(f.get("file"))
        claimed_line = _coerce_line(f.get("line"))
        category = str(f.get("category") or "").strip().lower()
        claimed_targets = _extract_claimed_targets(f)
        has_file = bool(claimed_file)
        has_evidence = _has_finding_evidence(f)
        location = f"{claimed_file or 'unknown'}:{claimed_line}"

        checked_materials: list[str] = []
        missing_materials: list[str] = []
        rationale = ""
        material_malformed = False
        patch_blocked = False

        if not has_file:
            verdict = "insufficient"
            checked_materials = [f"patch:{patch_sha[:12]}"]
            missing_materials = ["finding_file_anchor"]
            rationale = f"Finding {fid} lacks a file anchor; cannot inspect patch {patch_sha[:12]}."
        elif not patch_valid:
            verdict = "insufficient"
            patch_blocked = True
            if is_empty_patch:
                checked_materials = [f"patch:{patch_sha[:12]}"]
                missing_materials = ["non_empty_unified_diff"]
                rationale = (
                    f"Patch {patch_sha[:12]} is empty or contains no unified diff hunks; "
                    f"cannot adjudicate {fid}."
                )
            else:
                checked_materials = [
                    f"patch:{patch_sha[:12]}",
                    f"patch_errors:{'; '.join(parse_errors)}",
                ]
                missing_materials = ["complete_untruncated_unified_diff"]
                rationale = (
                    f"Patch {patch_sha[:12]} failed unified diff integrity checks "
                    f"({'; '.join(parse_errors)}); cannot adjudicate {fid}."
                )
        elif fid in materials:
            mat = materials[fid]
            if not isinstance(mat, dict) or not mat:
                verdict = "insufficient"
                checked_materials = [f"evidence_material:{fid}"]
                missing_materials = ["decisive_verdict", "rationale"]
                rationale = f"Evidence material for {fid} is empty or malformed."
                material_malformed = True
            else:
                decisive = mat.get("decisive_verdict")
                raw_rat = mat.get("rationale")
                has_mat_rationale = isinstance(raw_rat, str) and bool(raw_rat.strip())
                mat_checked = _clean_str_list(mat.get("checked_materials"))
                mat_missing = _clean_str_list(mat.get("missing_materials"))

                if mat_missing:
                    if decisive in ("support", "reject"):
                        verdict = "insufficient"
                        checked_materials = mat_checked or [
                            f"evidence_material:{fid}",
                            f"anchor:{location}",
                        ]
                        missing_materials = mat_missing
                        rationale = (
                            f"Contradictory evidence material for {fid}: claims decisive "
                            f"{decisive!r} while reporting missing materials "
                            f"({', '.join(mat_missing)}); forced to insufficient."
                        )
                        material_malformed = True
                    elif decisive == "insufficient" and has_mat_rationale:
                        verdict = "insufficient"
                        rationale = raw_rat.strip()
                        checked_materials = mat_checked or [
                            f"evidence_material:{fid}",
                            f"anchor:{location}",
                        ]
                        missing_materials = mat_missing
                    else:
                        verdict = "insufficient"
                        missing_materials = list(mat_missing)
                        if decisive not in ("support", "reject", "insufficient"):
                            if "decisive_verdict" not in missing_materials:
                                missing_materials.append("decisive_verdict")
                        if not has_mat_rationale:
                            if "rationale" not in missing_materials:
                                missing_materials.append("rationale")
                        checked_materials = mat_checked or [f"evidence_material:{fid}"]
                        rationale = (
                            raw_rat.strip()
                            if has_mat_rationale
                            else f"Incomplete evidence material for {fid}; missing: {', '.join(missing_materials)}."
                        )
                        material_malformed = True
                elif decisive in ("support", "reject") and has_mat_rationale:
                    diff_verdict, diff_checked, _diff_missing, diff_rationale = (
                        _adjudicate_from_valid_patch(
                            parsed_diff,
                            sorted_files,
                            patch_sha,
                            fid,
                            claimed_file,
                            claimed_line,
                            category,
                            claimed_targets,
                        )
                    )
                    if diff_verdict in ("support", "reject") and diff_verdict != decisive:
                        verdict = "insufficient"
                        material_malformed = True
                        missing_materials = ["reconciled_patch_and_material_conflict"]
                        checked_materials = list(
                            dict.fromkeys(
                                (mat_checked or [f"evidence_material:{fid}", f"anchor:{location}"])
                                + diff_checked
                            )
                        )
                        rationale = (
                            f"Conflict between evidence material ({decisive!r}) and "
                            f"deterministic patch adjudication ({diff_verdict!r}) for {fid}: "
                            f"{diff_rationale}"
                        )
                    else:
                        verdict = decisive
                        rationale = raw_rat.strip()
                        checked_materials = mat_checked or [
                            f"evidence_material:{fid}",
                            f"anchor:{location}",
                            f"patch:{patch_sha[:12]}",
                        ]
                        missing_materials = []
                else:
                    verdict = "insufficient"
                    missing_materials = []
                    if decisive not in ("support", "reject", "insufficient"):
                        missing_materials.append("decisive_verdict")
                    if not has_mat_rationale:
                        missing_materials.append("rationale")
                    if decisive == "insufficient":
                        missing_materials.append("missing_materials")
                    checked_materials = mat_checked or [f"evidence_material:{fid}"]
                    rationale = (
                        raw_rat.strip()
                        if has_mat_rationale
                        else f"Incomplete evidence material for {fid}; missing: {', '.join(missing_materials)}."
                    )
                    material_malformed = True
        else:
            verdict, checked_materials, missing_materials, rationale = (
                _adjudicate_from_valid_patch(
                    parsed_diff,
                    sorted_files,
                    patch_sha,
                    fid,
                    claimed_file,
                    claimed_line,
                    category,
                    claimed_targets,
                )
            )

        final_missing = missing_materials if verdict == "insufficient" else []
        if verdict in ("support", "reject"):
            trail_ok = bool(checked_materials)
        else:
            trail_ok = bool(checked_materials) and bool(final_missing)

        evidence_complete = bool(
            has_source_commit
            and has_file
            and has_evidence
            and not material_malformed
            and not patch_blocked
            and bool(rationale.strip())
            and trail_ok
        )

        verdicts.append({
            "finding_id": fid,
            "verdict": verdict,
            "source_commit": source_commit,
            "patch_sha256": patch_sha,
            "evidence_location": location,
            "checked_materials": checked_materials,
            "missing_materials": final_missing,
            "rationale": rationale,
            "evidence_complete": evidence_complete,
        })

    result: dict[str, Any] = {
        "component": "ubbot-public-recheck",
        "component_version": COMPONENT_VERSION,
        "assessment_code": "W03",
        "standalone_entrypoint": False,
        "change_id": change_id,
        "source_commit": source_commit,
        "patch_sha256": patch_sha,
        "patch_valid": patch_valid,
        "patch_errors": parse_errors,
        "reviewer_session_id": reviewer_session_id,
        "recheck_session_id": recheck_session_id,
        "independent_session": independent,
        "session_receipt_verified": session_receipt_verified,
        "downgrade_reason": downgrade_reason,
        "execution_mode": execution_mode,
        "stale_prior_verdicts": stale_prior_ids,
        "prior_conclusions_invalidated": len(stale_prior_ids) > 0,
        "verdicts": verdicts,
    }
    if session_receipt_verified and isinstance(session_receipt, dict):
        result["session_receipt"] = dict(session_receipt)
    return result


def run_isolated_recheck_process(
    *,
    change_id: str,
    source_commit: str,
    patch_text: str,
    findings: list[dict[str, Any]],
    reviewer_session_id: str,
    recheck_session_id: str | None = None,
    evidence_materials: dict[str, dict[str, Any]] | None = None,
    prior_recheck: dict[str, Any] | None = None,
    timeout_seconds: int = 60,
    versioned_source_root: str | Path | None = None,
) -> dict[str, Any]:
    """Spawn W03. Optional source root holds existing_findings.json and revisions/{v1,v2}.

    Only the path crosses the process boundary. The worker reads the snapshots
    itself and verifies both revisions and their diff before using any evidence.
    """
    script_path = Path(__file__).resolve()
    with tempfile.TemporaryDirectory(prefix="w03-recheck-") as tmp_dir:
        work_dir = Path(tmp_dir)
        patch_path = work_dir / "candidate.patch"
        patch_path.write_bytes(patch_text.encode("utf-8"))

        evidence_file: str | None = None
        if evidence_materials is not None:
            evidence_file = "evidence_materials.json"
            (work_dir / evidence_file).write_bytes(
                json.dumps(
                    evidence_materials,
                    ensure_ascii=False,
                    sort_keys=True,
                ).encode("utf-8")
            )

        req_path = work_dir / "worker_request.json"
        resp_path = work_dir / "worker_response.json"
        req_payload = {
            "change_id": change_id,
            "source_commit": source_commit,
            "patch_file": "candidate.patch",
            "findings": findings,
            "reviewer_session_id": reviewer_session_id,
            "recheck_session_id": recheck_session_id,
            "evidence_materials_file": evidence_file,
            "versioned_source_root": (
                str(Path(versioned_source_root).absolute()) if versioned_source_root is not None else None
            ),
            "prior_recheck": prior_recheck,
        }
        req_path.write_bytes(
            json.dumps(req_payload, ensure_ascii=False).encode("utf-8")
        )

        env = dict(os.environ)
        env["W03_ISOLATED_WORKER"] = "1"
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(script_path),
                "--worker-request",
                str(req_path),
                "--worker-response",
                str(resp_path),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=timeout_seconds,
            check=False,
        )
        if proc.returncode != 0 or not resp_path.is_file():
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(
                f"w03 isolated worker failed (exit={proc.returncode}): {detail}"
            )
        report = json.loads(resp_path.read_text(encoding="utf-8"))
        if versioned_source_root is not None and report.get("source_bundle_verified"):
            if __package__:
                from .recheck_sources import verify_source_binding
            else:
                from recheck_sources import verify_source_binding
            if not (verify_source_binding(report)
                    and report["change_id"] == change_id
                    and report["source_commit"] == source_commit
                    and report["patch_sha256"] == compute_patch_digest(patch_text)
                    and report["reviewer_session_id"] == reviewer_session_id.strip()
                    and report["session_receipt"]["source_root"] == req_payload["versioned_source_root"]
                    and (recheck_session_id is None or report["recheck_session_id"] == recheck_session_id.strip())):
                raise RuntimeError("w03 worker returned an inconsistent source receipt")
        return report


def _run_worker_cli(request_path: Path, response_path: Path) -> int:
    req = json.loads(request_path.read_text(encoding="utf-8"))
    patch_file = (request_path.parent / req["patch_file"]).resolve()
    patch_bytes = patch_file.read_bytes()
    actual_patch_sha = hashlib.sha256(patch_bytes).hexdigest()
    patch_text = patch_bytes.decode("utf-8")

    read_materials_sha256: dict[str, str] = {"candidate.patch": actual_patch_sha}
    evidence_materials = None
    ev_name = req.get("evidence_materials_file")
    if isinstance(ev_name, str) and ev_name.strip():
        ev_file = (request_path.parent / ev_name).resolve()
        ev_bytes = ev_file.read_bytes()
        read_materials_sha256[ev_name] = hashlib.sha256(ev_bytes).hexdigest()
        evidence_materials = json.loads(ev_bytes.decode("utf-8"))

    reviewer_sid = req.get("reviewer_session_id")
    recheck_sid = req.get("recheck_session_id")
    if recheck_sid is None:
        rev_norm = reviewer_sid.strip() if isinstance(reviewer_sid, str) else ""
        recheck_sid = f"w03-worker-pid{os.getpid()}-{secrets.token_hex(6)}"
        while recheck_sid == rev_norm:
            recheck_sid = f"w03-worker-pid{os.getpid()}-{secrets.token_hex(6)}"

    receipt = {
        "worker_pid": os.getpid(),
        "recheck_session_id": recheck_sid.strip() if isinstance(recheck_sid, str) else recheck_sid,
        "bound_change_id": req["change_id"],
        "excluded_reviewer_session_id": (
            reviewer_sid.strip() if isinstance(reviewer_sid, str) else reviewer_sid
        ),
        "source_commit": req["source_commit"],
        "patch_sha256": actual_patch_sha,
        "read_materials_sha256": read_materials_sha256,
    }
    report = run_recheck(
        change_id=req["change_id"],
        source_commit=req["source_commit"],
        patch_text=patch_text,
        findings=req["findings"],
        reviewer_session_id=reviewer_sid,
        recheck_session_id=recheck_sid,
        evidence_materials=evidence_materials,
        prior_recheck=req.get("prior_recheck"),
        session_receipt=receipt,
    )
    if req.get("versioned_source_root") is not None:
        if __package__:
            from .recheck_sources import apply_versioned_sources
        else:
            from recheck_sources import apply_versioned_sources

        apply_versioned_sources(
            report, Path(req["versioned_source_root"]), patch_text,
            normalize_recheck_findings(req["findings"]), normalize_recheck_findings,
            evidence_materials is not None,
        )
    response_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="W03 isolated recheck worker (internal subprocess entrypoint)"
    )
    parser.add_argument("--worker-request", required=True)
    parser.add_argument("--worker-response", required=True)
    ns = parser.parse_args()
    raise SystemExit(
        _run_worker_cli(Path(ns.worker_request).resolve(), Path(ns.worker_response).resolve())
    )
