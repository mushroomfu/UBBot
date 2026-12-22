# SPDX-License-Identifier: MulanPSL-2.0
"""Check the exported test records with the Python standard library, offline."""
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def rows(name):
    with (HERE / name).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def require(condition, description):
    if not condition:
        raise ValueError(description)


def main():
    baseline = json.loads((HERE / "baseline.json").read_bytes())
    slots = rows("pilot-slots.csv")
    rounds = rows("pilot-rounds.csv")
    expected = {(client, task) for client in baseline["pilot"]["clients"]
                for task in ("echo", "tool", "W01", "W02", "W03", "W04", "W05")}
    require(len(expected) == 49, "unexpected plan")
    require({int(r["round"]) for r in rounds} == set(range(1, 33)) - {5, 13, 14}, "round list")
    require(len(rounds) == 29 and len(slots) == 49 * len(rounds), "slot count")
    for row in rounds:
        n = int(row["round"])
        group = [s for s in slots if int(s["round"]) == n]
        require(len(group) == 49 and {(s["client"], s["task"]) for s in group} == expected,
                f"R{n} has missing or duplicated slots")
        status = Counter(s["first"] for s in group)
        totals = {
            "dispatched": 49 - status["not_dispatched"],
            "probes": status["probe_ok"],
            "scored": status["pass"] + status["fail"],
            "first_pass": status["pass"],
            "v616_pass": sum(s["v616"] == "pass" for s in group),
            "tokens": sum(int(s["tokens"] or 0) for s in group),
            "client_ms": sum(int(s["duration_ms"] or 0) for s in group),
        }
        for key, value in totals.items():
            require(int(row[key]) == value, f"R{n}: {key}")
        if 25 <= n <= 32:
            require(all(s["first"] == s["v616"] for s in group if s["task"].startswith("W")),
                    f"R{n} first grade overwritten")
    fixed = [s for s in slots if int(s["round"]) <= 4 and s["task"].startswith("W")]
    require(len(fixed) == 140, "fixed corpus")
    for kind, expectation in (("v5", 92), ("initial_v6", 101), ("v616", 90)):
        require(sum(s[kind] == "pass" for s in fixed) == expectation, kind)
    current = [s for s in slots if 25 <= int(s["round"]) <= 31 and s["task"].startswith("W")]
    require(len(current) == 245 and sum(s["first"] == "pass" for s in current) == 225,
            "R25-R31 first grades")
    require(all(item["upstream_status"] == 429 and not item["model_replies"]
                for item in baseline["pilot"]["blocked_r33"]), "R33 probe records")
    tests = rows("local-tests.csv")
    check = json.loads((HERE / "local-checks.json").read_bytes())
    require(len(tests) == len({r["test"] for r in tests}) == check["tests_run"], "local test count")
    require(dict(Counter(t["result"] for t in tests)) == check["results"], "local test status")
    for name, digest in check["records_sha256"].items():
        require(Path(name).name == name and hashlib.sha256((HERE / name).read_bytes()).hexdigest() == digest,
                f"record digest mismatch for {name}")
    print(f"Verified {len(rounds)} round summaries, {len(slots)} planned slots and {len(tests)} local test results.")


if __name__ == "__main__":
    main()
