#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Unified Compile Verification Runner (P02 — merges ub-compile and kernel-verify).

Supports both `module` (incremental/full module build) and `rpm` (RPM packaging)
build modes, always producing structured verification step records and never
fabricating pass receipts when toolchain or build host is unavailable.

Also provides host-level C syntax validation (`validate_c_syntax`) and isolated
replayed Git tree syntax/cleanliness verification
(`validate_replayed_tree_syntax_and_cleanliness`) shared by W01 and W05 engines.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from engines.report_schema import make_step_record

# Keep the W01 host-check invocation and its receipt format in one place so
# the installed W02/W05 consumers can validate them without importing evals.
HOST_COMPILE_KIND = "host_c_syntax_and_tree_gate"
W01_COMPILE_CHECK_SCRIPT = (
    "import sys\n"
    "sys.path.insert(0, sys.argv[2])\n"
    "from evals.linkage_runner import _w01_compile_gate_main\n"
    "raise SystemExit(_w01_compile_gate_main(sys.argv[1]))\n"
)
_HOST_RESULT = re.compile(r"w01_host_c_syntax_verified tree=([0-9a-f]{40}) files=([1-9][0-9]*)")


def host_check_result(stdout: str) -> dict[str, str | int] | None:
    """Read the single successful report emitted by the host tree checker."""
    match = _HOST_RESULT.fullmatch(stdout.strip())
    if not match:
        return None
    return {"tree": match[1], "files": int(match[2])}


_C_KEYWORDS: frozenset[str] = frozenset({
    "auto", "break", "case", "char", "const", "continue", "default", "do",
    "double", "else", "enum", "extern", "float", "for", "goto", "if",
    "inline", "int", "long", "register", "restrict", "return", "short",
    "signed", "sizeof", "static", "struct", "switch", "typedef", "union",
    "unsigned", "void", "volatile", "while", "_Bool", "bool", "_Complex",
    "_Imaginary", "_Static_assert", "_Alignof", "__inline", "__inline__",
    "__attribute__", "__extension__", "__typeof__", "typeof", "__restrict",
    "__restrict__", "__volatile__", "asm", "__asm", "__asm__",
})

_C_TYPE_START_KWS: frozenset[str] = frozenset({
    "auto", "char", "const", "double", "enum", "extern", "float", "inline",
    "int", "long", "register", "restrict", "short", "signed", "static",
    "struct", "typedef", "union", "unsigned", "void", "volatile", "_Bool",
    "bool", "_Complex", "_Imaginary", "__inline", "__inline__", "__extension__",
    "__restrict", "__restrict__", "__volatile__", "__typeof__", "typeof",
})

_C_TYPE_QUAL_KWS: frozenset[str] = frozenset({
    "const", "volatile", "restrict", "__restrict", "__restrict__", "__volatile__",
})

_C_STORAGE_SPEC_KWS: frozenset[str] = frozenset({
    "auto", "extern", "inline", "register", "static", "typedef",
    "__inline", "__inline__", "__extension__",
})

_C_BUILTIN_TYPE_KWS: frozenset[str] = frozenset({
    "void", "char", "short", "int", "long", "float", "double",
    "signed", "unsigned", "_Bool", "bool", "_Complex", "_Imaginary",
})

_C_ARRAY_PARAM_QUAL_KWS: frozenset[str] = frozenset({
    "static", "const", "volatile", "restrict", "__restrict", "__restrict__", "__volatile__",
})

_C_KERNEL_QUAL_MACROS: frozenset[str] = frozenset({
    "__iomem", "__user", "__rcu", "__percpu", "__force", "__bitwise",
    "__nocast", "__safe", "__kernel", "__init", "__exit", "__maybe_unused",
    "__always_inline", "__packed", "__aligned", "__must_check", "__cold",
    "__hot", "__printf", "__scanf", "__noreturn", "__pure", "__const",
    "__deprecated", "__read_mostly", "__ro_after_init",
})

_C_UNARY_OPS: frozenset[str] = frozenset({"+", "-", "!", "~", "*", "&", "++", "--"})

_C_BINARY_OPS: frozenset[str] = frozenset({
    "*", "/", "%", "+", "-", "<<", ">>", "<", "<=", ">", ">=", "==", "!=",
    "&", "^", "|", "&&", "||", "=", "+=", "-=", "*=", "/=", "%=",
    "<<=", ">>=", "&=", "^=", "|=",
})

_C_MULTI_CHAR_OPS: tuple[str, ...] = (
    "...", "<<=", ">>=",
    "->", "++", "--", "<<", ">>", "<=", ">=", "==", "!=", "&&", "||",
    "+=", "-=", "*=", "/=", "%=", "&=", "^=", "|=", "##",
)

_C_SINGLE_CHAR_OPS: frozenset[str] = frozenset("{}()[];,.:?~!+-*/%<>&|^=")

_C_INT_SUFFIX_RE = re.compile(r"^(?:[uU](?:ll|LL|l|L)?|(?:ll|LL|l|L)[uU]?)$")
_C_FLOAT_SUFFIX_RE = re.compile(r"^(?:[fFlL]|df|dd|dl|DF|DD|DL)$")


class _CSyntaxError(Exception):
    """Internal syntax error raised by the C lexer/parser."""


