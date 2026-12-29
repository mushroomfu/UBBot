# SPDX-License-Identifier: MulanPSL-2.0
"""Typed, revision-scoped evidence. A source and its interpretation are separate."""
from __future__ import annotations

import hashlib
import json
import re

SCHEMA = "ubbot-facts/v1"
MAX_INPUT = 1024 * 1024


class Invalid(ValueError):
    """Unsupported or incomplete input. No decision may be substituted."""


class Stale(Invalid):
    """A previous binding cannot be applied to this snapshot."""


def require(test, reason):
    if not test:
        raise Invalid(reason)


def obj(data, keys=(), optional=()):
    require(type(data) is dict and all(type(k) is str for k in data), "object required")
    if keys or optional:
        require(set(keys) <= data.keys() <= set(keys) | set(optional),
                "expected fields " + ", ".join(keys) + " (optional " + ", ".join(optional) + ")")
    return data


def items(values, limit=128, *, empty=False):
    require(type(values) is list and (empty or values) and len(values) <= limit, "invalid array length")
    return values


def label(value, length=160):
    require(type(value) is str and 0 < len(value) <= length and value.strip() == value
            and value.isprintable(), "nonempty printable label required")
    return value


def integer(value, low=0, high=2**63 - 1):
    require(type(value) is int and low <= value <= high, "invalid integer or integer out of range")
    return value


def raw_hash(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def digest(value):
    return raw_hash(canonical(value))


def parse(raw):
    def unique(pairs):
        fields = dict(pairs)
        require(len(fields) == len(pairs), "duplicate field")
        return fields

    def reject(token):
        raise Invalid("only integer JSON numbers are supported")

    require(len(raw) <= MAX_INPUT, "input too large")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                      parse_float=reject, parse_constant=reject)


def check_json(value, depth=0):
    require(depth <= 24, "input nested too deeply")
    if type(value) is dict:
        for v in obj(value).values():
            check_json(v, depth + 1)
    elif type(value) is list:
        for v in value:
            check_json(v, depth + 1)
    else:
        require(value is None or type(value) in (int, str, bool), "strict JSON values required")


def bind(request, roles):
    obj(request, ("schema", "subject", "revision", "operation", "records"), ("basis",))
    require(request["schema"] == SCHEMA, "unsupported evidence schema")
    label(request["subject"])
    revision = label(request["revision"])
    if "basis" in request:
        basis = obj(request["basis"], ("commit", "patch_sha256"))
        require(re.fullmatch(r"[a-f0-9]{40}", label(basis["commit"])) and
                re.fullmatch(r"[a-f0-9]{64}", label(basis["patch_sha256"])), "invalid change basis")
    ids = set()
    chosen = {}
    for record in items(request["records"], 256):
        obj(record, ("id", "role", "revision", "source"), ("value",))
        rid = label(record["id"])
        require(rid not in ids, "duplicate evidence identifier")
        ids.add(rid)
        role = label(record["role"])
        require(role in (*roles, "context"), "unexpected evidence role")
        source = record["source"]
        require(type(source) is str and source.strip(), "source missing")
        if "value" in record:
            obj(record["value"])
        if label(record["revision"]) != revision or role == "context":
            continue
        require(role not in chosen, "ambiguous current evidence for " + role)
        chosen[role] = record
    require(set(chosen) == set(roles), "missing current evidence for " + ", ".join(sorted(set(roles) - chosen.keys())))
    # Canonical role order is independent of fetch order and user-provided IDs.
    records = [chosen[role] for role in roles]
    bindings = [dict(id=r["id"], role=r["role"], revision=revision,
                     interpretation="supplied" if "value" in r else "source_json",
                     source_sha256=raw_hash(r["source"].encode()), record_sha256=digest(r))
                for r in records]
    normalized = []
    for record in records:
        if "value" not in record:
            value = obj(parse(record["source"].encode()))
            check_json(value)
            record = dict(record, value=value)
        normalized.append(record)
    return normalized, bindings
