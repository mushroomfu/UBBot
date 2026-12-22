#!/usr/bin/env python3
"""Deterministic quality gates for generated UB unit tests."""
from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable


ORACLE_RE = re.compile(
    r"\b(?:EXPECT|ASSERT)_[A-Z0-9_]+\s*\(|"
    r"\bEXPECT_CALL\s*\(|"
    r"\.expects\s*\("
)
# WF-06 weak-test detectors (review doc §11.1): all four run on comment/string-
# masked text so documentation and log strings can never satisfy or trip them.
TAUTOLOGICAL_ASSERT_RE = re.compile(
    r"\b(?:EXPECT|ASSERT)_(?P<polarity>TRUE|FALSE)\s*\(\s*(?P<value>true|false|1|0)\s*\)"
)
SELF_COMPARE_ASSERT_RE = re.compile(
    r"\b(?:EXPECT|ASSERT)_(?:EQ|NE|LT|LE|GT|GE|STREQ|STRNE|STRCASEEQ|STRCASENE"
    r"|DOUBLE_EQ|FLOAT_EQ)\s*\("
)
# Argument forms where an identical pair is a pure tautology (variable/member
# path or numeric literal). Call expressions are excluded on purpose:
# EXPECT_EQ(f(), f()) is a legal determinism check, not a self-comparison.
SELF_COMPARE_SAFE_ARG_RE = re.compile(
    r"^(?:[A-Za-z_]\w*(?:(?:->|\.)[A-Za-z_]\w*)*|-?\d[\w.]*|0[xX][\da-fA-F]+)$"
)
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
MOCKER_RE = re.compile(r"\bMOCKER\s*\(\s*(?:&\s*)?(?P<name>[A-Za-z_]\w*)")
EXPECT_CALL_METHOD_RE = re.compile(
    r"\bEXPECT_CALL\s*\(\s*(?P<obj>[A-Za-z_]\w*)\s*,\s*(?P<name>[A-Za-z_]\w*)"
)
PLAIN_ASSERT_RE = re.compile(r"\b(?:EXPECT|ASSERT)_(?!CALL\b)[A-Z0-9_]+\s*\(")
CAPTURING_LAMBDA_RE = re.compile(
    r"\b(?P<name>[A-Za-z_]\w*)\s*=\s*\[(?!\s*\])[^\]]+\]\s*\(",
    re.MULTILINE,
)
FUNCTION_POINTER_TYPEDEF_RE = re.compile(
    r"\btypedef\b.*?\(\s*\*\s*(?P<name>[A-Za-z_]\w*)\s*\)\s*\([^;]*\)\s*;",
    re.MULTILINE | re.DOTALL,
)
FUNCTION_POINTER_USING_RE = re.compile(
    r"\busing\s+(?P<name>[A-Za-z_]\w*)\s*=\s*[^;]*"
    r"\(\s*\*\s*\)\s*\([^;]*\)\s*;",
    re.MULTILINE | re.DOTALL,
)
DIRECT_FUNCTION_POINTER_RE = re.compile(
    r"\(\s*\*\s*(?P<name>[A-Za-z_]\w*)\s*\)\s*\("
)
FIXTURE_BYPASS_RE = re.compile(
    r"#define\s+\w+_TEST\s*\([^\n]+\)\s*(?:\\\s*\n\s*)?TEST\s*\(",
    re.MULTILINE,
)
# A macro whose expansion registers a test hides every test body from the
# per-test rules (oracle/UB): `#define RUN_SCENARIO(s,n) TEST(s,n)` plus
# `RUN_SCENARIO(Foo,Bar){...}` used to bypass all of them. FIXTURE_BYPASS_RE
# only catches the `<name>_TEST` spelling.
MACRO_TEST_RE = re.compile(
    r"#define\s+\w+\s*\([^\n]*\)\s*(?:\\\s*\n\s*)*"
    r"(?:TEST|TEST_F|TEST_P|TYPED_TEST|TYPED_TEST_P)\s*\(",
    re.MULTILINE,
)
TEST_START_RE = re.compile(
    # TEST_P/TYPED_TEST(_P) must be covered too: leaving them out made the
    # parameterized form a one-word bypass around every oracle/UB rule.
    r"\b(?:TEST|TEST_F|TEST_P|TYPED_TEST|TYPED_TEST_P)\s*\([^)]*\)\s*\{|"
    # The ut_ parameter list allows one level of nested parentheses so
    # function-pointer parameters (`int (*fn)(struct dev *)`) still match.
    r"\bvoid\s+ut_[A-Za-z0-9_]+\s*\((?:[^()]|\([^()]*\))*\)\s*\{",
    re.MULTILINE,
)
UNDEFINED_BEHAVIOR_RE = re.compile(
    r"undefined behavior|behavior\s+is\s+undefined|technically undefined|\bOOB\b|out[- ]of[- ]bounds",
    re.IGNORECASE,
)
WARNING_DISABLE_RE = re.compile(r"(?<![A-Za-z0-9_])-w(?![A-Za-z0-9_])")
STATIC_LIBRARY_RE = re.compile(
    r"add_library\s*\((?P<body>.*?)\)", re.IGNORECASE | re.DOTALL
)
NON_POD_STUB_STATE_RE = re.compile(
    r"\bstd::(?:map|unordered_map|mutex|recursive_mutex|vector|string|list|deque|set|unordered_set)\b"
)
ALLOWED_INVENTORY_EXCLUSION_CODES = frozenset(
    {
        "generated",
        "hardware_only",
        "heavy_dependency",
        "not_applicable",
        "platform_glue",
        "third_party",
    }
)
SCANNED_SUFFIXES = {".c", ".cc", ".cpp", ".cxx", ".h", ".hpp", ".cmake"}