def _tokenize_c(source: str, filename: str = "<input>") -> list[tuple[str, str, int]]:
    """Tokenize C source into (kind, value, line) tuples, raising _CSyntaxError on lex errors."""
    n = len(source)
    i = 0
    line = 1
    at_bol = True
    tokens: list[tuple[str, str, int]] = []

    def _skip_line_continuation(idx: int) -> tuple[int, int]:
        if idx < n and source[idx] == "\\":
            if idx + 1 < n and source[idx + 1] == "\n":
                return idx + 2, 1
            if idx + 2 < n and source[idx + 1] == "\r" and source[idx + 2] == "\n":
                return idx + 3, 1
        return idx, 0

    while i < n:
        nxt_i, added_lines = _skip_line_continuation(i)
        if added_lines:
            i = nxt_i
            line += added_lines
            continue

        ch = source[i]
        if ch in " \t\r\f\v":
            i += 1
            continue
        if ch == "\n":
            i += 1
            line += 1
            at_bol = True
            continue

        # Line comment
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            i += 2
            while i < n:
                nxt_i, added_lines = _skip_line_continuation(i)
                if added_lines:
                    i = nxt_i
                    line += added_lines
                    continue
                if source[i] == "\n":
                    break
                i += 1
            continue

        # Block comment
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            start_line = line
            i += 2
            closed = False
            while i + 1 < n:
                if source[i] == "*" and source[i + 1] == "/":
                    i += 2
                    closed = True
                    break
                if source[i] == "\n":
                    line += 1
                i += 1
            if not closed:
                raise _CSyntaxError(f"{filename}:{start_line}: unclosed block comment")
            continue

        # Preprocessor directive at logical start of line
        if ch == "#" and at_bol:
            i += 1
            while i < n:
                nxt_i, added_lines = _skip_line_continuation(i)
                if added_lines:
                    i = nxt_i
                    line += added_lines
                    continue
                if source[i] == "/" and i + 1 < n and source[i + 1] == "*":
                    c_start = line
                    i += 2
                    closed = False
                    while i + 1 < n:
                        if source[i] == "*" and source[i + 1] == "/":
                            i += 2
                            closed = True
                            break
                        if source[i] == "\n":
                            line += 1
                        i += 1
                    if not closed:
                        raise _CSyntaxError(f"{filename}:{c_start}: unclosed block comment in preprocessor directive")
                    continue
                if source[i] == "\n":
                    i += 1
                    line += 1
                    break
                i += 1
            at_bol = True
            continue

        at_bol = False

        # String / char literals with optional encoding prefix (u8, u, U, L)
        prefix_len = 0
        if source.startswith("u8", i) and i + 2 < n and source[i + 2] in ('"', "'"):
            prefix_len = 2
        elif ch in ("u", "U", "L") and i + 1 < n and source[i + 1] in ('"', "'"):
            prefix_len = 1

        if ch in ('"', "'") or prefix_len > 0:
            start_line = line
            quote = source[i + prefix_len]
            start_idx = i
            i += prefix_len + 1
            content_chars = 0
            closed = False
            while i < n:
                nxt_i, added_lines = _skip_line_continuation(i)
                if added_lines:
                    i = nxt_i
                    line += added_lines
                    continue
                c = source[i]
                if c == "\\":
                    if i + 1 >= n:
                        raise _CSyntaxError(f"{filename}:{start_line}: unterminated escape sequence")
                    i += 2
                    content_chars += 1
                    continue
                if c == "\n":
                    raise _CSyntaxError(f"{filename}:{start_line}: unclosed {'string' if quote == '\"' else 'char'} literal")
                if c == quote:
                    i += 1
                    closed = True
                    break
                i += 1
                content_chars += 1
            if not closed:
                raise _CSyntaxError(f"{filename}:{start_line}: unclosed {'string' if quote == '\"' else 'char'} literal")
            if quote == "'" and content_chars == 0:
                raise _CSyntaxError(f"{filename}:{start_line}: empty character literal")
            tokens.append(("STR" if quote == '"' else "CHAR", source[start_idx:i], start_line))
            continue

        # Numeric literal
        if ch.isdigit() or (ch == "." and i + 1 < n and source[i + 1].isdigit()):
            start_idx = i
            start_line = line
            is_float = False
            if source[i : i + 2] in ("0x", "0X"):
                i += 2
                hex_digits = 0
                while i < n and source[i] in "0123456789abcdefABCDEF'":
                    if source[i] != "'":
                        hex_digits += 1
                    i += 1
                if i < n and source[i] == ".":
                    is_float = True
                    i += 1
                    while i < n and source[i] in "0123456789abcdefABCDEF'":
                        if source[i] != "'":
                            hex_digits += 1
                        i += 1
                if hex_digits == 0:
                    raise _CSyntaxError(f"{filename}:{start_line}: malformed hex literal")
                if i < n and source[i] in ("p", "P"):
                    is_float = True
                    i += 1
                    if i < n and source[i] in ("+", "-"):
                        i += 1
                    exp_digits = 0
                    while i < n and (source[i].isdigit() or source[i] == "'"):
                        if source[i] != "'":
                            exp_digits += 1
                        i += 1
                    if exp_digits == 0:
                        raise _CSyntaxError(f"{filename}:{start_line}: malformed hex float exponent")
                elif is_float:
                    raise _CSyntaxError(f"{filename}:{start_line}: hex float literal requires exponent")
            elif source[i : i + 2] in ("0b", "0B"):
                i += 2
                bin_digits = 0
                while i < n and source[i] in "01'":
                    if source[i] != "'":
                        bin_digits += 1
                    i += 1
                if bin_digits == 0:
                    raise _CSyntaxError(f"{filename}:{start_line}: malformed binary literal")
            else:
                int_start = i
                while i < n and (source[i].isdigit() or source[i] == "'"):
                    i += 1
                int_end = i
                if i < n and source[i] == ".":
                    is_float = True
                    i += 1
                    while i < n and (source[i].isdigit() or source[i] == "'"):
                        i += 1
                if i < n and source[i] in ("e", "E"):
                    is_float = True
                    i += 1
                    if i < n and source[i] in ("+", "-"):
                        i += 1
                    exp_digits = 0
                    while i < n and (source[i].isdigit() or source[i] == "'"):
                        if source[i] != "'":
                            exp_digits += 1
                        i += 1
                    if exp_digits == 0:
                        raise _CSyntaxError(f"{filename}:{start_line}: malformed float exponent")
                if not is_float:
                    digits_clean = source[int_start:int_end].replace("'", "")
                    if len(digits_clean) > 1 and digits_clean[0] == "0":
                        if any(c not in "01234567" for c in digits_clean[1:]):
                            raise _CSyntaxError(
                                f"{filename}:{start_line}: invalid octal integer literal {source[start_idx:i]!r}"
                            )
            suf_start = i
            while i < n and (source[i].isalnum() or source[i] == "_"):
                i += 1
            suffix = source[suf_start:i]
            if suffix:
                if is_float:
                    if not _C_FLOAT_SUFFIX_RE.match(suffix):
                        raise _CSyntaxError(f"{filename}:{start_line}: invalid float suffix {suffix!r}")
                else:
                    if not _C_INT_SUFFIX_RE.match(suffix):
                        raise _CSyntaxError(f"{filename}:{start_line}: invalid integer suffix {suffix!r}")
            tokens.append(("NUM", source[start_idx:i], start_line))
            continue

        # Identifier / keyword
        if ch.isalpha() or ch == "_":
            start_idx = i
            start_line = line
            while i < n and (source[i].isalnum() or source[i] == "_"):
                i += 1
            word = source[start_idx:i]
            kind = "KW" if word in _C_KEYWORDS else "ID"
            tokens.append((kind, word, start_line))
            continue

        # Multi-char operators
        matched_op = None
        for op in _C_MULTI_CHAR_OPS:
            if source.startswith(op, i):
                matched_op = op
                break
        if matched_op is not None:
            tokens.append(("OP", matched_op, line))
            i += len(matched_op)
            continue

        # Single-char operators / punctuators
        if ch in _C_SINGLE_CHAR_OPS:
            tokens.append(("OP", ch, line))
            i += 1
            continue

        raise _CSyntaxError(f"{filename}:{line}: unexpected character {ch!r}")

    return tokens


