#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""U22 Public Interface Compatibility Baseline Runner (§8.9).

Freezes and verifies the 4 public interface categories promised within major version 1:
1. CLI commands and exit codes (0=ok, 1=failure, 2=usage, 3=blocked)
2. Public workflow & skill IDs and legacy aliases (W03 never adds standalone entrypoint)
3. User global & project configuration schema, precedence, explicit disable, and rollback
4. Machine-readable report schema (`ubbot-report-v1`) backward-compatible reader
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

UBBOT_ROOT = Path(__file__).resolve().parents[2]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.report_schema import build_report, make_step_record, validate_report


def run_ubbot(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["node", str(UBBOT_ROOT / "bin" / "ubbot.js"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def legacy_v1_report_reader(report: dict[str, Any]) -> dict[str, Any]:
    """Unmodified v1 consumer: reads published fields and ignores unknown optional keys."""
    assert report["format"] == "ubbot-report-v1"
    status = report["status"]
    assert status in {"passed", "failed", "blocked", "not_run", "not_applicable", "stale"}
    # Never treat unverified states as passed
    is_verified_pass = status == "passed" and len(report["unverified_items"]) == 0
    return {
        "workflow_id": str(report["workflow_id"]),
        "assessment_id": str(report["assessment_id"]),
        "change_id": str(report["change_id"]),
        "verified_pass": is_verified_pass,
        "status": status,
        "findings_count": len(report["findings"]),
    }


def verify_u22_baseline() -> dict[str, Any]:
    results: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as td:
        home = Path(td) / "home"
        proj = Path(td) / "proj"
        proj.mkdir()

        # 1. CLI commands & exit codes
        r_help = run_ubbot("--help")
        assert r_help.returncode == 0
        r_usage = run_ubbot("--unknown-flag")
        assert r_usage.returncode == 2
        r_blk = run_ubbot("doctor", "--home", str(home), "--json")
        assert r_blk.returncode == 3
        r_inst = run_ubbot("install", "--home", str(home), "--json")
        assert r_inst.returncode == 0
        r_bad = run_ubbot("resolve-id", "nonexistent-id-xyz", "--json")
        assert r_bad.returncode == 1
        results["cli_and_exit_codes"] = "passed"

        # 2. Public IDs & aliases
        for query, expected_id in [
            ("ub-workflow", "ub-workflow"),
            ("ub_dev_entry", "ub-workflow"),
            ("ub-entry", "ub-workflow"),
            ("code-review", "code-review"),
            ("W03", "code-review"),
            ("kdebug", "kdebug"),
            ("community-delivery", "community-delivery"),
            ("ub-patch-generate", "ub-patch"),
            ("ub-patch-validate", "ub-patch"),
            ("kernel-verify", "ub-compile"),
            ("kernel-deploy-and-reset", "ub-deploy"),
            ("init_after_ISO_install", "init-after-iso-install"),
        ]:
            r = run_ubbot("resolve-id", query, "--json")
            assert r.returncode == 0, f"failed resolve-id {query}: {r.stdout} {r.stderr}"
            data = json.loads(r.stdout)
            assert data["id"] == expected_id
            if query == "W03":
                assert data["standalone_entrypoint"] is False
                assert data["action"] == "recheck"
        results["public_ids_and_aliases"] = "passed"

        # 3. User/project config schema precedence & version pinning
        run_ubbot("enable", "code-review", "--home", str(home), "--json")
        run_ubbot("disable", "code-review", "--home", str(home), "--project", str(proj), "--json")
        r_st = run_ubbot("status", "--home", str(home), "--project", str(proj), "--json")
        assert r_st.returncode == 0
        st = json.loads(r_st.stdout)
        assert "code-review" not in st["effective_config"]["enabled_workflows"]
        assert st["effective_config"]["workflow_sources"]["code-review"] == "project_disabled"
        results["config_schema_and_precedence"] = "passed"

        # 4. Machine-readable report backward-compatible reader (with extra optional fields)
        sha = "a" * 40
        r_pass = build_report(
            workflow_id="code-review",
            assessment_id="W02",
            change_id="u22-pass",
            repo_commits={"demo": sha},
            steps=[make_step_record("review", "passed", receipt={"command": "check", "exit_code": 0, "env_summary": {}})],
        )
        r_pass["future_optional_minor_field"] = {"note": "ignored by v1 reader"}
        assert validate_report(r_pass) == []
        parsed_pass = legacy_v1_report_reader(r_pass)
        assert parsed_pass["verified_pass"] is True

        r_not_run = build_report(
            workflow_id="ub-workflow",
            assessment_id="W01",
            change_id="u22-notrun",
            repo_commits={"demo": sha},
            steps=[make_step_record("test", "not_run", reason="no board")],
        )
        parsed_nr = legacy_v1_report_reader(r_not_run)
        assert parsed_nr["verified_pass"] is False
        assert parsed_nr["status"] == "not_run"

        r_stale = build_report(
            workflow_id="ub-workflow",
            assessment_id="W01",
            change_id="u22-stale",
            repo_commits={"demo": sha},
            steps=[make_step_record("compile", "stale")],
        )
        parsed_st = legacy_v1_report_reader(r_stale)
        assert parsed_st["verified_pass"] is False
        assert parsed_st["status"] == "stale"
        results["report_schema_reader"] = "passed"

    return {"baseline": "U22-v1-candidate", "ok": True, "checks": results}


if __name__ == "__main__":
    print(json.dumps(verify_u22_baseline(), ensure_ascii=False, indent=2))