@dataclass(frozen=True)
class QualityIssue:
    code: str
    path: Path
    line: int
    message: str


@dataclass(frozen=True)
class SourceSnapshot:
    roots: tuple[Path, ...]
    hashes: dict[Path, str]


@dataclass(frozen=True)
class SourceChanges:
    added: list[Path]
    deleted: list[Path]
    modified: list[Path]

    @property
    def clean(self) -> bool:
        return not (self.added or self.deleted or self.modified)


def _line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _is_preprocessor_logical_line(text: str, offset: int) -> bool:
    line_start = text.rfind("\n", 0, offset) + 1
    if text[line_start:offset].lstrip().startswith("#"):
        return True

    while line_start > 0:
        previous_end = line_start - 1
        previous_start = text.rfind("\n", 0, previous_end) + 1
        previous_line = text[previous_start:previous_end]
        if not previous_line.rstrip().endswith("\\"):
            return False
        if previous_line.lstrip().startswith("#"):
            return True
        line_start = previous_start
    return False


def _raw_string_end(text: str, i: int) -> int | None:
    """End offset (exclusive) of the C++11 raw string literal opening at `i`.

    `text[i]` must be the `"` of a `R"delimiter(...)delimiter"` literal with
    an optional `u8`/`u`/`U`/`L` encoding prefix at a token boundary and a
    delimiter of 0-16 characters. Returns `len(text)` for an unterminated raw
    string, None when the quote is not a raw-string opener. Raw content is
    verbatim: embedded quotes and backslashes never terminate or escape it
    (R4-3) -- pre-fix, `R"(")"` re-opened masking at the closing quote and
    swallowed the rest of the test body, braces included.
    """
    if i < 1 or text[i] != '"' or text[i - 1] != "R":
        return None
    start = i - 1
    if start >= 2 and text[start - 2 : start] == "u8":
        start -= 2
    elif start >= 1 and text[start - 1] in "uUL":
        start -= 1
    if start > 0 and (text[start - 1].isalnum() or text[start - 1] == "_"):
        return None  # prefix not at a token boundary (e.g. myVarR"...")
    n = len(text)
    j = i + 1
    while j < n and text[j] != "(" and j - (i + 1) < 16:
        j += 1
    if j >= n or text[j] != "(":
        return None  # no delimiter-terminating '(' within the 16-char limit
    delimiter = text[i + 1 : j]
    terminator = f'){delimiter}"'
    end = text.find(terminator, j + 1)
    return n if end == -1 else end + len(terminator)


def _is_digit_separator(text: str, i: int) -> bool:
    """True when the apostrophe at `text[i]` is a C++14 digit separator (R5-3).

    A separator only exists INSIDE a numeric literal, and a numeric literal
    starts with a digit: trace the token immediately before the apostrophe
    back to its boundary (alphanumerics, underscores and earlier separators
    of the same literal) and require its first character to be 0-9, with hex
    digits on both sides of the apostrophe (1'000, 0xFF'FF'FF, 0b1'1,
    1.000'1).  Encoding prefixes u8/u/U/L and identifiers never start with a
    digit, so the C++17 char literal u8'a' - where both the '8' before the
    OPENING quote and the 'a' after it are hex digits, and the old
    both-sides-only check (R3-4) misjudged the opening quote as a separator,
    letting the CLOSING quote start char-literal masking that swallowed the
    test body - is now correctly masked as a char literal.
    """
    n = len(text)
    if not (0 < i < n - 1) or text[i] != "'":
        return False
    if text[i - 1] not in _HEX_DIGITS or text[i + 1] not in _HEX_DIGITS:
        return False
    start = i - 1
    while start > 0:
        prev = text[start - 1]
        if prev.isalnum() or prev in "_'":
            start -= 1
        else:
            break
    return text[start] in "0123456789"


