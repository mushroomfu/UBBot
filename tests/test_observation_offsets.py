# SPDX-License-Identifier: MulanPSL-2.0
"""Public-only paired-window checks, independent of any exercise fixtures."""
from pathlib import Path
import runpy
import unittest

PUBLIC = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                             "skills/ub-workflow/scripts/preflight_w04.py"))
offsets = PUBLIC["_observation_offsets"]
conflict = PUBLIC["_clock_conflict"]


def diagnostics(action, yes, no):
    data = dict(target_check=action, expected_if_true=yes, expected_if_false=no)
    warnings = []
    for name in ("_review_paired_windows", "_experiment_consistency"):
        PUBLIC[name](data, lambda *args: warnings.append(args))
    assert all(t[3] == "warning" for t in warnings)
    return {t[1] for t in warnings}


class ObservationTime(unittest.TestCase):
    def test_equivalent_times(self):
        for token in ("0.05 s", "50 ms", "50毫秒", "50000 us", "50000μs"):
            self.assertEqual(offsets("Sample at t0+" + token + "."), {("offset", 50000, 50000)})
        codes = diagnostics("Run a paired trial. Read at t0+50ms.",
                            "Control is down. Read UP at t0+0.05s.",
                            "Read DOWN at t0+50000us.")
        self.assertFalse(codes & {"sample_reference", "timing_consistency", "trial_clock_changed"})

    def test_contrast_outcomes_are_not_offsets(self):
        self.assertFalse(offsets("Control elapsed=4000ms. Test elapsed=10ms."))
        codes = diagnostics("Run the control and intervention. Measure latency from entry to return.",
                            "Control latency=33000ms. Intervention latency=17ms.",
                            "Intervention latency=33000ms.")
        self.assertFalse(codes & {"timing_consistency", "duration_scope", "trial_clock_changed"})
        self.assertEqual(offsets("At t=10.245s the operation returned after 2ms."),
                         {("absolute", 10245000, 10245000)})

    def test_changed_offset_or_interval(self):
        for positive, negative in [("t0+0.05s", "t0+51ms"), ("50ms after completion", "0.5s after completion"),
                                   ("0.02–0.08s after resume", "20–70ms after resume"),
                                   ("复位后50毫秒采样", "复位后60毫秒采样"), ("t=10.455s", "t=10.456s")]:
            codes = diagnostics("Compare the control and intervention at "+positive,
                                "Control: sample at "+positive, "Sample at "+negative)
            self.assertTrue({"timing_consistency", "trial_clock_changed"} <= codes, (positive, negative, codes))
        self.assertTrue(conflict([offsets("100–20ms sampling window")]))

    def test_scope_and_start_are_not_inferred(self):
        self.assertFalse(offsets("Read seq=12 at node 0000:01:00.0. Monitor count=200."))
        self.assertFalse(offsets("Pending t0+20msec_unknown, id_t0+5ms."))
        self.assertIn("sample_reference", diagnostics("Control read at t0+20ms.",
                                                     "Control and intervention at t=0.02s.", "Read at t0+20ms."))
        self.assertIn("duration_scope", diagnostics("Compare paired measurements.",
                                                   "Control 9ms. Intervention 1ms.", "Intervention 9ms."))
        self.assertIn("timing_consistency", diagnostics("Control read at t0+40ms.",
                                                       "Control at t0+50ms.", "Test at t0+50ms."))


if __name__ == "__main__":
    unittest.main()
