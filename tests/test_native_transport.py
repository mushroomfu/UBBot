# SPDX-License-Identifier: MulanPSL-2.0
"""Public transport contracts. Examples contain no recorded submissions or private fixtures."""
import sys
from pathlib import Path
import hashlib
import json
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "evals/cannbot"
sys.path.insert(0, str(TOOLS))
try:
    import deadlines
    import delivery
    import delivery_ack
    import receipt_reads
    import trial_review
finally:
    sys.path.pop(0)


class NativeTransport(unittest.TestCase):
    def test_declared_support_files(self):
        info = json.loads((TOOLS / "preview-limits.json").read_bytes())
        for base, field in ((TOOLS, "support_sources"), (ROOT, "workflow_sources")):
            for name, digest in info[field].items():
                self.assertEqual(hashlib.sha256((base / name).read_bytes()).hexdigest(), digest, name)

    def test_receipt_is_a_single_object(self):
        sample = "ab" * 6
        message = json.dumps({"check_id": sample})
        self.assertEqual(delivery_ack.classify(message, sample), "exact")
        for malformed in (sample, "status " + message, message + message, "{}", "null",
                          '{"check_id":"x","check_id":"' + sample + '"}',
                          json.dumps({"check_id": sample, "note": "saved"}),
                          json.dumps({"check_id": sample}, indent=2)):
            self.assertNotEqual(delivery_ack.classify(malformed, sample), "exact")

    def test_byte_preserving_echo(self):
        raw = ('long source line\t"quoted" 片段\n' * 350).encode()
        item = dict(ready=True, ordered_sha256=[hashlib.sha256(raw).hexdigest()])
        delivery.attach_patch_echo(item, raw)
        self.assertEqual("".join(item["diff_parts"]).encode(), raw)
        with self.assertRaises(ValueError):
            delivery.attach_patch_echo(item, raw + b" ")

    def test_deadline_is_cumulative(self):
        state = {"started": 20., "wall_ms": 22000}
        self.assertTrue(deadlines.permit(state, 21.))
        self.assertFalse(deadlines.permit(state, 29.))
        self.assertFalse(deadlines.permit(state, 43.))

    def test_structured_data_is_verbatim(self):
        data = '{"active":true,"enabled":false}\n'
        reply = [dict(type="input_text", text="Wall time: 0.2 seconds\nOutput:"),
                 dict(type="input_text", text=data)]
        check = receipt_reads._matches
        self.assertTrue(check("codex", reply, "task", "data.json", data))
        self.assertFalse(check("codex", reply, "task", "data.json", data.replace("true", "false")))
        self.assertFalse(check("codex", reply, "task", "data.json", data.strip()))

    def test_prediction_collision(self):
        value = dict(target_check="Run the experiment.", expected_if_true="Ready", expected_if_false="Not ready")
        self.assertFalse(trial_review.experiment_notes(value))
        self.assertIn("identical_prediction", [item[0] for item in trial_review.experiment_notes(
            dict(value, expected_if_false="Ready"))])

    def test_do_not_use_an_unfetched_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            observation = {"observed_evidence_refs": ["OBS-01:L1-L3"], "observation_receipts": {}}
            self.assertFalse(trial_review.cited_notes(observation, root))
            self.assertEqual(list(root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