def _mask_comments_and_strings(text: str) -> str:
    """Blank out comment and string/char-literal content.

    Offsets and newlines are preserved exactly, so line numbers computed on the
    masked text match the original file and raw/masked slices stay aligned.
    Assertion-like tokens inside comments ("pseudo-assertions") or log strings
    are therefore invisible to oracle detection and to the weak-test detectors,
    while UNDEFINED_BEHAVIOR_RE keeps running on the raw text on purpose.
    C++11 raw string literals (R4-3) and C++14 digit separators (R3-4,
    refined by the R5-3 preceding-token traceback so u8'a' char literals are
    never misjudged as separators) are recognized so they cannot corrupt the
    surrounding mask.
    """
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        pair = text[i : i + 2]
        if pair == "//":
            end = text.find("\n", i)
            end = n if end == -1 else end
            out.append(" " * (end - i))
            i = end
        elif pair == "/*":
            end = text.find("*/", i + 2)
            end = n if end == -1 else end + 2
            out.append("".join("\n" if c == "\n" else " " for c in text[i:end]))
            i = end
        elif (raw_end := _raw_string_end(text, i)) is not None:
            out.append("".join("\n" if c == "\n" else " "
                               for c in text[i:raw_end]))
            i = raw_end
        elif text[i] in "\"'":
            quote = text[i]
            if _is_digit_separator(text, i):
                # C++14 digit separator (1'000, 0xFF'FF, 0b1'1): the
                # apostrophe sits between two digits of a numeric literal and
                # does NOT start a char literal. Masking it as a literal would
                # swallow every assertion and closing brace up to the next
                # apostrophe, hiding whole test bodies from the detectors.
                # The preceding-token traceback keeps u8'a' (and u/U/L
                # prefixed literals, and identifiers ending in a hex digit)
                # out of this branch: only digit-started numeric literals may
                # contain separators (R5-3).
                out.append(quote)
                i += 1
                continue
            out.append(quote)
            i += 1
            while i < n and text[i] != quote:
                char = text[i]
                if char == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    out.append(" ")
                    out.append("\n" if nxt == "\n" else " ")
                    i += 2
                    continue
                out.append("\n" if char == "\n" else " ")
                i += 1
            if i < n:
                out.append(quote)
                i += 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def _call_arguments(text: str, open_paren: int) -> tuple[list[str], int]:
    """Split top-level comma arguments of the call starting at open_paren.

    Returns (args, close_index); ([], -1) when the parens are unbalanced.
    """
    depth = 0
    args: list[str] = []
    start = open_paren + 1
    for i in range(open_paren, len(text)):
        char = text[i]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                args.append(text[start:i])
                return args, i
        elif char == "," and depth == 1:
            args.append(text[start:i])
            start = i + 1
    return [], -1


# Call sites inside an assertion expression: a member call obj.method( /
# obj->method( or a free-function call name(. The lookbehind keeps member
# accesses from also matching as free calls (".method(" / "->method(").
_ASSERT_CALL_SITE_RE = re.compile(
    r"(?<![\w.>])(?P<obj>[A-Za-z_]\w*)\s*(?:->|\.)\s*(?P<method>[A-Za-z_]\w*)\s*\("
    r"|(?<![\w.>])(?P<func>[A-Za-z_]\w*)\s*\("
)


def _strip_unmocked_call_args(span: str, mocked_functions: set[str],
                              mocked_methods: dict[str, set]) -> str:
    """Blank the argument spans of calls to NON-mocked functions/methods (R4-2).

    A mocked call nested inside the arguments of a real (unmocked) SUT call
    is an INPUT handed to the SUT, not what the assertion observes:
    EXPECT_EQ(driver_init(get_device()), 0) verifies driver_init and must
    pass. A mocked call at the expression top level or behind operators /
    casts -- EXPECT_EQ(get_device(), 0), EXPECT_TRUE(!mock_obj.is_closed()),
    EXPECT_EQ(get_device(helper()), 0) -- stays visible and is still flagged.
    """
    chars = list(span)
    for match in _ASSERT_CALL_SITE_RE.finditer(span):
        if match.group("obj") is not None:
            mocked = match.group("method") in mocked_methods.get(
                match.group("obj"), ())
        else:
            mocked = match.group("func") in mocked_functions
        if mocked or match.group("func") in {"int", "bool", "long", "short", "float", "double", "char", "unsigned", "signed", "size_t"}:
            continue
        open_paren = match.end() - 1
        if all(c in " \n" for c in chars[match.start():open_paren]):
            continue  # already hidden inside a stripped outer call
        _args, close = _call_arguments(span, open_paren)
        if close < 0:
            continue  # unbalanced parens: leave untouched
        for k in range(open_paren + 1, close):
            if chars[k] != "\n":
                chars[k] = " "
    return "".join(chars)


def _strip_comments(text: str, *, cmake: bool = False) -> str:
    """Return text with comments removed, newlines preserved.

    The per-test rules (oracle presence, weak-assertion detectors, sut-mocked)
    run on `_mask_comments_and_strings` output; this stripper is kept for the
    CMake `warnings-disabled` check (`cmake=True` strips `#` comments), where
    a "-w" mentioned in a comment (e.g. a "do not add -w" rule) must not fail
    the gate. Line numbers are preserved (block comments collapse to their
    newline count), so issue locations computed on the stripped text stay
    valid; column positions are not.
    """
    out: list[str] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        two = text[index : index + 2]
        if not cmake and two == "//":
            newline = text.find("\n", index)
            if newline == -1:
                break
            index = newline - 1
        elif not cmake and two == "/*":
            end = text.find("*/", index + 2)
            if end == -1:
                block = text[index + 2 :]
                end = length
            else:
                block = text[index + 2 : end]
            out.append(block.count("\n") * "\n" or " ")
            index = end + 2
            continue
        elif cmake and char == "#":
            newline = text.find("\n", index)
            if newline == -1:
                break
            index = newline - 1
        elif char == '"' or char == "'":
            quote = char
            out.append(char)
            index += 1
            while index < length:
                out.append(text[index])
                if text[index] == "\\":
                    index += 1
                    if index < length:
                        out.append(text[index])
                elif text[index] == quote:
                    break
                index += 1
        else:
            out.append(char)
        index += 1
    return "".join(out)


