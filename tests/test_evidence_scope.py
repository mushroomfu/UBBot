# SPDX-License-Identifier: MulanPSL-2.0
"""Focused, independent examples for preflight advisories."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/ub-workflow/scripts"
NATIVE = runpy.run_path(str(SCRIPTS / "native_edit_review.py"))
REVIEW = runpy.run_path(str(SCRIPTS / "preflight_w02.py"))
REVISION = runpy.run_path(str(SCRIPTS / "submission_preflight.py"))
DIAG = runpy.run_path(str(SCRIPTS / "preflight_w04.py"))


class Scope(unittest.TestCase):
    def test_grouped_returns(self):
        old = ("switch(x) { case TYPE_FAST_1_IO: return CLASS_FAST_1; "
               "case TYPE_SLOW_2_IO: return CLASS_SLOW_2; default: return 0; }")

        def codes(fragment, before=old):
            new = before.replace("case TYPE_FAST", fragment + " case TYPE_FAST")
            return [r["code"] for r in NATIVE["inspect_changes"](
                {"device.c": before}, {"device.c": new}, [new])]

        self.assertEqual(codes("case TYPE_MEDIUM_3_IO:"), ["family_alias"])
        self.assertEqual(codes("case TYPE_MEDIUM_3_IO: return CLASS_MEDIUM_3;"), [])
        self.assertEqual(codes("/* case TYPE_MEDIUM_3_IO: */"), [])
        self.assertEqual(codes("case TYPE_MEDIUM_3_DMA:"), [])
        self.assertEqual(codes("case TYPE_MEDIUM_3_IO:", "case TYPE_FAST_1_IO: return CLASS_FAST_1;"), [])
        self.assertEqual(codes("case TYPE_MEDIUM_3_IO: if (test) return CLASS_FAST_1;"), [])

    def masks(self, trigger, impact="read", other=None):
        values = dict(protocol_bit_layout={"bit2": "active"}, sample_register_inputs=[
            dict(case="red", flags="0x04", prior="0x00"), dict(case="blue", flags="0x02")])
        finding = dict(patch_id="A", file="status.c", rationale="bit2", trigger_condition=trigger, impact=impact)
        notes = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "fixture").mkdir()
            (root / "fixture/review_context.json").write_text(
                json.dumps(dict(environment_parameters=values)), encoding="utf8")
            rows = [finding] if other is None else [finding, dict(finding, **other)]
            REVIEW["_review_scenarios"](root, rows, lambda *args: notes.append(args[1]))
        return notes

    def test_single_register(self):
        code = "register_bit_state"
        self.assertIn(code, self.masks("red flags has bit7 set"))
        self.assertIn(code, self.masks("red flags 的 bit3 置位"))
        self.assertNotIn(code, self.masks("red flags has bit2 set"))
        self.assertNotIn(code, self.masks("red flags bit7 is not set"))
        self.assertNotIn(code, self.masks("red flags bit7 cleared; other_flags bit7 set"))
        self.assertNotIn(code, self.masks("red flags bit2 set; prior bit2 unset"))

    def test_separate_inputs(self):
        self.assertIn("combined_input_examples", self.masks("red and blue"))
        self.assertNotIn("combined_input_examples", self.masks("blue flags=2"))

    def test_display_values_are_not_assignments(self):
        code = "register_display_scope"
        self.assertIn(code, self.masks("red flags=4", 'Printed "flags: 80MHz".'))
        self.assertNotIn(code, self.masks("red flags=4", 'Printed "other_flags: 80MHz".'))
        self.assertNotIn(code, self.masks("red flags=4", 'Read "flags: 0x40".'))
        self.assertNotIn(code, self.masks("red prior=4", 'Printed "flags: 80MHz".'))

    def test_uncategorized_shared_inputs(self):
        code = "shared_register_examples"
        self.assertIn(code, self.masks("red flags=4", other={"trigger_condition": "blue flags=2"}))
        for other in ({"file": "rx.c"}, {"patch_id": "B"}, {"trigger_condition": "red prior=0"}):
            self.assertNotIn(code, self.masks("red flags=4", other=other))

    def test_revisions(self):
        def check(reason, stale=True):
            out = []
            REVISION["_review_revision_evidence"](
                dict(rationale=reason, invalidated_by_version_change=stale), "item",
                lambda *args: out.append((args[1], args[3])))
            return out

        note = ("revision_fact", "warning")
        self.assertIn(note, check("v1 returns OK on all inputs. v2 reads mode_switch before sending."))
        self.assertNotIn(note, check("v1 emits event_a on start. v2 sends event_b on stop."))
        self.assertNotIn(note, check("v1 uses memcpy with no bound. v2 checks count_max before copying."))
        self.assertNotIn(note, check("v1 returns NULL. v2 returns STATUS_FAIL."))
        self.assertNotIn(note, check("v1 invokes issue_reset(). v2 removes that reset call."))
        self.assertIn(note, check("v1 had a different result. v2 removes that reset call."))
        self.assertNotIn(note, check("v1 always had the same value. v2 remains unchanged.", False))

    def test_phase_independence(self):
        def notes(action, negative="Read count=0 at 2 ms."):
            out = []
            proposal = dict(target_check=action, expected_if_true="Read count=1 at 2 ms.",
                            expected_if_false=negative)
            DIAG["_inspect_operation_chain"](proposal, lambda *args: out.append((args[1], args[3])))
            return out

        labeled = "Read port1 in the control group. Intervention: inject a pulse on port1."
        imperative = "Read port1 in the control group. Inject a pulse on port1 in the intervention group."
        self.assertIn(("phase_operation", "warning"), notes(labeled))
        self.assertFalse(notes(imperative))
        self.assertIn(("implicit_observation", "warning"), notes(imperative, "反之。"))
        self.assertFalse(notes("读取对照组端口状态。注入干预组脉冲。", "读回计数仍为零。"))
        self.assertFalse(notes("Read control group node 0000:01:00.0. Read intervention group node 0000:01:00.0."))


if __name__ == "__main__":
    unittest.main()
