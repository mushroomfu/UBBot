# SPDX-License-Identifier: MulanPSL-2.0
"""Bounded preflight of a proposed source edit against the supplied snapshot.

This advisory neither compiles nor modifies files. Missing symbols in a sparse
snapshot still require a check against the actual dependency in the real build.
"""
from __future__ import annotations

from collections import Counter
import re


def _code(text):
    return re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
                  ' ', text, flags=re.S)


def _names(text):
    return set(re.findall(r"\b[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+\b", text))


def _case_results(text):
    # Only straight-line groups with a single symbolic return. Ignore groups
    # with a computation, conditional, macro invocation or nested block.
    label = r"case\s+([A-Z][A-Z0-9_]+)\s*:"
    pattern = re.compile(r"\b((?:case\s+[A-Z][A-Z0-9_]+\s*:\s*)+)return\s+([A-Z][A-Z0-9_]+)\s*;")
    for group in pattern.finditer(text):
        for item in re.findall(label, group[1]):
            yield item, group[2]


def _new_family_aliases(before, after):
    """Flag a new alias only if at least two old families establish a mapping."""
    original = Counter(_case_results(before))
    new = Counter(_case_results(after)) - original
    if not new:
        return
    # A symbolic result suffix of two or more components must occur between
    # a stable identifier prefix and a stable member suffix on both old rows.
    prefixes = {}
    for symbol, result in original:
        bits = result.split("_")
        for i in range(1, len(bits) - 1):
            tag = "_".join(bits[i:])
            base, sep, member = symbol.partition("_" + tag + "_")
            if sep and base and member:
                key = (base, member, "_".join(bits[:i]))
                prefixes.setdefault(key, {})[result] = tag
    seen = set()
    for symbol, result in new:
        for (base, member, destination), mapping in prefixes.items():
            if len(mapping) < 2 or result not in mapping:
                continue
            if not (symbol.startswith(base + "_") and symbol.endswith("_" + member)):
                continue
            tag = symbol[len(base) + 1: -len(member) - 1]
            pair = (base, tag, result)
            if not tag or tag == mapping[result] or pair in seen:
                continue
            seen.add(pair)
            yield symbol, result


def inspect_changes(before, after, public_sources):
    """Accept dictionaries of full source strings and an iterable of public text."""
    if not isinstance(before, dict) or not isinstance(after, dict) or set(before) != set(after):
        raise ValueError("Expected the same changed paths before and after.")
    issues = []
    changed = {}
    new_names = set()
    defined = set()
    for name, new in after.items():
        old = before[name]
        if not all(isinstance(item, str) for item in (old, new, name)):
            raise ValueError("Source buffers and paths must be text.")
        if not name.endswith((".c", ".h", ".cc", ".hpp")) or old == new:
            continue
        src, dst = _code(old), _code(new)
        for symbol, result in _new_family_aliases(src, dst):
            issues.append(dict(path=name, level="warning", code="family_alias",
                               message=f"Verify that {symbol} should share {result} with another family. Check the result declarations and compare the new family, existing families and the default case."))
        names = _names(dst) - _names(src)
        new_names.update(names)
        changed[name] = names
        defined.update(re.findall(r"^\s*#\s*define\s+([A-Z][A-Z0-9_]+)", dst, re.M))
        for enum in re.findall(r"\benum\s*(?:\w+)?\s*\{([^{}]*)\}", dst):
            defined.update(_names(enum))
        # A tokenizer loop should consume the existing cursor after the first
        # iteration. Re-evaluating with the original input can restart parsing.
        opener = re.compile(r"\bwhile\s*\([^;{}]*?\bstrtok_r\s*\(\s*([A-Za-z_]\w*)\s*,[^{};]*?\{")
        prior = Counter(m.group(1) for m in opener.finditer(src))
        for found in opener.finditer(dst):
            var = found.group(1)
            if var == "NULL":
                continue
            if prior[var]:
                prior[var] -= 1
                continue
            depth = 1
            end = found.end()
            for pos in range(end, len(dst)):
                depth += (dst[pos] == "{") - (dst[pos] == "}")
                if depth == 0:
                    end = pos
                    break
            body = dst[found.end():end]
            if depth != 0 or re.search(r"\b" + re.escape(var) + r"\s*=(?!=)", body):
                continue
            issues.append(dict(path=name, level="warning", code="tokenizer_restart",
                               message=f"Check that {var} advances before the second iteration. Trace a valid input through two tokens and verify loop termination."))
    unknown = new_names - defined
    for text in public_sources:
        if not unknown:
            break
        unknown.difference_update(_names(_code(text)))
    for path, names in changed.items():
        for symbol in sorted(names & unknown):
            issues.append(dict(path=path, code="unseen_symbol", level="warning",
                               message=f"Verify the declaration of {symbol} in the actual headers and configuration. It was absent from the supplied snapshot."))
    return issues