def _iter_braced_blocks(text: str) -> Iterable[tuple[int, int, str]]:
    """Yield (test_start_offset, body_start_offset, body) per test body.

    Callers pass the comment/string-masked text: braces inside strings or
    comments are already blanked, so a plain depth counter finds the true
    block end (a "{" inside a string used to keep the depth from ever
    returning to zero, silently skipping the whole test).
    """
    for match in TEST_START_RE.finditer(text):
        if _is_preprocessor_logical_line(text, match.start()):
            continue
        open_brace = match.end() - 1
        depth = 0
        for index in range(open_brace, len(text)):
            char = text[index]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    yield match.start(), open_brace + 1, text[open_brace + 1 : index]
                    break


def _mock_setup_context(text: str, offset: int, body: str) -> str:
    """Follow same-file helper calls and the selected fixture's SetUp.

    This lexical gate does not resolve C++ inheritance or other translation
    units; those remain review obligations. Never mix unrelated fixture mocks.
    """
    def block(start):
        depth = 1
        for end in range(start + 1, len(text)):
            depth += (text[end] == '{') - (text[end] == '}')
            if not depth:
                return end
        return start

    classes = [(m.group(1), m.end() - 1, block(m.end() - 1))
               for m in re.finditer(r'\b(?:class|struct)\s+(\w+)[^;{}]*\{', text)]
    fixture_match = re.match(r'TEST_[FP]\s*\(\s*(\w+)', text[offset:])
    fixture = fixture_match.group(1) if fixture_match else None
    functions = {}
    for m in re.finditer(r'\b(?:(\w+)::)?(\w+)\s*\([^;{}]*\)\s*(?:const\s*)?(?:override\s*)?\{', text):
        owner = m.group(1) or next((name for name, start, end in classes
                                   if start < m.start() < end), None)
        if owner is not None and owner != fixture:
            continue
        name = m.group(2)
        if name in ('TEST', 'TEST_F', 'TEST_P', 'if', 'for', 'while', 'switch'):
            continue
        functions.setdefault(name, []).append(text[m.end():block(m.end() - 1)])
    pending = list(re.findall(r'\b(\w+)\s*\(', body))
    if fixture:
        pending += ['SetUp', 'SetUpTestSuite']
    seen, contexts = set(), []
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        for helper in functions.get(name, []):
            contexts.append(helper)
            pending.extend(re.findall(r'\b(\w+)\s*\(', helper))
    return '\n'.join(contexts)


