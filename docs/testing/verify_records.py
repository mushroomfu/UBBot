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
    continuation = json.loads((HERE / "pilot-continuation.json").read_bytes())
    last = continuation["first_accepted"]
    require(last >= 33, "missing continuation")
    require(continuation["suite"] == baseline["pilot"]["suite"] and
            continuation["grade"] == baseline["pilot"]["verifier"] == "V6.16" and
            continuation["route"] == baseline["pilot"]["requested"] and
            continuation["served"] == baseline["pilot"]["served"] and
            continuation["effort"] == "high" and continuation["fallback"] is False,
            "model or suite changed")
    for name, count in (("pilot-slots.csv", 1421), ("pilot-rounds.csv", 29)):
        prefix = b"".join((HERE / name).read_bytes().splitlines(keepends=True)[:count + 1])
        require(hashlib.sha256(prefix).hexdigest() == continuation["original_csv_sha256"][name],
                f"historical rows changed in {name}")
    require(len(continuation["r33_before_dispatch"]) == 3 and
            all(x["http"] == 429 and x["replies"] == x["tokens"] == 0
                for x in continuation["r33_before_dispatch"]), "pre-dispatch evidence")
    resumed = continuation["rounds"]
    require([r["round"] for r in resumed] == list(range(33, last + 1)), "continuation list")
    require(len({r["grader"] for r in resumed}) == len({r["source"] for r in resumed}) == 1,
            "grader or workflow changed")
    require([int(r["round"]) for r in rounds if r["accepted"] == "1"] == [last], "single accepted round")
    expected = {(client, task) for client in baseline["pilot"]["clients"]
                for task in ("echo", "tool", "W01", "W02", "W03", "W04", "W05")}
    require(len(expected) == 49, "unexpected plan")
    require({int(r["round"]) for r in rounds} == set(range(1, last + 1)) - {5, 13, 14}, "round list")
    require(len(rounds) == 29 + last - 32 and len(slots) == 49 * len(rounds), "slot count")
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
        if n >= 25:
            require(all(s["first"] == s["v616"] for s in group if s["task"].startswith("W")),
                    f"R{n} first grade overwritten")
        if n >= 33:
            evidence = resumed[n - 33]
            require(evidence["sessions"] == 49 and evidence["returns"] == int(row["check_returns"])
                    and evidence["model_responses"] == int(row["matched_responses"]), f"R{n} counts")
        if n == last:
            require(evidence["triggers"] == evidence["returns"] == status["pass"] == 35
                    and status["probe_ok"] == 14 and evidence["audit"]
                    and evidence["model_responses"] == evidence["events"] >= 49
                    and row["metering_complete"] == "1" and continuation["tool_calls"] >= 35,
                    "incomplete acceptance")
            for slot in group:
                require(slot["attempts"] == "1" and int(slot["tokens"]) > 0 and int(slot["duration_ms"]) > 0,
                        "attempt or usage mismatch")
                if slot["task"].startswith("W"):
                    require(slot["workflow_seen"] == "1" and len(bytes.fromhex(slot["answer_sha256"])) == 32,
                            "missing workflow evidence")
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
