# SPDX-License-Identifier: MulanPSL-2.0
"""Focused public-only checks for review, independent recheck, and experiments."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/ub-workflow/scripts"
review = runpy.run_path(str(SCRIPTS / "preflight_w02.py"))["_review_scenarios"]
recheck = runpy.run_path(str(SCRIPTS / "submission_preflight.py"))["_review_revision_evidence"]
experiment = runpy.run_path(str(SCRIPTS / "preflight_w04.py"))["_experiment_consistency"]


def check_rows(context, rows):
    with tempfile.TemporaryDirectory() as folder:
        here = Path(folder)
        (here / "fixture").mkdir()
        (here / "fixture/review_context.json").write_text(
            json.dumps({"environment_parameters": context}), encoding="utf8")
        findings = []
        review(here, rows, lambda path, code, msg: findings.append(code))
        return set(findings)


def codes(func, *args):
    items = []
    func(*args, lambda key, code, msg, level: items.append((code, level)))
    assert all(level == "warning" for _, level in items)
    return {code for code, _ in items}


def row(trigger, effect):
    return dict(patch_id="new", file="io.c", trigger_condition=trigger, impact=effect,
                rationale="Trace a single operation", defect_category="mapping")


class EvidenceConsistency(unittest.TestCase):
    def test_page_scope_and_units(self):
        source = dict(hardware_page_size_bytes=2048, host_kernel_configs=[
            dict(config_id="small", kernel_page_size_bytes=2048),
            dict(config_id="large", kernel_page_size_bytes=16384)])
        good = row("large PAGE_SIZE=16384, queue_id=3", "offset in bytes before conversion")
        self.assertFalse(check_rows(source, [good]))
        mismatch = row("large PAGE_SIZE=2048, queue_id=3 and queue_id=0", "PFN = 8192 bytes")
        self.assertEqual(check_rows(source, [mismatch]),
                         {"index_scope", "page_profile_value", "frame_units"})
        self.assertIn("page_profile_scope", check_rows(source, [row("small and large", "offset")]))

    def test_same_mechanism_and_register(self):
        source = dict(protocol_bit_layout={"bit1": "input"},
                      sample_register_inputs=[{"case": "high", "raw": "0x02", "old": "0x00"}])
        a = row("high raw=2 old=0", "bit1 is missing")
        self.assertFalse(check_rows(source, [a]))
        self.assertFalse(check_rows(source, [a, dict(a, file="other.c")]))
        self.assertEqual(check_rows(source, [a, row("high raw=1", "value")]),
                         {"register_bit", "register_sample", "overlapping_examples"})

    def test_interval_and_sign(self):
        src = dict(ubase_response_samples=[])
        self.assertFalse(check_rows(src, [row("hdr_len <= len < total", "-EINVAL")]))
        self.assertEqual(check_rows(src, [row("len < total", "EINVAL = -22")]),
                         {"input_interval", "errno_direction"})

    def test_versioned_evidence(self):
        claim = dict(invalidated_by_version_change=True,
                     rationale="v1 read_code returned 3. v2 read_code now returns 8.")
        self.assertFalse(codes(recheck, claim, "r"))
        self.assertIn("transition_evidence", codes(recheck, dict(claim, rationale="v1 vs v2"), "r"))
        self.assertIn("unchanged_explanation", codes(
            recheck, dict(claim, rationale="v1 read_code returns 8. v2 read_code returns 8."), "r"))

    def test_version_range(self):
        claim = dict(evidence_location="revisions/v2/demo.c:3-6", rationale="v2 demo.c lines 3-6")
        self.assertFalse(codes(recheck, claim, "r"))
        self.assertIn("revision_span", codes(recheck, dict(claim, rationale="v2 demo.c lines 4-9"), "r"))
        self.assertFalse(codes(recheck, dict(claim, rationale="v2 other.c lines 30-40"), "r"))
        self.assertFalse(codes(recheck, dict(claim, rationale="v2 demo.c lines 20-30"), "r"))
        self.assertFalse(codes(recheck, dict(claim, rationale="v2 demo.c line 2"), "r"))

    def test_missing_materials(self):
        v = dict(verdict="insufficient", rationale="No trace links the caller to the write.",
                 missing_items=["Caller trace for the revision"])
        self.assertFalse(codes(recheck, v, "r"))
        self.assertIn("missing_scope", codes(recheck, dict(v, missing_items=["unknown"]), "r"))

    def test_paired_experiment(self):
        p = dict(target_check="On 0000:10:01.1 run control and intervention. Record time.",
                 expected_if_true="Control state=old. Intervention state=ready 1000 ms after return.",
                 expected_if_false="Intervention state=old 1 s after return.")
        self.assertFalse(codes(experiment, p))
        bad = dict(p, expected_if_false="0000:10:02.0 new_count=4 2 s after return")
        self.assertEqual(codes(experiment, bad),
                         {"trial_device_changed", "trial_clock_changed", "trial_endpoint_changed"})
        self.assertIn("condition_labels", codes(experiment, dict(p, expected_if_true="state=ready")))
        self.assertIn("trial_procedure", codes(experiment, dict(p, target_check="Control and intervention")))

    def test_operation_and_sampling(self):
        p = dict(target_check="Control: leave the state. Intervention: status and logs.",
                 expected_if_true="Control idle, intervention ready", expected_if_false="Intervention idle")
        self.assertTrue({"intervention_step", "measurement_reference"} <= codes(experiment, p))

    def test_implicit_state_pair_and_explicit_control(self):
        p = dict(target_check="Compare input when busy and idle. Restore the old value.",
                 expected_if_true="Busy rejected, idle succeeds.", expected_if_false="Busy succeeds.")
        self.assertFalse(codes(experiment, p))
        self.assertIn("trial_control", codes(experiment, dict(p, target_check="Intervention: run the operation.")))

    def test_command_case_and_cleanup(self):
        p = dict(target_check="Run ethtool -L dev0 combined 4. Compare to control.",
                 expected_if_true="ethtool -l dev0 combined 1 reports status=ok immediately",
                 expected_if_false="ethtool -L dev0 combined 4 returns status=busy immediately")
        self.assertFalse(codes(experiment, p))
        self.assertIn("trial_write_changed", codes(
            experiment, dict(p, expected_if_false="ethtool -L dev0 combined 5 returns status=busy immediately")))
        self.assertIn("restoration_boundary", codes(
            experiment, dict(p, target_check=p["target_check"]+" Restore the old value.")))


if __name__ == "__main__":
    unittest.main()