def _scan_file(
    path: Path, callback_variables: set[str] | None = None
) -> list[QualityIssue]:
    text = path.read_text(encoding="utf-8", errors="replace")
    issues: list[QualityIssue] = []
    callback_variables = callback_variables or set()

    for match in CAPTURING_LAMBDA_RE.finditer(text):
        if match.group("name") not in callback_variables:
            continue
        issues.append(
            QualityIssue(
                "capturing-lambda-callback",
                path.resolve(),
                _line_number(text, match.start()),
                "capturing lambda assigned to callback; use a trampoline or MockCPP invoke",
            )
        )

    fixture_match = FIXTURE_BYPASS_RE.search(text)
    if fixture_match and ("::testing::Test" in text or "DEF_" in text):
        issues.append(
            QualityIssue(
                "fixture-bypassed",
                path.resolve(),
                _line_number(text, fixture_match.start()),
                "fixture registration expands to TEST instead of TEST_F",
            )
        )

    macro_match = MACRO_TEST_RE.search(text)
    if macro_match:
        issues.append(
            QualityIssue(
                "macro-wrapped-test",
                path.resolve(),
                _line_number(text, macro_match.start()),
                "macro expands to a TEST registration; per-test rules cannot see its bodies",
            )
        )

    if path.name == "CMakeLists.txt" or path.suffix == ".cmake":
        reads_source = re.search(r"file\s*\(\s*READ[^\n]*(?:\.c|SRC_FILENAME)", text, re.I)
        rewrites = re.search(r"string\s*\(\s*REPLACE", text, re.I)
        writes_copy = re.search(r"file\s*\(\s*WRITE", text, re.I)
        if "patch_source_file" in text or (reads_source and rewrites and writes_copy):
            offset = text.find("patch_source_file")
            issues.append(
                QualityIssue(
                    "source-rewrite",
                    path.resolve(),
                    _line_number(text, max(offset, 0)),
                    "build configuration rewrites a production source copy",
                )
            )

    if path.name == "CMakeLists.txt" or path.suffix == ".cmake":
        # Search the comment-stripped text: "-w" mentioned in a comment
        # (e.g. a "do not add -w" rule) used to fail the gate.
        cmake_text = _strip_comments(text, cmake=True)
        warning_match = WARNING_DISABLE_RE.search(cmake_text)
        if warning_match:
            issues.append(
                QualityIssue(
                    "warnings-disabled",
                    path.resolve(),
                    _line_number(cmake_text, warning_match.start()),
                    "build configuration disables all compiler warnings with -w",
                )
            )

        for library_match in STATIC_LIBRARY_RE.finditer(text):
            body = library_match.group("body")
            lowered = body.casefold()
            is_static_c_library = "static" in lowered and ".c" in lowered
            is_test_support = any(
                token in lowered for token in ("stub", "mock", "test_support")
            )
            production_hint = any(
                token in lowered
                for token in (
                    "source_root",
                    "src_root",
                    "src_dir",
                    "kernel",
                    "driver",
                    "production",
                    "under_test",
                )
            )
            if is_static_c_library and production_hint and not is_test_support:
                issues.append(
                    QualityIssue(
                        "production-source-static-library",
                        path.resolve(),
                        _line_number(text, library_match.start()),
                        "production C source is hidden behind a static test library",
                    )
                )

    if any("stub" in part.casefold() for part in path.parts):
        non_pod_match = NON_POD_STUB_STATE_RE.search(text)
        if non_pod_match:
            issues.append(
                QualityIssue(
                    "non-pod-stub-state",
                    path.resolve(),
                    _line_number(text, non_pod_match.start()),
                    "C-compatible stub state embeds a non-trivial C++ standard-library type",
                )
            )

    # Weak-assertion detectors (WF-06): scan comment/string-masked text so
    # pseudo-assertions in comments neither satisfy nor trip the oracle checks.
    masked = _mask_comments_and_strings(text)

    for match in TAUTOLOGICAL_ASSERT_RE.finditer(masked):
        polarity = match.group("polarity")
        value = match.group("value")
        tautological = (polarity == "TRUE" and value in ("true", "1")) or (
            polarity == "FALSE" and value in ("false", "0")
        )
        if not tautological:
            continue
        issues.append(
            QualityIssue(
                "tautological-assertion",
                path.resolve(),
                _line_number(masked, match.start()),
                f"{match.group(0).strip()} asserts a constant; it verifies no "
                "observable behavior of the code under test",
            )
        )

    for match in SELF_COMPARE_ASSERT_RE.finditer(masked):
        args, close = _call_arguments(masked, match.end() - 1)
        if close < 0 or len(args) < 2:
            continue
        left = re.sub(r"\s+", "", args[0])
        right = re.sub(r"\s+", "", args[1])
        if left != right or not left:
            continue
        if not (
            SELF_COMPARE_SAFE_ARG_RE.match(left) and SELF_COMPARE_SAFE_ARG_RE.match(right)
        ):
            # Call expressions (EXPECT_EQ(f(), f())) remain legal determinism checks.
            continue
        issues.append(
            QualityIssue(
                "self-comparison",
                path.resolve(),
                _line_number(masked, match.start()),
                f"assertion compares '{left}' with itself; there is no independent "
                "expectation (expected value must not come from the same expression)",
            )
        )

    for offset, body_start, masked_body in _iter_braced_blocks(masked):
        # Masking preserves offsets, so the raw body sits at the same span.
        raw_body = text[body_start : body_start + len(masked_body)]
        masked_has_oracle = bool(ORACLE_RE.search(masked_body))
        if not masked_has_oracle:
            if ORACLE_RE.search(raw_body):
                issues.append(
                    QualityIssue(
                        "commented-oracle",
                        path.resolve(),
                        _line_number(text, offset),
                        "assertion macros appear only inside comments/strings; "
                        "the test body has no executable oracle",
                    )
                )
            issues.append(
                QualityIssue(
                    "missing-oracle",
                    path.resolve(),
                    _line_number(text, offset),
                    "test has no explicit assertion or verified mock expectation",
                )
            )
        if UNDEFINED_BEHAVIOR_RE.search(raw_body):
            issues.append(
                QualityIssue(
                    "declared-undefined-behavior",
                    path.resolve(),
                    _line_number(text, offset),
                    "test explicitly relies on undefined or out-of-bounds behavior",
                )
            )

        # Mocked-and-asserted pairing: mocking a function/method and then
        # asserting on a call to that same mocked target observes the mock,
        # not the SUT. MOCKER'd free functions match bare calls (member calls
        # like sut.kmalloc() are a different function). EXPECT_CALL'd methods
        # match only calls on the SAME mock object (obj.method() / obj->method()):
        # a SUT method sharing the mocked dependency's name -- EXPECT_CALL(dep,
        # Init()) with EXPECT_EQ(sut.Init(), 0) -- is legal dependency mocking
        # and must not be flagged. Mocked calls nested in the arguments of an
        # UNMOCKED (real SUT) call are inputs to the SUT, not the observed
        # target, and are stripped before matching (R4-2).
        mock_context = masked_body + _mock_setup_context(masked, offset, masked_body)
        mocked_functions = {m.group("name") for m in MOCKER_RE.finditer(mock_context)}
        mocked_methods = {}
        for m in EXPECT_CALL_METHOD_RE.finditer(mock_context):
            mocked_methods.setdefault(m.group("obj"), set()).add(m.group("name"))
        if mocked_functions or mocked_methods:
            for assert_match in PLAIN_ASSERT_RE.finditer(masked_body):
                args, close = _call_arguments(masked_body, assert_match.end() - 1)
                if close < 0:
                    continue
                # Propagate a bounded set of mock identities, never expand RHS text.
                # A member token (s.size / s->size / ns::size) is not a local alias.
                aliases = {}
                def observed_mocks(expression):
                    span = _strip_unmocked_call_args(expression, mocked_functions, mocked_methods)
                    found = set()
                    for name in mocked_functions:
                        if re.search(rf"(?<![\w.>:]){re.escape(name)}\s*\(", span):
                            found.add(name + "()")
                    for obj, names in mocked_methods.items():
                        for name in names:
                            if re.search(rf"\b{re.escape(obj)}\s*(?:->|\.)\s*{re.escape(name)}\s*\(", span):
                                found.add(obj + "." + name + "()")
                    for token in re.finditer(r"(?<![\w.>:])\b[A-Za-z_]\w*\b", span):
                        if re.search(r'(?:\.|->|::)\s*$', span[:token.start()]):
                            continue
                        found.update(aliases.get(token.group(), ()))
                    return found
                for assignment in re.finditer(r"(?<![\w.>:])\b([A-Za-z_]\w*)\s*=(?!=)\s*([^;]+);", masked_body[:assert_match.start()]):
                    if re.search(r'(?:\.|->|::)\s*$', masked_body[:assignment.start()]):
                        continue
                    aliases[assignment.group(1)] = observed_mocks(assignment.group(2))
                span = " ".join(sorted(observed_mocks(masked_body[assert_match.end():close])))
                flagged = None
                for name in sorted(mocked_functions):
                    if re.search(rf"(?<![\w.>]){re.escape(name)}\s*\(", span):
                        flagged = (
                            f"test mocks '{name}' and asserts on '{name}(...)'"
                        )
                        break
                if flagged is None:
                    for obj in sorted(mocked_methods):
                        for name in sorted(mocked_methods[obj]):
                            if re.search(
                                rf"\b{re.escape(obj)}\s*(?:->|\.)\s*"
                                rf"{re.escape(name)}\s*\(",
                                span,
                            ):
                                flagged = (
                                    f"test mocks '{obj}.{name}' and asserts on "
                                    f"'{obj}.{name}(...)'"
                                )
                                break
                        if flagged is not None:
                            break
                if flagged is not None:
                    issues.append(
                        QualityIssue(
                            "sut-mocked",
                            path.resolve(),
                            _line_number(
                                masked, body_start + assert_match.start()
                            ),
                            flagged + ": it verifies the mock itself, "
                            "not real behavior",
                        )
                    )

    return issues