class _CSyntaxParser:
    """Recursive-descent C syntax validator covering declarations, statements, and expressions."""

    def __init__(self, tokens: list[tuple[str, str, int]], filename: str = "<input>") -> None:
        self.tokens = tokens
        self.n = len(tokens)
        self.pos = 0
        self.filename = filename
        self.match_pos: dict[int, int] = {}
        self._index_brackets()

    def _index_brackets(self) -> None:
        pairs = {"{": "}", "(": ")", "[": "]"}
        closers = {"}": "{", ")": "(", "]": "["}
        stack: list[tuple[str, int, int]] = []
        for idx, (kind, val, ln) in enumerate(self.tokens):
            if kind == "OP" and val in pairs:
                stack.append((val, idx, ln))
            elif kind == "OP" and val in closers:
                if not stack or stack[-1][0] != closers[val]:
                    raise _CSyntaxError(f"{self.filename}:{ln}: unmatched closing delimiter {val!r}")
                _, open_idx, _ = stack.pop()
                self.match_pos[open_idx] = idx
        if stack:
            opener, _, ln = stack[-1]
            raise _CSyntaxError(f"{self.filename}:{ln}: unclosed delimiter {opener!r}")

    def _peek(self, offset: int = 0) -> tuple[str, str, int] | None:
        idx = self.pos + offset
        return self.tokens[idx] if 0 <= idx < self.n else None

    def _err(self, msg: str, tok: tuple[str, str, int] | None = None) -> _CSyntaxError:
        t = tok if tok is not None else self._peek()
        if t is not None:
            return _CSyntaxError(f"{self.filename}:{t[2]}: {msg} (near {t[1]!r})")
        return _CSyntaxError(f"{self.filename}:EOF: {msg}")

    def _at_op(self, op: str, offset: int = 0) -> bool:
        t = self._peek(offset)
        return t is not None and t[0] == "OP" and t[1] == op

    def _at_kw(self, kw: str, offset: int = 0) -> bool:
        t = self._peek(offset)
        return t is not None and t[0] == "KW" and t[1] == kw

    def _expect_op(self, op: str) -> tuple[str, str, int]:
        t = self._peek()
        if t is None or t[0] != "OP" or t[1] != op:
            raise self._err(f"expected {op!r}")
        self.pos += 1
        return t

    def _skip_attributes(self) -> None:
        while self._at_kw("__attribute__") or self._at_kw("__extension__"):
            kw = self.tokens[self.pos][1]
            self.pos += 1
            if kw == "__attribute__" and self._at_op("("):
                self.pos = self.match_pos[self.pos] + 1

    def _is_definite_type_name(self, start: int, end: int) -> bool:
        """Return True if tokens[start:end] unambiguously represents a C type-name (not an expression)."""
        if start >= end:
            return False
        last_kind, last_val, _ = self.tokens[end - 1]
        if last_kind == "OP" and last_val == "*":
            return True
        if last_kind == "KW" and last_val in _C_TYPE_QUAL_KWS:
            return True
        depth = 0
        for idx in range(start, end):
            k, v, _ = self.tokens[idx]
            if k == "OP" and v in ("(", "[", "{"):
                depth += 1
            elif k == "OP" and v in (")", "]", "}"):
                depth -= 1
            elif depth == 0 and k == "KW" and v in _C_TYPE_START_KWS:
                return True
        if self.tokens[start][0] == "ID" and start + 1 < end:
            nxt_k, nxt_v, _ = self.tokens[start + 1]
            if nxt_k == "OP" and nxt_v == "(" and start + 2 < end and self.tokens[start + 2] == ("OP", "*", self.tokens[start + 2][2]):
                return True
            if nxt_k == "OP" and nxt_v == "[" and start + 2 < end and self.tokens[start + 2][1] == "]":
                return True
        return False

    def _parse_array_bracket_inner(
        self,
        start: int,
        close_i: int,
        *,
        allow_c99_param_quals: bool = True,
    ) -> None:
        """Validate tokens inside `[ ... ]` array declarators, including C99 parameter forms."""
        if start >= close_i:
            return
        idx = start
        saw_static = False
        if allow_c99_param_quals:
            while (
                idx < close_i
                and self.tokens[idx][0] == "KW"
                and self.tokens[idx][1] in _C_ARRAY_PARAM_QUAL_KWS
            ):
                if self.tokens[idx][1] == "static":
                    if saw_static:
                        raise _CSyntaxError(
                            f"{self.filename}:{self.tokens[idx][2]}: duplicate 'static' in array declarator"
                        )
                    saw_static = True
                idx += 1
            if (
                idx == close_i - 1
                and self.tokens[idx][0] == "OP"
                and self.tokens[idx][1] == "*"
            ):
                if saw_static:
                    raise _CSyntaxError(
                        f"{self.filename}:{self.tokens[idx][2]}: 'static' cannot be combined with '*' in array declarator"
                    )
                return
            if saw_static and idx >= close_i:
                raise _CSyntaxError(
                    f"{self.filename}:{self.tokens[close_i][2]}: missing array size expression after 'static'"
                )
        if idx < close_i:
            saved = self.pos
            try:
                self.pos = idx
                self._parse_expr(allow_comma=True)
                if self.pos != close_i:
                    raise self._err("malformed array declarator bound")
            finally:
                self.pos = saved

    def _parse_declarator_slice(
        self,
        idx: int,
        end: int,
        *,
        allow_name: bool = True,
    ) -> int:
        """Parse a single C declarator or abstract declarator within tokens[idx:end]."""
        while idx < end:
            k, v, _ = self.tokens[idx]
            if k == "KW" and v in ("__attribute__", "__extension__"):
                idx += 1
                if v == "__attribute__" and idx < end and self.tokens[idx][0] == "OP" and self.tokens[idx][1] == "(":
                    close_i = self.match_pos[idx]
                    if close_i >= end:
                        raise _CSyntaxError(f"{self.filename}:{self.tokens[idx][2]}: malformed __attribute__")
                    idx = close_i + 1
                continue
            if k == "ID" and v in _C_KERNEL_QUAL_MACROS:
                idx += 1
                continue
            if k == "OP" and v == "*":
                idx += 1
                while idx < end:
                    qk, qv, _ = self.tokens[idx]
                    if qk == "KW" and qv in _C_TYPE_QUAL_KWS:
                        idx += 1
                        continue
                    if qk == "KW" and qv in ("__attribute__", "__extension__"):
                        idx += 1
                        if qv == "__attribute__" and idx < end and self.tokens[idx][0] == "OP" and self.tokens[idx][1] == "(":
                            close_i = self.match_pos[idx]
                            if close_i >= end:
                                raise _CSyntaxError(f"{self.filename}:{self.tokens[idx][2]}: malformed __attribute__")
                            idx = close_i + 1
                        continue
                    if qk == "ID" and qv in _C_KERNEL_QUAL_MACROS:
                        idx += 1
                        continue
                    break
                continue
            break

        if idx < end:
            k, v, ln = self.tokens[idx]
            if k == "ID" and allow_name and v not in _C_KERNEL_QUAL_MACROS:
                idx += 1
            elif k == "OP" and v == "(":
                close_i = self.match_pos[idx]
                if close_i >= end:
                    raise _CSyntaxError(f"{self.filename}:{ln}: malformed parenthesized type declarator")
                inner_start = idx + 1
                if inner_start < close_i:
                    t_in = self.tokens[inner_start]
                    if (
                        (t_in[0] == "OP" and t_in[1] in ("*", "("))
                        or (t_in[0] == "KW" and t_in[1] in ("__attribute__", "__extension__"))
                    ):
                        sub_end = self._parse_declarator_slice(inner_start, close_i, allow_name=allow_name)
                        if sub_end != close_i:
                            raise _CSyntaxError(
                                f"{self.filename}:{self.tokens[sub_end][2]}: unexpected token {self.tokens[sub_end][1]!r} in grouped declarator"
                            )
                    elif inner_start + 1 == close_i and t_in[0] == "ID" and allow_name:
                        pass
                    else:
                        saved = self.pos
                        try:
                            self.pos = inner_start
                            self._parse_param_or_macro_arg_list(close_i)
                        finally:
                            self.pos = saved
                idx = close_i + 1

        while idx < end:
            k, v, ln = self.tokens[idx]
            if k == "OP" and v == "[":
                close_i = self.match_pos[idx]
                if close_i >= end:
                    raise _CSyntaxError(f"{self.filename}:{ln}: malformed array type declarator")
                self._parse_array_bracket_inner(idx + 1, close_i, allow_c99_param_quals=True)
                idx = close_i + 1
                continue
            if k == "OP" and v == "(":
                close_i = self.match_pos[idx]
                if close_i >= end:
                    raise _CSyntaxError(f"{self.filename}:{ln}: malformed function parameter list in declarator")
                saved = self.pos
                try:
                    self.pos = idx + 1
                    self._parse_param_or_macro_arg_list(close_i)
                finally:
                    self.pos = saved
                idx = close_i + 1
                continue
            if k == "KW" and v in ("__attribute__", "__extension__"):
                idx += 1
                if v == "__attribute__" and idx < end and self.tokens[idx][0] == "OP" and self.tokens[idx][1] == "(":
                    close_i = self.match_pos[idx]
                    if close_i >= end:
                        raise _CSyntaxError(f"{self.filename}:{ln}: malformed __attribute__ in declarator")
                    idx = close_i + 1
                continue
            if k == "ID" and v in _C_KERNEL_QUAL_MACROS:
                idx += 1
                continue
            break

        return idx

    def _validate_type_name_slice(self, start: int, end: int, *, allow_declarator_name: bool = True) -> None:
        """Validate a C parameter declaration or type-name token slice strictly."""
        if start >= end:
            raise self._err("empty type name")
        idx = start
        saw_spec = False
        core_type: str | None = None
        builtin_counts: dict[str, int] = {}

        while idx < end:
            k, v, ln = self.tokens[idx]
            if k == "KW" and v in ("__attribute__", "__extension__"):
                idx += 1
                if v == "__attribute__" and idx < end and self.tokens[idx][0] == "OP" and self.tokens[idx][1] == "(":
                    close_i = self.match_pos[idx]
                    if close_i >= end:
                        raise _CSyntaxError(f"{self.filename}:{ln}: malformed __attribute__")
                    idx = close_i + 1
                continue
            if k == "KW" and (v in _C_TYPE_QUAL_KWS or v in _C_STORAGE_SPEC_KWS):
                saw_spec = True
                idx += 1
                continue
            if k == "KW" and v in _C_BUILTIN_TYPE_KWS:
                if core_type not in (None, "builtin"):
                    raise _CSyntaxError(
                        f"{self.filename}:{ln}: unexpected type keyword {v!r} after {core_type} specifier"
                    )
                prev_cnt = builtin_counts.get(v, 0)
                max_cnt = 2 if v == "long" else 1
                if prev_cnt >= max_cnt:
                    raise _CSyntaxError(f"{self.filename}:{ln}: duplicate type specifier {v!r}")
                if v == "void" and builtin_counts:
                    raise _CSyntaxError(f"{self.filename}:{ln}: cannot combine 'void' with other type specifiers")
                if "void" in builtin_counts:
                    raise _CSyntaxError(f"{self.filename}:{ln}: cannot combine {v!r} with 'void'")
                builtin_counts[v] = prev_cnt + 1
                core_type = "builtin"
                saw_spec = True
                idx += 1
                continue
            if k == "KW" and v in ("struct", "union", "enum"):
                if core_type is not None:
                    raise _CSyntaxError(
                        f"{self.filename}:{ln}: unexpected {v!r} specifier in parameter/type declaration (missing ','?)"
                    )
                core_type = "tag"
                saw_spec = True
                idx += 1
                if idx < end and self.tokens[idx][0] == "ID":
                    idx += 1
                if idx < end and self.tokens[idx][0] == "OP" and self.tokens[idx][1] == "{":
                    close_i = self.match_pos[idx]
                    if close_i >= end:
                        raise _CSyntaxError(f"{self.filename}:{ln}: malformed {v} definition in type name")
                    idx = close_i + 1
                continue
            if k == "KW" and v in ("typeof", "__typeof__"):
                if core_type is not None:
                    raise _CSyntaxError(f"{self.filename}:{ln}: unexpected {v!r} in type declaration")
                idx += 1
                if idx >= end or self.tokens[idx][0] != "OP" or self.tokens[idx][1] != "(":
                    raise _CSyntaxError(f"{self.filename}:{ln}: expected '(' after {v!r}")
                close_i = self.match_pos[idx]
                if close_i >= end:
                    raise _CSyntaxError(f"{self.filename}:{ln}: malformed {v!r} operand")
                core_type = "typeof"
                saw_spec = True
                idx = close_i + 1
                continue
            if k == "ID":
                if v in _C_KERNEL_QUAL_MACROS and (idx + 1 < end or core_type is None):
                    saw_spec = True
                    idx += 1
                    continue
                if core_type is None:
                    core_type = "typedef"
                    saw_spec = True
                    idx += 1
                    continue
                break
            break

        if not saw_spec:
            raise self._err("missing type specifier", self.tokens[start])

        idx = self._parse_declarator_slice(idx, end, allow_name=allow_declarator_name)
        if idx != end:
            tok = self.tokens[idx]
            raise _CSyntaxError(
                f"{self.filename}:{tok[2]}: unexpected token {tok[1]!r} in parameter/type declaration (missing ','?)"
            )

    def _looks_like_decl(self, allow_top_level_macro: bool = False) -> bool:
        t0 = self._peek(0)
        if t0 is None:
            return False
        if t0[0] == "KW":
            if t0[1] in _C_TYPE_START_KWS or t0[1] in {"__attribute__", "_Static_assert"}:
                return True
            return False
        if t0[0] != "ID":
            return False
        t1 = self._peek(1)
        if t1 is None:
            return False
        if t1[0] == "ID":
            return True
        if t1[0] == "KW" and t1[1] in {"const", "volatile", "restrict", "__restrict", "__attribute__"}:
            return True
        if t1[0] == "OP" and t1[1] == "*":
            scan = self.pos + 1
            while scan < self.n:
                sk, sv, _ = self.tokens[scan]
                if (sk == "OP" and sv == "*") or (sk == "KW" and sv in {"const", "volatile", "restrict", "__restrict"}):
                    scan += 1
                    continue
                break
            if scan < self.n and self.tokens[scan][0] == "ID":
                after = self.tokens[scan + 1] if scan + 1 < self.n else None
                if after is not None and after[0] == "OP" and after[1] in ("=", ";", ",", "[", "("):
                    return True
            if scan < self.n and self.tokens[scan][0] == "OP" and self.tokens[scan][1] == "(":
                return True
        if allow_top_level_macro and t1[0] == "OP" and t1[1] == "(":
            return True
        return False

    def parse_translation_unit(self) -> None:
        while self.pos < self.n:
            if self._at_op(";"):
                self.pos += 1
                continue
            self._parse_declaration(allow_func_def=True)

    def _parse_struct_body(self) -> None:
        self._expect_op("{")
        while self.pos < self.n and not self._at_op("}"):
            if self._at_op(";"):
                self.pos += 1
                continue
            self._parse_declaration(allow_func_def=False)
        self._expect_op("}")

    def _parse_enum_body(self) -> None:
        self._expect_op("{")
        while self.pos < self.n and not self._at_op("}"):
            t = self._peek()
            if t is None or t[0] != "ID":
                raise self._err("expected enumerator identifier")
            self.pos += 1
            if self._at_op("="):
                self.pos += 1
                self._parse_expr(allow_comma=False)
            if self._at_op(","):
                self.pos += 1
                if self._at_op("}"):
                    break
            elif self._at_op("}"):
                break
            else:
                raise self._err("expected ',' or '}' in enum definition")
        self._expect_op("}")

    def _parse_param_or_macro_arg_list(self, close_idx: int) -> None:
        """Validate contents of a declaration/macro (...) list up to close_idx."""
        if self.pos == close_idx:
            return
        while self.pos < close_idx:
            item_start = self.pos
            depth = 0
            scan = item_start
            while scan < close_idx:
                k, v, _ = self.tokens[scan]
                if k == "OP" and v in ("(", "[", "{"):
                    depth += 1
                elif k == "OP" and v in (")", "]", "}"):
                    depth -= 1
                elif depth == 0 and k == "OP" and v == ",":
                    break
                scan += 1
            item_end = scan
            if item_start == item_end:
                raise self._err("empty item in parameter/argument list")
            if item_end == item_start + 1 and self.tokens[item_start][0] == "OP" and self.tokens[item_start][1] == "...":
                self.pos = item_end
            else:
                self._parse_single_param_or_expr(item_start, item_end)
                self.pos = item_end
            if self.pos < close_idx:
                self._expect_op(",")
                if self.pos == close_idx:
                    raise self._err("trailing comma in parameter/argument list")

    def _parse_single_param_or_expr(self, start: int, end: int) -> None:
        t0 = self.tokens[start]
        if t0[0] == "KW" and t0[1] in _C_TYPE_START_KWS:
            self._validate_type_name_slice(start, end)
            return
        saved = self.pos
        try:
            self.pos = start
            self._parse_expr(allow_comma=False)
            if self.pos == end:
                return
        except _CSyntaxError:
            pass
        finally:
            self.pos = saved
        self._validate_type_name_slice(start, end)

    def _parse_declaration(self, *, allow_func_def: bool) -> None:
        self._skip_attributes()
        if self._at_kw("_Static_assert"):
            self.pos += 1
            if not self._at_op("("):
                raise self._err("expected '(' after _Static_assert")
            close_i = self.match_pos[self.pos]
            self.pos += 1
            self._parse_param_or_macro_arg_list(close_i)
            self.pos = close_i + 1
            self._expect_op(";")
            return

        if self._at_kw("asm") or self._at_kw("__asm") or self._at_kw("__asm__"):
            self.pos += 1
            while self._at_kw("volatile") or self._at_kw("__volatile__") or self._at_kw("goto"):
                self.pos += 1
            if not self._at_op("("):
                raise self._err("expected '(' after asm")
            self.pos = self.match_pos[self.pos] + 1
            self._expect_op(";")
            return

        spec_count = 0
        while self.pos < self.n:
            self._skip_attributes()
            t = self._peek()
            if t is None:
                break
            if t[0] == "KW" and t[1] in _C_TYPE_START_KWS:
                kw = t[1]
                self.pos += 1
                spec_count += 1
                if kw in ("struct", "union", "enum"):
                    if self._peek() is not None and self._peek()[0] == "ID":
                        self.pos += 1
                    if self._at_op("{"):
                        if kw == "enum":
                            self._parse_enum_body()
                        else:
                            self._parse_struct_body()
                elif kw in ("typeof", "__typeof__"):
                    if not self._at_op("("):
                        raise self._err(f"expected '(' after {kw}")
                    self.pos = self.match_pos[self.pos] + 1
                continue
            if t[0] == "ID":
                nxt = self._peek(1)
                if spec_count == 0:
                    if nxt is not None and nxt[0] == "OP" and nxt[1] == "(":
                        break
                    self.pos += 1
                    spec_count += 1
                    continue
                if nxt is not None and (
                    nxt[0] == "ID"
                    or (nxt[0] == "OP" and nxt[1] == "*")
                    or (nxt[0] == "KW" and nxt[1] in _C_TYPE_START_KWS)
                ):
                    self.pos += 1
                    spec_count += 1
                    continue
                break
            break

        if self._at_op(";"):
            if spec_count == 0:
                raise self._err("empty declaration")
            self.pos += 1
            return

        first_decl = True
        while True:
            self._skip_attributes()
            while self._at_op("*") or (
                self._peek() is not None
                and self._peek()[0] == "KW"
                and self._peek()[1] in {"const", "volatile", "restrict", "__restrict"}
            ):
                self.pos += 1

            if self._at_op("("):
                close_i = self.match_pos[self.pos]
                if close_i == self.pos + 1:
                    raise self._err("empty declarator '()'")
                sub_end = self._parse_declarator_slice(self.pos + 1, close_i, allow_name=True)
                if sub_end != close_i:
                    tok = self.tokens[sub_end]
                    raise _CSyntaxError(
                        f"{self.filename}:{tok[2]}: unexpected token {tok[1]!r} in grouped declarator"
                    )
                self.pos = close_i + 1
            elif self._peek() is not None and self._peek()[0] == "ID":
                self.pos += 1
            elif not self._at_op(":"):
                raise self._err("expected declarator identifier")

            saw_params = False
            while True:
                if self._at_op("["):
                    close_i = self.match_pos[self.pos]
                    self.pos += 1
                    if self.pos < close_i:
                        self._parse_array_bracket_inner(self.pos, close_i, allow_c99_param_quals=True)
                    self.pos = close_i + 1
                elif self._at_op("("):
                    close_i = self.match_pos[self.pos]
                    self.pos += 1
                    self._parse_param_or_macro_arg_list(close_i)
                    self.pos = close_i + 1
                    saw_params = True
                else:
                    break

            self._skip_attributes()

            if allow_func_def and first_decl and saw_params and self._at_op("{"):
                self._parse_compound_stmt()
                return

            if self._at_op(":"):
                self.pos += 1
                self._parse_expr(allow_comma=False)

            if self._at_op("="):
                self.pos += 1
                if self._at_op("{"):
                    self._parse_initializer_list()
                else:
                    self._parse_expr(allow_comma=False)

            first_decl = False
            if self._at_op(","):
                self.pos += 1
                continue
            self._expect_op(";")
            return

    def _parse_compound_stmt(self) -> None:
        self._expect_op("{")
        while self.pos < self.n and not self._at_op("}"):
            self._parse_block_item()
        self._expect_op("}")

    def _parse_block_item(self) -> None:
        if self._at_op("{"):
            self._parse_compound_stmt()
            return
        if self._at_op(";"):
            self.pos += 1
            return
        if self._looks_like_decl(allow_top_level_macro=False):
            self._parse_declaration(allow_func_def=False)
            return
        self._parse_stmt()

    def _parse_stmt(self) -> None:
        t = self._peek()
        if t is None:
            raise self._err("expected statement")
        if self._at_op("{"):
            self._parse_compound_stmt()
            return
        if self._at_op(";"):
            self.pos += 1
            return

        if t[0] == "KW":
            kw = t[1]
            if kw == "if":
                self.pos += 1
                self._parse_nonempty_paren_expr("if")
                self._parse_stmt()
                if self._at_kw("else"):
                    self.pos += 1
                    self._parse_stmt()
                return
            if kw == "while":
                self.pos += 1
                self._parse_nonempty_paren_expr("while")
                self._parse_stmt()
                return
            if kw == "do":
                self.pos += 1
                self._parse_stmt()
                if not self._at_kw("while"):
                    raise self._err("expected 'while' after 'do' statement")
                self.pos += 1
                self._parse_nonempty_paren_expr("do-while")
                self._expect_op(";")
                return
            if kw == "for":
                self.pos += 1
                if not self._at_op("("):
                    raise self._err("expected '(' after 'for'")
                close_i = self.match_pos[self.pos]
                self.pos += 1
                if self._at_op(";"):
                    self.pos += 1
                elif self._looks_like_decl(allow_top_level_macro=False):
                    self._parse_declaration(allow_func_def=False)
                else:
                    self._parse_expr(allow_comma=True)
                    self._expect_op(";")
                if not self._at_op(";"):
                    self._parse_expr(allow_comma=True)
                self._expect_op(";")
                if self.pos < close_i:
                    self._parse_expr(allow_comma=True)
                if self.pos != close_i:
                    raise self._err("malformed 'for' loop header")
                self.pos = close_i + 1
                self._parse_stmt()
                return
            if kw == "switch":
                self.pos += 1
                self._parse_nonempty_paren_expr("switch")
                self._parse_stmt()
                return
            if kw == "case":
                self.pos += 1
                self._parse_expr(allow_comma=False)
                if self._at_op("..."):
                    self.pos += 1
                    self._parse_expr(allow_comma=False)
                self._expect_op(":")
                return
            if kw == "default":
                self.pos += 1
                self._expect_op(":")
                return
            if kw == "return":
                self.pos += 1
                if not self._at_op(";"):
                    self._parse_expr(allow_comma=True)
                self._expect_op(";")
                return
            if kw in ("break", "continue"):
                self.pos += 1
                self._expect_op(";")
                return
            if kw == "goto":
                self.pos += 1
                if self._at_op("*"):
                    self.pos += 1
                    self._parse_expr(allow_comma=True)
                else:
                    nxt = self._peek()
                    if nxt is None or nxt[0] != "ID":
                        raise self._err("expected label identifier after 'goto'")
                    self.pos += 1
                self._expect_op(";")
                return
            if kw in ("asm", "__asm", "__asm__"):
                self.pos += 1
                while self._at_kw("volatile") or self._at_kw("__volatile__") or self._at_kw("goto"):
                    self.pos += 1
                if not self._at_op("("):
                    raise self._err("expected '(' after asm")
                self.pos = self.match_pos[self.pos] + 1
                self._expect_op(";")
                return

        if t[0] == "ID" and self._at_op(":", offset=1):
            self.pos += 2
            return

        if t[0] == "ID" and "for_each" in t[1] and self._at_op("(", offset=1):
            open_i = self.pos + 1
            close_i = self.match_pos[open_i]
            self.pos = open_i + 1
            self._parse_param_or_macro_arg_list(close_i)
            self.pos = close_i + 1
            self._parse_stmt()
            return

        self._parse_expr(allow_comma=True)
        self._expect_op(";")

    def _parse_nonempty_paren_expr(self, kw: str) -> None:
        if not self._at_op("("):
            raise self._err(f"expected '(' after '{kw}'")
        close_i = self.match_pos[self.pos]
        if close_i == self.pos + 1:
            raise self._err(f"empty condition in '{kw} ()'")
        self.pos += 1
        self._parse_expr(allow_comma=True)
        if self.pos != close_i:
            raise self._err(f"malformed condition expression in '{kw}'")
        self.pos = close_i + 1

    def _parse_initializer_list(self) -> None:
        self._expect_op("{")
        while self.pos < self.n and not self._at_op("}"):
            saw_designator = False
            while self._at_op(".") or self._at_op("["):
                saw_designator = True
                if self._at_op("."):
                    self.pos += 1
                    fld = self._peek()
                    if fld is None or fld[0] != "ID":
                        raise self._err("expected field name after '.' in designator")
                    self.pos += 1
                else:
                    close_i = self.match_pos[self.pos]
                    if close_i == self.pos + 1:
                        raise self._err("empty array designator '[]'")
                    self.pos += 1
                    self._parse_expr(allow_comma=True)
                    if self.pos != close_i:
                        raise self._err("malformed array designator")
                    self.pos = close_i + 1
            if saw_designator:
                self._expect_op("=")
            if self._at_op("{"):
                self._parse_initializer_list()
            else:
                self._parse_expr(allow_comma=False)
            if self._at_op(","):
                self.pos += 1
                if self._at_op("}"):
                    break
            elif self._at_op("}"):
                break
            else:
                raise self._err("expected ',' or '}' in initializer list")
        self._expect_op("}")

    def _parse_expr(self, *, allow_comma: bool) -> None:
        self._parse_unary_or_cast()
        while self.pos < self.n:
            t = self._peek()
            if t is None or t[0] != "OP":
                break
            op = t[1]
            if op == "?":
                self.pos += 1
                if not self._at_op(":"):
                    self._parse_expr(allow_comma=True)
                self._expect_op(":")
                self._parse_expr(allow_comma=False)
                continue
            if op in _C_BINARY_OPS or (allow_comma and op == ","):
                self.pos += 1
                self._parse_unary_or_cast()
                continue
            break

    def _parse_unary_or_cast(self) -> None:
        t = self._peek()
        if t is None:
            raise self._err("expected expression")

        if t[0] == "OP" and t[1] in _C_UNARY_OPS:
            self.pos += 1
            self._parse_unary_or_cast()
            return

        if t[0] == "KW" and t[1] in {"sizeof", "typeof", "__typeof__", "_Alignof"}:
            self.pos += 1
            if self._at_op("("):
                close_i = self.match_pos[self.pos]
                if close_i == self.pos + 1:
                    raise self._err(f"empty operand to '{t[1]}()'")
                inner_start = self.pos + 1
                if self._is_definite_type_name(inner_start, close_i):
                    self._validate_type_name_slice(inner_start, close_i)
                else:
                    saved = self.pos
                    try:
                        self.pos = inner_start
                        self._parse_expr(allow_comma=True)
                        if self.pos != close_i:
                            raise self._err(f"malformed operand in '{t[1]}(...)'")
                    except _CSyntaxError:
                        self.pos = saved
                        self._validate_type_name_slice(inner_start, close_i)
                self.pos = close_i + 1
                return
            self._parse_unary_or_cast()
            return

        if t[0] == "OP" and t[1] == "(":
            close_i = self.match_pos[self.pos]
            if close_i == self.pos + 1:
                raise self._err("empty parenthesized expression '()'")
            inner_start = self.pos + 1
            if self._is_definite_type_name(inner_start, close_i):
                self._validate_type_name_slice(inner_start, close_i)
                self.pos = close_i + 1
                if self._at_op("{"):
                    self._parse_initializer_list()
                    self._parse_postfix_tail()
                else:
                    self._parse_unary_or_cast()
                return
            if close_i == inner_start + 1 and self.tokens[inner_start][0] == "ID":
                after = self.tokens[close_i + 1] if close_i + 1 < self.n else None
                if after is not None:
                    if after[0] == "OP" and after[1] == "{":
                        self.pos = close_i + 1
                        self._parse_initializer_list()
                        self._parse_postfix_tail()
                        return
                    if (
                        after[0] in ("ID", "NUM", "STR", "CHAR")
                        or (after[0] == "OP" and after[1] in ("~", "!"))
                        or (after[0] == "KW" and after[1] in {"sizeof", "_Alignof"})
                    ):
                        self.pos = close_i + 1
                        self._parse_unary_or_cast()
                        return
            if self.tokens[inner_start][0] == "OP" and self.tokens[inner_start][1] == "{" and self.match_pos.get(inner_start) == close_i - 1:
                self.pos = inner_start
                self._parse_compound_stmt()
                self.pos = close_i + 1
                self._parse_postfix_tail()
                return
            self.pos = inner_start
            self._parse_expr(allow_comma=True)
            if self.pos != close_i:
                raise self._err("malformed parenthesized expression")
            self.pos = close_i + 1
            self._parse_postfix_tail()
            return

        self._parse_primary()
        self._parse_postfix_tail()

    def _parse_primary(self) -> None:
        t = self._peek()
        if t is None:
            raise self._err("expected primary expression")
        if t[0] in ("NUM", "CHAR"):
            self.pos += 1
            return
        if t[0] == "STR":
            self.pos += 1
            while self.pos < self.n:
                nxt = self._peek()
                if nxt is not None and nxt[0] == "STR":
                    self.pos += 1
                    continue
                if nxt is not None and nxt[0] == "ID":
                    after = self._peek(1)
                    if (after is not None and after[0] == "STR") or nxt[1].isupper():
                        self.pos += 1
                        continue
                break
            return
        if t[0] == "ID":
            self.pos += 1
            if self._peek() is not None and self._peek()[0] == "STR":
                self._parse_primary()
            return
        raise self._err("expected primary expression")

    def _parse_postfix_tail(self) -> None:
        while self.pos < self.n:
            if self._at_op("("):
                close_i = self.match_pos[self.pos]
                self.pos += 1
                self._parse_param_or_macro_arg_list(close_i)
                self.pos = close_i + 1
                continue
            if self._at_op("["):
                close_i = self.match_pos[self.pos]
                if close_i == self.pos + 1:
                    raise self._err("empty array subscript '[]' in expression")
                self.pos += 1
                self._parse_expr(allow_comma=True)
                if self.pos != close_i:
                    raise self._err("malformed array subscript expression")
                self.pos = close_i + 1
                continue
            if self._at_op(".") or self._at_op("->"):
                op = self.tokens[self.pos][1]
                self.pos += 1
                fld = self._peek()
                if fld is None or fld[0] != "ID":
                    raise self._err(f"expected member identifier after {op!r}")
                self.pos += 1
                continue
            if self._at_op("++") or self._at_op("--"):
                self.pos += 1
                continue
            break


