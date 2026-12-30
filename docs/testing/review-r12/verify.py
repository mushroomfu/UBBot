# SPDX-License-Identifier: MulanPSL-2.0
"""Validate the public R12 tables offline. Does not load answers or score a task."""
import csv
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
DIGESTS = {
    "rounds.csv": "277f7b974183df25e25e1c7ec039791848734653770437e41dfa1a0f6455471b",
    "public.csv": "a4ec4fd0c35534fd4469c10861702d3f8e24a52ada2cad73f25c4d86bd6bdc16",
}
BATCHES = ["S02"] + [f"R{i:02d}" for i in range(1, 13)]
FLOWS = {"W02": range(8, 15), "W03": range(15, 22)}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read_table(name):
    data = (HERE / name).read_bytes().replace(b"\r\n", b"\n")
    require(sha256(data).hexdigest() == DIGESTS[name], name + " snapshot changed")
    with (HERE / name).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def total(rows, key):
    return sum(int(row[key] or 0) for row in rows)


def main():
    rounds, public = read_table("rounds.csv"), read_table("public.csv")
    require(len(rounds) == 26 and len(public) == 182, "record count")
    for batch in BATCHES:
        size = 7 if batch in {"R01", "R03", "R06"} else 10
        for flow, case_numbers in FLOWS.items():
            rows = [r for r in public if r["batch"] == batch and r["workflow"] == flow]
            summary, = [r for r in rounds if r["batch"] == batch and r["workflow"] == flow]
            label = f"{batch}/{flow}"
            require(int(summary["planned"]) == size, label)
            require({r["public_id"] for r in rows} ==
                    {f"TASK-P1-{n:03d}" for n in case_numbers} and len(rows) == 7, label)
            require(int(summary["input_tokens"]) + int(summary["output_tokens"]) ==
                    int(summary["tokens"]), label)
            require(0 <= int(summary["cached_input"]) <= int(summary["input_tokens"]), label)
            require(0 <= int(summary["reasoning_output"]) <= int(summary["output_tokens"]), label)
            require(all((r["candidate"] == "") == (batch == "S02") for r in rows + [summary]),
                    label + " missing first score")
            for r in rows:
                submitted = int(r["submitted"])
                require(submitted in (0, 1) and (not r["replay_r12"]) == (submitted == 0), label)
                for key in ("v624", "candidate", "replay_r12"):
                    require(0 <= int(r[key] or 0) <= submitted, label + " " + key)
                cap = 200000 if flow == "W02" else 350000
                require(int(r["tokens"]) + int(r["reserved"]) <= cap, label + " budget")
                require(int(r["elapsed_ms"]) <= 300000, label + " elapsed")
            other = int(summary["submitted"]) - total(rows, "submitted")
            require(0 <= other <= size - 7, label + " submissions")
            for key in ("v624", "candidate", "replay_r12"):
                require(0 <= int(summary[key] or 0) - total(rows, key) <= other, label + " " + key)
            for key in ("tokens", "reserved", "elapsed_ms"):
                delta = int(summary[key]) - total(rows, key)
                require(delta == 0 if size == 7 else delta >= 0, label + " " + key)
    review = [r for r in rounds if r["batch"] != "S02"]
    latest = [r for r in review if r["batch"] == "R12"]
    keys = ("planned", "submitted", "v624", "candidate", "tokens", "reserved", "elapsed_ms")
    require([total(review, k) for k in keys] == [222, 214, 63, 73, 21921420, 443021, 19188853],
            "history mismatch")
    require([total(latest, k) for k in keys] == [20, 18, 8, 10, 1659884, 115555, 1675171],
            "R12 mismatch")
    print("Verified 26 workflow summaries and 182 public records. R12: 18/20 submitted, "
          "8/20 V6.24, 10/20 first candidate score.")


if __name__ == "__main__":
    main()