def _function_pointer_variables(paths: Iterable[Path]) -> set[str]:
    texts = [path.read_text(encoding="utf-8", errors="replace") for path in paths]
    aliases: set[str] = set()
    for text in texts:
        aliases.update(
            match.group("name") for match in FUNCTION_POINTER_TYPEDEF_RE.finditer(text)
        )
        aliases.update(
            match.group("name") for match in FUNCTION_POINTER_USING_RE.finditer(text)
        )

    variables: set[str] = set()
    for text in texts:
        variables.update(
            match.group("name") for match in DIRECT_FUNCTION_POINTER_RE.finditer(text)
        )
        for alias in aliases:
            declaration = re.compile(
                rf"\b{re.escape(alias)}\s+(?P<name>[A-Za-z_]\w*)\s*(?:;|=)"
            )
            variables.update(
                match.group("name") for match in declaration.finditer(text)
            )
    return variables


def scan_tree(root: Path) -> list[QualityIssue]:
    root = Path(root)
    paths = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if path.name == "CMakeLists.txt" or path.suffix.lower() in SCANNED_SUFFIXES:
            paths.append(path)
    paths = sorted(paths)
    callback_variables = _function_pointer_variables(paths)
    issues = [
        issue for path in paths for issue in _scan_file(path, callback_variables)
    ]
    return sorted(issues, key=lambda item: (str(item.path), item.line, item.code))


