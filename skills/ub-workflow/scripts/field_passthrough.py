# SPDX-License-Identifier: MulanPSL-2.0
"""Assertions for downstream observations of string-keyed configuration maps."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from typing import Any


def _same_value(left: Any, right: Any) -> bool:
    # Python considers False, 0 and 0.0 equal even inside lists and dicts.
    if isinstance(left, Mapping):
        return (isinstance(right, Mapping) and left.keys() == right.keys()
                and all(_same_value(left[k], right[k]) for k in left))
    if type(left) is not type(right):
        return False
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(
            _same_value(a, b) for a, b in zip(left, right)
        )
    return left == right


def assert_passthrough(expected: Mapping[str, Any], observed: Mapping[str, Any]) -> None:
    """Compare a pre-call snapshot with the actual downstream field map.

    The caller resolves absence and defaults per contract. Missing observations
    are never interpreted as empty maps. Diagnostics omit field values.
    """
    for name, fields in (("expected", expected), ("observed", observed)):
        if not isinstance(fields, Mapping) or not all(isinstance(k, str) for k in fields):
            raise AssertionError(f"{name} must be a string-keyed mapping")
    missing = expected.keys() - observed.keys()
    extra = observed.keys() - expected.keys()
    changed = [k for k in expected.keys() & observed.keys()
               if not _same_value(expected[k], observed[k])]
    if missing or extra or changed:
        raise AssertionError(
            f"field mismatch: missing={sorted(missing)!r}, extra={sorted(extra)!r}, "
            f"changed={sorted(changed)!r}"
        )


def check_field_subsets(
    sample: Mapping[str, Any],
    observe: Callable[[dict[str, Any]], Mapping[str, Any]],
) -> None:
    """Probe independent optional fields with full, singleton and omit-one maps.

    observe must invoke the interface and return the downstream observation.
    Test empty, omitted, constrained and rejected inputs separately.
    """
    if not isinstance(sample, Mapping) or not sample:
        raise ValueError("a nonempty field sample is required")

    def probe(fields: dict[str, Any]) -> None:
        # Never let in-place changes to the request rewrite the oracle.
        assert_passthrough(fields, observe(deepcopy(fields)))

    probe(dict(sample))
    if len(sample) > 1:
        for key, value in sample.items():
            probe({key: value})
    if len(sample) > 2:
        for omitted in sample:
            probe({key: value for key, value in sample.items() if key != omitted})
