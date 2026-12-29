# SPDX-License-Identifier: MulanPSL-2.0
"""Public report integrity checks, independent of the private grading environment."""
import copy
import io
import json
from pathlib import Path
import runpy
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
checks = runpy.run_path(str(ROOT / "scripts/verify_w01_evidence.py"))


class W01Publication(unittest.TestCase):
    def setUp(self):
        self.report = json.loads(checks["SUMMARY"].read_bytes())

    def test_public_summary_and_scope(self):
        checks["verify_summary"](self.report)
        self.assertEqual(self.report["totals"]["tokens"], 4472041)
        self.assertEqual(self.report["totals"]["total_tokens"], 4544403)
        self.assertEqual(self.report["native"], {"groups": 19, "passed": 41, "configurations": 41})
        self.assertEqual(self.report["totals"]["behavior_total"], 985)
        self.assertEqual(self.report["totals"]["tool_roundtrips"], 611)
        self.assertEqual(self.report["totals"]["requests"], 248)
        self.assertEqual(self.report["totals"]["wall_ms"], 763447)
        self.assertEqual(self.report["totals"]["elapsed_ms"], 3088122)
        for item in self.report["cases"]:
            self.assertEqual(set(item), {"task", "client", "first", "strict", "attempts", "tokens",
                                         "elapsed_ms", "behavior_total", "behavior_passed", "tool_roundtrips"})

    def test_duplicate_case_cannot_replace_missing_case(self):
        self.report["cases"][-1] = copy.deepcopy(self.report["cases"][0])
        with self.assertRaisesRegex(ValueError, "task coverage"):
            checks["verify_summary"](self.report)

    def test_first_attempt_and_limits(self):
        for edit in ({"first": False}, {"attempts": 2}, {"strict": False}, {"tokens": 350001},
                     {"elapsed_ms": 420001}, {"behavior_passed": 0}, {"tool_roundtrips": 0}):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                changed = copy.deepcopy(self.report)
                changed["cases"][0].update(edit)
                checks["verify_summary"](changed)

    def test_reject_policy_or_usage_changes(self):
        for field, value in (("official", True), ("fallback", True), ("arm", "other"),
                             ("reasoning_effort", "low"), ("grader", "other"), ("probes", 6)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                checks["verify_summary"](dict(self.report, **{field: value}))
        for key in ("tokens", "total_tokens", "held", "input_including_cache", "behavior_total"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                changed = copy.deepcopy(self.report)
                changed["totals"][key] += 1
                checks["verify_summary"](changed)

    def test_reject_archive_with_unrelated_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            other = Path(tmp) / "other.zip"
            other.write_bytes(b"unrelated")
            with self.assertRaisesRegex(ValueError, "evidence digest"):
                checks["verify_archive"](other, self.report)

    def test_reject_changed_receipt_members(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            audit = {"manifest": {"config": checks["sha"](b"expected")}}
            for name, body in (("audit.json", json.dumps(audit).encode()), ("config", b"changed")):
                entry = tarfile.TarInfo(name)
                entry.size = len(body)
                tar.addfile(entry, io.BytesIO(body))
        data = buf.getvalue()
        self.report["build_receipts_sha256"] = checks["sha"](data)
        with self.assertRaisesRegex(ValueError, "receipt contents"):
            checks["check_builds"](data, self.report)


if __name__ == "__main__":
    unittest.main()