def validate_source_file_inventory(
    workspace: Path,
    source_roots: Iterable[Path],
    test_plan: Path,
    *,
    require_complete: bool = False,
    required_verification_ids: Iterable[str] = (),
    require_delta_scenario: bool = False,
) -> list[QualityIssue]:
    """Validate that every production C source has an explicit disposition."""
    import json

    workspace = Path(workspace).resolve()
    plan_path = Path(test_plan)
    if not plan_path.is_absolute():
        plan_path = workspace / plan_path
    plan_path = plan_path.resolve()
    issues: list[QualityIssue] = []

    def add(code: str, message: str, path: Path = plan_path) -> None:
        issues.append(QualityIssue(code, path, 1, message))

    def workspace_key(value: str | Path) -> str | None:
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = workspace / candidate
        try:
            return candidate.resolve().relative_to(workspace).as_posix()
        except ValueError:
            return None

    expected: set[str] = set()
    for root in source_roots:
        resolved = Path(root)
        if not resolved.is_absolute():
            resolved = workspace / resolved
        resolved = resolved.resolve()
        if not resolved.exists():
            add("inventory-missing-root", f"source root does not exist: {resolved}")
            continue
        try:
            resolved.relative_to(workspace)
        except ValueError:
            add("inventory-root-outside-workspace", f"source root is outside workspace: {resolved}")
            continue
        candidates = [resolved] if resolved.is_file() else resolved.rglob("*.c")
        for source in candidates:
            if source.is_file() and source.suffix == ".c":
                expected.add(source.resolve().relative_to(workspace).as_posix())

    if not expected:
        add("inventory-no-sources", "source roots contain no production C files")

    try:
        payload = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        add("inventory-invalid-plan", f"cannot read test plan: {error}")
        return issues

    records = payload.get("source_file_inventory")
    if not isinstance(records, list):
        add("inventory-schema", "source_file_inventory must be a list")
        return issues

    cases = payload.get("cases")
    if not isinstance(cases, list):
        add("inventory-schema", "cases must be a list")
        return issues
    known_case_ids = {
        item.get("id")
        for item in cases
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    if require_delta_scenario:
        # pre-dev RED: every case must reference an expected-new-behavior
        # scenario from the delta spec, otherwise a failed case cannot be
        # attributed to unimplemented behavior (crash/environment failures
        # would count as RED otherwise).
        for item in cases:
            if not isinstance(item, dict):
                continue
            case_id = item.get("id", "<unnamed>")
            scenario = item.get("delta_scenario")
            if not isinstance(scenario, str) or not scenario.strip():
                add(
                    "case-missing-delta-scenario",
                    f"pre-dev case must reference a delta spec scenario id: {case_id}",
                )
    required_ids = set(required_verification_ids)
    mapped_verification_ids: set[str] = set()
    by_path: dict[str, list[dict]] = {}
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("path"), str):
            add("inventory-schema", "each inventory record needs a string path")
            continue
        if Path(record["path"]).is_absolute():
            add("inventory-absolute-path", f"inventory path must be workspace-relative: {record['path']}")
            continue
        key = workspace_key(record["path"])
        if key is None:
            add("inventory-path-outside-workspace", f"inventory path escapes workspace: {record['path']}")
            continue
        by_path.setdefault(key, []).append(record)

    for key in sorted(expected - set(by_path)):
        add("inventory-missing-source", f"production source is not inventoried: {key}")
    for key in sorted(set(by_path) - expected):
        add("inventory-unknown-source", f"inventory path is not an enumerated production source: {key}")
    for key, matching in sorted(by_path.items()):
        if len(matching) > 1:
            add("inventory-duplicate-source", f"production source has duplicate records: {key}")

        record = matching[0]
        disposition = record.get("disposition")
        if disposition not in {"planned", "covered", "excluded"}:
            add("inventory-invalid-disposition", f"invalid disposition for {key}: {disposition!r}")
            continue
        if disposition == "planned":
            if require_complete:
                add("inventory-incomplete", f"planned source remains at final gate: {key}")
            continue

        if disposition == "covered":
            required_lists = ("test_files", "case_ids", "verification_ids", "evidence")
            if any(
                not isinstance(record.get(field), list)
                or not record[field]
                or not all(
                    isinstance(value, str) and value.strip()
                    for value in record[field]
                )
                for field in required_lists
            ):
                add("inventory-covered-metadata", f"covered source lacks test_files/case_ids/verification_ids/evidence: {key}")
                continue
            unknown_cases = set(record["case_ids"]) - known_case_ids
            for case_id in sorted(unknown_cases):
                add("inventory-unknown-case-id", f"covered source references unknown case id: {case_id}")
            if required_ids:
                unknown_verifications = set(record["verification_ids"]) - required_ids
                for verification_id in sorted(unknown_verifications):
                    add(
                        "inventory-unknown-verification-id",
                        f"covered source references unknown verification id: {verification_id}",
                    )
                mapped_verification_ids.update(set(record["verification_ids"]) & required_ids)
            for test_file in record["test_files"]:
                test_key = workspace_key(test_file) if isinstance(test_file, str) else None
                if test_key is None or not (workspace / test_key).is_file():
                    add("inventory-missing-test-file", f"covered source references missing test file: {test_file!r}")
            for evidence in record["evidence"]:
                evidence_key = workspace_key(evidence) if isinstance(evidence, str) else None
                if evidence_key is None or not (workspace / evidence_key).is_file():
                    add("inventory-missing-evidence", f"covered source references missing evidence: {evidence!r}")
            continue

        exclusion = record.get("exclusion")
        if not isinstance(exclusion, dict):
            add("inventory-exclusion-metadata", f"excluded source lacks structured exclusion: {key}")
            continue
        code = exclusion.get("code")
        reason = exclusion.get("reason")
        evidence = exclusion.get("evidence")
        if code not in ALLOWED_INVENTORY_EXCLUSION_CODES:
            add("inventory-invalid-exclusion-code", f"unsupported exclusion code for {key}: {code!r}")
        if not isinstance(reason, str) or not reason.strip() or not isinstance(evidence, list) or not evidence:
            add("inventory-exclusion-metadata", f"excluded source lacks reason or evidence: {key}")
            continue
        for item in evidence:
            evidence_key = workspace_key(item) if isinstance(item, str) else None
            if evidence_key is None or not (workspace / evidence_key).is_file():
                add("inventory-missing-evidence", f"excluded source references missing evidence: {item!r}")

    if require_complete:
        for verification_id in sorted(required_ids - mapped_verification_ids):
            add(
                "inventory-unmapped-verification",
                f"required verification has no covered source mapping: {verification_id}",
            )
    return sorted(issues, key=lambda item: (item.code, item.message))

