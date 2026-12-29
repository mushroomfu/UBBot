# SPDX-License-Identifier: MulanPSL-2.0
"""Independent comparison of path implementations, requirements and observations."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from .contract import Invalid, canonical, digest, integer, items, label, obj, parse, require
from .integers import Domain, HIGH, LOW, difference


def _paths(paths):
    require(1 <= len(obj(paths)) <= 32, "invalid path count")
    for name, text in paths.items():
        label(name)
        require(text is None or (type(text) is str and text.strip()), "invalid path description")
    return sorted(paths)


def bounded(review, observations):
    obj(review, ("domain", "specification", "paths"))
    obj(observations, ("samples",))
    domain = Domain(review["domain"])
    spec = domain.compile(review["specification"])
    paths = review["paths"]
    names = _paths(paths)
    visible = {k: domain.compile(paths[k]) for k in names if paths[k] is not None}
    # Check the specification even when there is no visible implementation.
    if not visible:
        for point in domain:
            spec(point)
    checks = {name: difference(domain, spec, fn) for name, fn in visible.items()}
    seen, observed = {}, []
    violated = any(c["differences"] for c in checks.values())
    for sample in items(observations["samples"], 512, empty=True):
        obj(sample, ("input", "actual"), ("expected",))
        point = sample["input"]
        domain.validate(point)
        expected = spec(point)
        if "expected" in sample:
            require(integer(sample["expected"], LOW, HIGH) == expected, "conflicting expected value")
        actual = obj(sample["actual"])
        require(actual and actual.keys() <= paths.keys(), "unrecognized or empty measurement")
        mismatches = []
        for name, measurement in actual.items():
            integer(measurement, LOW, HIGH)
            key = (name, canonical(point))
            require(seen.setdefault(key, measurement) == measurement, "contradictory measurements")
            if name in visible:
                require(visible[name](point) == measurement, "measurement conflicts with implementation")
            if measurement != expected:
                mismatches.append(name)
                violated = True
        observed.append(dict(input=point, expected=expected, actual=actual, mismatches=sorted(mismatches)))
    missing = sorted(paths.keys() - visible.keys())
    decision = "violated" if violated else "insufficient" if missing else "satisfied"
    return dict(fields=dict(decision=decision),
                trace=dict(scope="exhaustive", domain=review["domain"], paths=checks,
                           missing=missing, observations=observed))


def recorded(review, observations):
    """A witnessed violation is conclusive. A passing example is never a proof."""
    obj(review, ("requirement", "paths"))
    require(type(review["requirement"]) is str and review["requirement"].strip(), "missing requirement")
    names = _paths(review["paths"])
    obj(observations, ("samples",))
    missing = [name for name in names if review["paths"][name] is None]
    seen, witnesses, checked = {}, [], []
    for sample in items(observations["samples"], 512):
        obj(sample, ("input", "expected", "actual"))
        point = label(sample["input"], 2048)
        expected = label(sample["expected"], 2048)
        actual = obj(sample["actual"])
        require(actual.keys() <= review["paths"].keys(), "unknown path in record")
        require(seen.setdefault(point, expected) == expected, "conflicting expectations")
        for name, output in actual.items():
            label(output, 2048)
            require(seen.setdefault((point, name), output) == output, "conflicting observations")
            check = dict(path=name, input=point, expected=expected, actual=output)
            checked.append(check)
            if expected != output:
                witnesses.append(check)
    return dict(fields=dict(decision="violated" if witnesses else "insufficient"),
                trace=dict(scope="observations_only", missing=missing, observations=checked,
                           witnesses=witnesses, full_spec_checked=False))


def compute(payload):
    obj(payload, ("operation", "review", "observations", "binding"))
    operation = payload["operation"]
    require(operation in ("recheck", "observations"), "unsupported recheck")
    operation_fn = bounded if operation == "recheck" else recorded
    return dict(binding=digest(payload), result=operation_fn(payload["review"], payload["observations"]))


def isolated(operation, records, binding):
    """Never pass a proposed conclusion or the host's import path to the worker."""
    payload = dict(operation=operation, review=records[0]["value"],
                   observations=records[1]["value"], binding=binding)
    try:
        child = subprocess.run([sys.executable, "-E", "-s", "-S", "-B", "-m",
                                "engines.verified.recheck"], cwd=Path(__file__).resolve().parents[2],
                               input=canonical(payload), capture_output=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Invalid("independent recheck unavailable") from exc
    if child.returncode == 3:
        raise Invalid(child.stderr.decode("utf-8", errors="replace")[:256])
    require(child.returncode == 0, "independent recheck failed")
    response = obj(parse(child.stdout), ("binding", "result"))
    require(response["binding"] == digest(payload), "mismatched worker receipt")
    result = response["result"]
    result["trace"]["worker"] = dict(module=__name__, input_sha256=response["binding"],
                                     separate_process=True, exit_code=child.returncode)
    return result


if __name__ == "__main__":
    from .contract import MAX_INPUT

    try:
        sys.stdout.buffer.write(canonical(compute(parse(sys.stdin.buffer.read(MAX_INPUT + 1)))))
    except (ValueError, RecursionError) as error:
        sys.stderr.write(str(error))
        sys.exit(3)
