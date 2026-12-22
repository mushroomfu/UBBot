# SPDX-License-Identifier: MulanPSL-2.0
"""Tests for P07 / W04 KDebug progressive troubleshooting."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

UBBOT_ROOT = Path(__file__).resolve().parents[1]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.kdebug_runner import ProgressiveEvidenceOracle, triage_incident
from engines.report_schema import validate_report


class TestP07KDebug(unittest.TestCase):
    def setUp(self) -> None:
        self.sha = "c" * 40

    def test_known_root_cause_progressive_and_w01_handoff(self) -> None:
        oracle = ProgressiveEvidenceOracle({
            "normal_shutdown_timeline": {"useful": True, "branch": "kdebug-perf", "module": "UDMA", "eliminates": ["bios_power_delay"]},
            "slow_shutdown_timeline": {
                "useful": True,
                "branch": "kdebug-code",
                "module": "UDMA",
                "root_cause_signal": "udma_shutdown_wait_timeout",
                "confidence": 0.95,
                "rationale": "Stage udma_uninit blocked 18s compared to 0.2s in normal control",
            },
        })
        rep = triage_incident(
            change_id="w04-udma-1",
            source_commit=self.sha,
            initial_symptom={"module": "UDMA", "summary": "reboot time increased under same load"},
            oracle=oracle,
            requested_artifacts=["normal_shutdown_timeline", "slow_shutdown_timeline"],
        )
        self.assertEqual(validate_report(rep), [])
        self.assertEqual(rep["metadata"]["verdict"], "known_root_cause")
        self.assertEqual(rep["findings"][0]["top1_cause"], "udma_shutdown_wait_timeout")
        self.assertIsNotNone(rep["metadata"]["handoff_to_w01"])
        self.assertEqual(rep["metadata"]["handoff_to_w01"]["target_module"], "UDMA")

    def test_insufficient_evidence_restraint(self) -> None:
        oracle = ProgressiveEvidenceOracle({
            "generic_timeout_log": {
                "useful": True,
                "module": "UBASE",
                "missing_key_evidence": ["mailbox_phase_trace"],
            }
        })
        rep = triage_incident(
            change_id="w04-ubase-insufficient",
            source_commit=self.sha,
            initial_symptom={"module": "UBASE", "summary": "mailbox timeout"},
            oracle=oracle,
            requested_artifacts=["generic_timeout_log"],
        )
        self.assertEqual(rep["metadata"]["verdict"], "insufficient_evidence")
        self.assertIn("mailbox_phase_trace", rep["findings"][0]["missing_evidence"])
        self.assertIsNone(rep["metadata"]["handoff_to_w01"])

    def test_normal_fluctuation_baseline_tolerance(self) -> None:
        oracle = ProgressiveEvidenceOracle({"sample_series": {"useful": True, "module": "UMMU"}})
        rep = triage_incident(
            change_id="w04-normal-fluct",
            source_commit=self.sha,
            initial_symptom={"module": "UMMU", "observed_value": 102.4},
            oracle=oracle,
            requested_artifacts=["sample_series"],
            baseline_window={"min": 95.0, "max": 105.0},
        )
        self.assertEqual(rep["metadata"]["verdict"], "normal_fluctuation")
        self.assertIsNone(rep["metadata"]["handoff_to_w01"])


if __name__ == "__main__":
    unittest.main()
