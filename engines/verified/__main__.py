# SPDX-License-Identifier: MulanPSL-2.0
"""Bounded UTF-8 JSON input. Exit 3 on blocked, incomplete or stale requests."""
import sys

from .contract import MAX_INPUT, canonical, parse
from .service import execute, problem


def main():
    if len(sys.argv) != 2:
        return 2
    workflow = sys.argv[1]
    try:
        payload = parse(sys.stdin.buffer.read(MAX_INPUT + 1))
        report = execute(workflow, payload)
    except (ValueError, RecursionError):
        report = problem(workflow, "invalid JSON request")
    sys.stdout.buffer.write(canonical(report) + b"\n")
    return 0 if report["status"] == "passed" else 3


if __name__ == "__main__":
    sys.exit(main())