def validate_c_syntax(source: str, filename: str = "<input>") -> list[str]:
    """Validate C source lexically and syntactically; returns a list of errors (empty if valid)."""
    if not isinstance(source, str) or not source.strip():
        return [f"{filename}: empty C source"]
    try:
        tokens = _tokenize_c(source, filename=filename)
        parser = _CSyntaxParser(tokens, filename=filename)
        parser.parse_translation_unit()
    except _CSyntaxError as exc:
        return [str(exc)]
    return []


def validate_replayed_tree_syntax_and_cleanliness(
    repo_dir: Path,
    expected_tree: str | None = None,
) -> tuple[bool, list[str]]:
    """Verify Git tree identity, working-tree cleanliness, conflict markers, and C/Python syntax."""
    repo = Path(repo_dir)
    errors: list[str] = []
    if not repo.is_dir():
        return False, [f"replayed repo directory does not exist: {repo}"]

    r_tree = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD^{tree}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r_tree.returncode != 0:
        return False, [f"git rev-parse HEAD^{{tree}} failed: {r_tree.stderr.strip()}"]
    got_tree = r_tree.stdout.strip()
    if expected_tree is not None and got_tree != expected_tree:
        errors.append(f"tree mismatch: {got_tree} != {expected_tree}")

    r_stat = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r_stat.returncode != 0:
        errors.append(f"git status failed: {r_stat.stderr.strip()}")
    elif r_stat.stdout.strip():
        errors.append(f"dirty replayed tree: {r_stat.stdout.strip()}")

    r_ls = subprocess.run(
        ["git", "-C", str(repo), "ls-files"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r_ls.returncode != 0:
        errors.append(f"git ls-files failed: {r_ls.stderr.strip()}")
        return False, errors

    tracked = [p for p in r_ls.stdout.splitlines() if p]
    if not tracked:
        errors.append("no tracked files in replayed tree")
        return False, errors

    for rel in tracked:
        fp = repo / rel
        if not fp.is_file():
            errors.append(f"missing tracked file: {rel}")
            continue
        try:
            txt = fp.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for marker in ("<" * 7, ">" * 7):
            if marker in txt:
                errors.append(f"conflict marker in {rel}")
                break
        if fp.suffix == ".py":
            try:
                compile(txt, rel, "exec")
            except (SyntaxError, ValueError) as exc:
                errors.append(f"python syntax check failed for {rel}: {exc}")
        elif fp.suffix in (".c", ".h"):
            errors.extend(validate_c_syntax(txt, filename=rel))

    return len(errors) == 0, errors


def run_compile_verification(
    *,
    mode: str,
    target_dir: Path,
    command: list[str] | None = None,
    required_tool: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    if mode not in {"module", "rpm"}:
        raise ValueError(f"unsupported compile mode: {mode!r} (expected 'module' or 'rpm')")
    target = Path(target_dir)
    if not target.exists():
        return make_step_record(
            f"compile:{mode}",
            "blocked",
            recovery_condition=f"provide existing target directory: {target}",
        )
    if required_tool and shutil.which(required_tool) is None:
        return make_step_record(
            f"compile:{mode}",
            "blocked",
            recovery_condition=f"install or configure required toolchain binary {required_tool!r} on PATH",
        )
    if dry_run or not command:
        return make_step_record(
            f"compile:{mode}",
            "not_run",
            reason="dry_run enabled or no local build command configured for this environment",
        )
    proc = subprocess.run(command, cwd=str(target), capture_output=True, text=True, encoding="utf-8", errors="replace")
    receipt = {
        "receipt_kind": "compile_verification",
        "mode": mode,
        "command": " ".join(command),
        "exit_code": proc.returncode,
        "env_summary": {"cwd": str(target)},
        "stdout_tail": proc.stdout[-500:],
        "stderr_tail": proc.stderr[-500:],
    }
    if command[1:4] == ["-B", "-c", W01_COMPILE_CHECK_SCRIPT]:
        receipt.update(
            verification_kind=HOST_COMPILE_KIND,
            target_toolchain_executed=False,
            host_check=host_check_result(proc.stdout),
            command_argv=list(command),
        )
    status = "passed" if proc.returncode == 0 else "failed"
    return make_step_record(f"compile:{mode}", status, receipt=receipt)
