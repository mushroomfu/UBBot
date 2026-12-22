# SPDX-License-Identifier: MulanPSL-2.0
"""Section 3.5 Public Acceptance Fixture: CLI tool with duration_ms output column."""


def format_csv_row(name: str, duration_ms: int) -> dict:
    return {"task": name, "duration_ms": duration_ms}