def _source_files(roots: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    for root in roots:
        resolved = Path(root).resolve()
        if resolved.is_file():
            files.append(resolved)
        elif resolved.is_dir():
            files.extend(path.resolve() for path in resolved.rglob("*") if path.is_file())
    return sorted(set(files))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot_sources(roots: Iterable[Path]) -> SourceSnapshot:
    resolved_roots = tuple(Path(root).resolve() for root in roots)
    hashes = {path: _sha256(path) for path in _source_files(resolved_roots)}
    return SourceSnapshot(resolved_roots, hashes)


def compare_source_snapshot(snapshot: SourceSnapshot) -> SourceChanges:
    current = {path: _sha256(path) for path in _source_files(snapshot.roots)}
    before_paths = set(snapshot.hashes)
    current_paths = set(current)
    return SourceChanges(
        added=sorted(current_paths - before_paths),
        deleted=sorted(before_paths - current_paths),
        modified=sorted(
            path
            for path in before_paths & current_paths
            if snapshot.hashes[path] != current[path]
        ),
    )


def missing_tools(
    names: Iterable[str],
    *,
    which: Callable[[str], str | None] = shutil.which,
) -> list[str]:
    return [name for name in names if not which(name)]


def _write_snapshot(snapshot: SourceSnapshot, output: Path) -> None:
    import json

    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "roots": [str(path) for path in snapshot.roots],
        "hashes": {str(path): digest for path, digest in snapshot.hashes.items()},
    }
    output.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _read_snapshot(path: Path) -> SourceSnapshot:
    import json

    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if payload.get("version") != 1:
        raise ValueError("unsupported source snapshot version")
    roots = tuple(Path(value).resolve() for value in payload["roots"])
    hashes = {
        Path(value).resolve(): digest for value, digest in payload["hashes"].items()
    }
    return SourceSnapshot(roots, hashes)


def _print_source_changes(changes: SourceChanges) -> None:
    for label, paths in (
        ("ADDED", changes.added),
        ("DELETED", changes.deleted),
        ("MODIFIED", changes.modified),
    ):
        for path in paths:
            print(f"{label}: {path}")


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan_parser = subparsers.add_parser("scan")
    scan_parser.add_argument("--test-root", required=True, type=Path)

    snapshot_parser = subparsers.add_parser("snapshot")
    snapshot_parser.add_argument(
        "--source-root", action="append", required=True, type=Path
    )
    snapshot_parser.add_argument("--output", required=True, type=Path)

    check_parser = subparsers.add_parser("check-source")
    check_parser.add_argument("--snapshot", required=True, type=Path)

    preflight_parser = subparsers.add_parser("preflight")
    preflight_parser.add_argument("--tool", action="append", required=True)

    inventory_parser = subparsers.add_parser("inventory")
    inventory_parser.add_argument("--workspace", required=True, type=Path)
    inventory_parser.add_argument(
        "--source-root", action="append", required=True, type=Path
    )
    inventory_parser.add_argument("--test-plan", required=True, type=Path)
    inventory_parser.add_argument("--require-complete", action="store_true")
    inventory_parser.add_argument(
        "--required-verification-id", action="append", required=True
    )
    inventory_parser.add_argument(
        "--require-delta-scenario",
        action="store_true",
        help="pre-dev RED: every case must reference a delta spec scenario id",
    )
    args = parser.parse_args(argv)
    if args.command == "scan":
        issues = scan_tree(args.test_root)
        for issue in issues:
            print(f"{issue.path}:{issue.line}: {issue.code}: {issue.message}")
        return 1 if issues else 0

    if args.command == "snapshot":
        _write_snapshot(snapshot_sources(args.source_root), args.output)
        return 0

    if args.command == "check-source":
        changes = compare_source_snapshot(_read_snapshot(args.snapshot))
        _print_source_changes(changes)
        return 0 if changes.clean else 1

    if args.command == "inventory":
        issues = validate_source_file_inventory(
            args.workspace,
            args.source_root,
            args.test_plan,
            require_complete=args.require_complete,
            required_verification_ids=args.required_verification_id,
            require_delta_scenario=args.require_delta_scenario,
        )
        for issue in issues:
            print(f"{issue.path}:{issue.line}: {issue.code}: {issue.message}")
        return 1 if issues else 0

    if args.command == "preflight":
        absent = missing_tools(args.tool)
        for tool in absent:
            print(f"MISSING_TOOL: {tool}")
        return 1 if absent else 0

    parser.error(f"unhandled command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
