# SPDX-License-Identifier: MulanPSL-2.0
"""Check the published W01 summary and, optionally, its original local evidence.

This is an offline integrity check. It never executes archived commands, extracts
builds, asks a model for an answer, or substitutes for the independent evaluator.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUMMARY = ROOT / "docs/testing/w01-summary.json"
CORE = ("dsh", "opencode", "claude", "codex")
EXTENDED = ("zcode", "kimi", "agy")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def positive(value):
    return type(value) is int and value > 0


def verify_summary(report):
    require(report["schema"] == "ubbot-w01-summary/v1", "summary format")
    require(report["workflow"] == "W01" and report["arm"] == "enabled"
            and report["scope"] == "public-preview" and report["official"] is False, "scope")
    require(report["reasoning_effort"] == "high" and report["fallback"] is False, "model policy")
    require(report["model"] == "DeepSeek V4.1 Flash" and report["grader"] == "V6.24"
            and report["served"] == "volcengine/deepseek-v4.1-flash", "recorded model or grader")
    limits = report["limits"]
    require(limits == {"token_limit": 350000, "timeout_seconds": 420}, "case limits")
    for key in ("grader_sha256", "evidence_sha256", "build_receipts_sha256"):
        require(re.fullmatch("[0-9a-f]{64}", report[key]), key)
    clients = report["clients"]
    require(set(clients) == set(CORE + EXTENDED) and report["probes"] == 7, "client coverage")
    rows, totals = report["cases"], report["totals"]
    expected = {(client, f"TASK-P1-{task:03d}") for client in clients
                for task in (range(1, 8) if client in CORE else (2, 4, 5, 7))}
    require(len(rows) == len(expected) == 40 and
            {(r["client"], r["task"]) for r in rows} == expected, "task coverage")
    for r in rows:
        require(r["first"] is True and r["strict"] is True and
                type(r["attempts"]) is int and r["attempts"] == 1, "first attempt")
        require(positive(r["tokens"]) and r["tokens"] <= limits["token_limit"], "token limit")
        require(positive(r["elapsed_ms"]) and r["elapsed_ms"] <= limits["timeout_seconds"] * 1000,
                "time limit")
        require(positive(r["behavior_total"]) and r["behavior_passed"] == r["behavior_total"]
                and positive(r["tool_roundtrips"]), "behavior or tool evidence")
    for client, data in clients.items():
        local = [r for r in rows if r["client"] == client]
        require(data["version"] and data["planned"] == data["first"] == data["strict"] == len(local),
                "client result")
        for key in ("tokens", "elapsed_ms"):
            require(data[key] == sum(r[key] for r in local), f"client {key}")
    require(totals["planned"] == totals["attempts"] == totals["first"] == totals["strict"] == 40,
            "cohort size")
    for key in ("tokens", "elapsed_ms", "behavior_passed", "behavior_total", "tool_roundtrips"):
        require(totals[key] == sum(r[key] for r in rows), key)
    require(totals["held"] == 0 and totals["tokens"] ==
            totals["input_including_cache"] + totals["output_including_reasoning"], "usage")
    require(totals["total_tokens"] == totals["tokens"] + totals["probe_tokens"] +
            totals["health_tokens"], "total usage")
    require(positive(totals["requests"]) and totals["requests"] >= len(rows)
            and positive(totals["wall_ms"]) and totals["wall_ms"] <= totals["elapsed_ms"], "timing")
    native = report["native"]
    require(0 < native["groups"] <= len(rows) and
            native["configurations"] == native["passed"] >= native["groups"], "build coverage")


def check_builds(payload, report):
    """Read the existing receipt tar in memory. No binary artifact is required."""
    require(sha(payload) == report["build_receipts_sha256"], "native receipt digest")
    files = {}
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        for item in archive:
            require(item.isfile() and item.name not in files and item.size <= 8 * 1024**2,
                    "invalid receipt member")
            files[item.name] = archive.extractfile(item).read()
    audit = json.loads(files.pop("audit.json"))
    require({name: sha(data) for name, data in files.items()} == audit["manifest"], "receipt contents")
    groups = audit["groups"]
    require(len(groups) == report["native"]["groups"] and len(audit["records"]) == 40, "build groups")
    expected = {(key, step, config) for key, group in groups.items()
                for step in range(1, len(group["step_trees"]) + 1) for config in group["configs"]}
    require(len(expected) == len(audit["rows"]) == report["native"]["passed"], "configuration count")
    for row in audit["rows"]:
        identity = (row["group"], row["step"], row["config"])
        require(identity in expected and row["status"] == "PASS", "unexpected build")
        expected.remove(identity)
        tree = groups[row["group"]]["step_trees"][row["step"] - 1]
        result = json.loads(files[row["source"]])
        require(result["status"] == "PASS" and result["config"] == row["config"]
                and row["tree"] == tree, "build identity")
        folder = row["source"].rsplit("/", 1)[0] + "/"
        if "config_sha256" in result:
            require(result["replay"]["observed_tree"] == tree, "kernel source tree")
            require(sha(files[folder + "kernel.config"]) == result["config_sha256"], "kernel config")
            require(sha(files[folder + "build.log"]) == result["log"]["sha256"], "kernel log")
        else:
            require(result["verified_tree"] == tree, "userspace source tree")
            for name in ("CMakeCache.txt", "compile_commands.json", "effective.json", "build.log"):
                require(sha(files[folder + name]) == result["files"][name], "userspace evidence")
        require(result["commands"], "missing command")
        for command in result["commands"]:
            code = command.get("returncode", command.get("exit_code"))
            require(command["argv"] and type(code) is int and code == 0, "command result")
        require(len(result["artifacts"]) == row["artifacts"] > 0, "missing artifact metadata")
        size = 0
        for artifact in result["artifacts"].values():
            length = artifact.get("bytes", artifact.get("size"))
            require(positive(length) and re.fullmatch("[0-9a-f]{64}", artifact["sha256"]),
                    "artifact metadata")
            size += length
        require(size == row["size"], "artifact sizes")


def verify_archive(path, report):
    """Use only a byte-identical, pre-registered evidence bundle."""
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024**2), b""):
            digest.update(block)
        require(digest.hexdigest() == report["evidence_sha256"], "evidence digest")
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            names = archive.namelist()
            require(len(names) == len(set(names)), "duplicate member")
            matches = [name for name in names if name.endswith("/review/enabled/coverage.json")]
            require(len(matches) == 1, "missing original grades")
            prefix = matches[0].removesuffix("review/enabled/coverage.json")
            require(sha(archive.read(prefix + "grader-lock.json")) == report["grader_sha256"],
                    "grader lock")
            rows = json.loads(archive.read(matches[0]))
            public = {(r["client"], r["task"]): r for r in report["cases"]}
            require(len(rows) == len(public) and len({r["session"] for r in rows}) == len(rows),
                    "unique sessions")
            for row in rows:
                key = (row["client"], row["task"])
                require(key in public and row["arm"] == "candidate", "assignment")
                item = public.pop(key)
                require(row["first_strict"] == item["first"] and row["ms"] == item["elapsed_ms"],
                        "first result or elapsed time")
                for field in ("attempts", "strict", "tokens", "tool_roundtrips",
                              "behavior_total", "behavior_passed"):
                    require(row[field] == item[field], field)
                require(all(row[k] for k in ("compiled", "quality", "valid", "roles", "ack",
                                             "model", "terminal_meter", "switch")), "original checks")
                raw = prefix + row["raw"] + "/"
                require(sha(archive.read(raw + "answer.txt")) == row["answer_sha256"], "raw answer")
                require(json.loads(archive.read(raw + "workflow.json"))["enabled"] is True, "workflow")
            check_builds(archive.read(prefix + "proof/snapshot1/receipts.tgz"), report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Optional original lightweight evidence ZIP")
    args = parser.parse_args()
    try:
        report = json.loads(SUMMARY.read_bytes())
        verify_summary(report)
        if args.archive:
            verify_archive(args.archive, report)
    except (ValueError, TypeError, OSError, KeyError, zipfile.BadZipFile, tarfile.TarError) as exc:
        parser.error(str(exc))
    scope = "summary and local evidence" if args.archive else "summary only"
    print(f"{report['batch']} W01: verified {scope}, 7 clients, 40 first-attempt passes.")


if __name__ == "__main__":
    main()
