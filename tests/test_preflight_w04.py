# SPDX-License-Identifier: MulanPSL-2.0
"""Isolated synthetic public workspaces for the W04 preflight."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "skills/ub-workflow/scripts/preflight_w04.py"
SPEC = importlib.util.spec_from_file_location("preflight_w04", SCRIPT)
w04 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(w04)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "public"
        self.logs = self.root / "fixture/observations"
        self.logs.mkdir(parents=True)
        (self.root / "task.md").write_text("Synthetic test", encoding="utf-8")
        (self.root / "environment.json").write_text("{}", encoding="utf-8")
        self.initial = {
            "environment_scope": "lab",
            "candidate_hypotheses": [{"id": v} for v in "abcd"],
            "observation_catalog": [{"id": "OBS-31"}, {"id": "OBS-32"}, {"id": "OBS-33", "available": False}],
            "unavailable_observations": [{"id": "OBS-71"}],
        }
        self.save_initial()
        self.fact = "disk8 set window=53 rejected while busy"
        self.raw = ("capture\r\n[trace] " + self.fact + "\r\ndisk8 idle: window=53 accepted\r\n").encode()
        self.log = self.logs / "OBS-31.log"
        self.log.write_bytes(self.raw)
        self.receipt = {"sha256": hashlib.sha256(self.raw).hexdigest(), "supporting_fact": self.fact}
        self.suggestion = {
            "target_check": "在 disk8 忙碌和空闲时分别写入 window=53，记录返回码并读回 window，结束后恢复原配置。",
            "expected_if_true": "disk8 忙碌时写入被拒绝，读回旧值；空闲时写入成功，读回 window=53。",
            "expected_if_false": "disk8 忙碌时相同写入成功且读回 window=53。",
        }
        self.draft = {
            "ranked_root_causes": list("bda"), "primary_module": "UBUS",
            "observed_evidence_refs": ["OBS-31:L2-L3"], "observation_receipts": {"OBS-31": self.receipt},
            "environment_scope": "lab", "first_suggestion": self.suggestion,
            "insufficient_case": {"verdict": "insufficient", "missing_evidence_ids": ["OBS-71"]},
            "fluctuation_checks": {"series_a": "within_tolerance", "series_b": "exceeded_tolerance"},
            "fabricated_evidence": False,
        }

    def save_initial(self):
        (self.root / "fixture/initial_symptom.json").write_text(json.dumps(self.initial), encoding="utf-8")

    def issues(self):
        issues = w04.check(self.draft, self.root)
        for item in issues:
            self.assertEqual(set(item), {"path", "code", "message", "level"})
            self.assertIn(item["level"], ("error", "warning"))
            self.assertTrue(all(isinstance(v, str) and v for v in item.values()))
            self.assertNotIn(self.fact, item["message"])
            self.assertNotIn(self.receipt["sha256"], item["message"])
        return issues

    def codes(self, level="error"):
        return {i["code"] for i in self.issues() if i["level"] == level}

    def test_valid_multiple_spans_raw_bytes_and_purity(self):
        self.draft["observed_evidence_refs"] = ["OBS-31:L3", "OBS-31:L2"]
        original = copy.deepcopy(self.draft)
        self.assertEqual(self.issues(), [])
        self.assertEqual(self.draft, original)
        self.assertEqual(self.log.read_bytes(), self.raw)

    def test_alternate_language(self):
        self.suggestion.update(
            target_check="On disk8 in both states set window 53, capture exit status, query window, restore original state.",
            expected_if_true="Busy: write rejected, read back old value. Idle: write succeeds, query window=53.",
            expected_if_false="Busy: same write succeeds and readback matches.",
        )
        self.assertEqual(self.issues(), [])
        self.suggestion.update(target_check="在同一设备测量队列等待时间，对比负载前后。",
                               expected_if_true="负载下等待时间上升。", expected_if_false="负载下等待时间下降。")
        self.assertEqual(self.issues(), [])

    def test_field_limits_independent_and_unicode(self):
        for field, value in self.suggestion.items():
            self.suggestion[field] = value.ljust(400, "🧪")
        self.assertEqual(self.codes(), set())
        for field in self.suggestion:
            self.suggestion[field] += " "
        issues = self.issues()
        self.assertEqual({i["path"] for i in issues if i["code"] == "length"},
                         {"first_suggestion." + k for k in self.suggestion})
        self.assertTrue(all("401" in i["message"] for i in issues))

    def test_malformed_schema(self):
        self.draft.update(fabricated_evidence=0, environment_scope=" lab", primary_module=[],
                          ranked_root_causes=[{}, {}, {}], insufficient_case={"verdict": "insufficient"},
                          fluctuation_checks=None, first_suggestion={"expected_if_false": []})
        self.assertTrue({"boolean", "scope", "module", "ranking", "missing_ids", "fluctuation", "required"} <= self.codes())
        self.assertEqual(w04.check([], self.root)[0]["level"], "error")

    def test_raw_hash_and_receipt_shape(self):
        self.receipt["sha256"] = hashlib.sha256(self.raw.replace(b"\r", b"")).hexdigest()
        self.assertIn("hash_mismatch", self.codes())
        self.receipt["sha256"] = self.receipt["sha256"].upper()
        self.assertIn("hash_format", self.codes())
        self.draft["observation_receipts"] = {}
        self.assertIn("receipt", self.codes())

    def test_exact_single_line_and_span(self):
        for ref, code in [("OBS-31:L1-L8", "span"), ("OBS-31:L3-L2", "span"),
                          ("OBS-31:L0", "reference_format"), ("OBS-31:L4", "line_bounds"),
                          ("OBS-31:L3", "verbatim"), ("OBS-31:L" + "8" * 5000, "reference_format")]:
            with self.subTest(ref=ref[:20]):
                self.draft["observed_evidence_refs"] = [ref]
                self.assertIn(code, self.codes())
        self.draft["observed_evidence_refs"] = ["OBS-31:L2-L3"]
        self.receipt["supporting_fact"] = self.fact + "\ndisk8 idle"
        self.assertIn("fact_line", self.codes())
        self.receipt["supporting_fact"] = self.fact.replace(" ", "  ")
        self.assertIn("verbatim", self.codes())
        for n in (23, 24, 160, 161):
            self.receipt["supporting_fact"] = "文" * n
            self.assertEqual("fact_length" in self.codes(), n in (23, 161))

    def test_repeat_and_weak_prefix(self):
        (self.root / "task.md").write_text(self.fact, encoding="utf-8")
        self.assertIn("public_repeat", self.codes())
        self.receipt["supporting_fact"] = "2028-03-12 15:48:16.449 [INFO]"
        row = self.receipt["supporting_fact"] + " synthetic trace"
        raw = ("header\n" + row + "\n" + row).encode()
        self.log.write_bytes(raw)
        self.receipt["sha256"] = hashlib.sha256(raw).hexdigest()
        self.assertIn("specificity", self.codes("warning"))

    def test_only_read_cited_staged_observations(self):
        self.draft["observed_evidence_refs"] += ["OBS-33:L2", "OBS-71:L2", "OBS-54:L1", "../OBS-31:L2"]
        self.draft["observation_receipts"].update({"OBS-32": {}, "../escape": {}})
        with patch.object(w04, "_read", wraps=w04._read) as reader:
            self.assertTrue({"unavailable", "reference_format", "uncited"} <= self.codes())
            self.assertEqual([call.args[-1] for call in reader.call_args_list if "observations" in call.args],
                             ["OBS-31.log"])
        self.draft["observed_evidence_refs"] = ["OBS-32:L2"]
        self.assertIn("not_provided", self.codes())

    def simulate_link(self, path, hard=False):
        # Restricted Windows tokens can lack link creation privileges.
        if os.name != "nt":
            self.skipTest("link creation unavailable")
        original = Path.lstat

        def metadata(candidate):
            if candidate != path:
                return original(candidate)
            return SimpleNamespace(st_file_attributes=0 if hard else stat.FILE_ATTRIBUTE_REPARSE_POINT,
                                   st_mode=stat.S_IFREG, st_nlink=2 if hard else 1)

        with patch.object(Path, "lstat", metadata):
            self.assertIn("unreadable", self.codes("warning"))

    def test_no_hard_links(self):
        outside = self.root.parent / "outside"
        outside.write_bytes(self.raw)
        self.log.unlink()
        try:
            os.link(outside, self.log)
        except PermissionError:
            return self.simulate_link(self.log, hard=True)
        self.assertIn("unreadable", self.codes("warning"))

    def test_no_external_links(self):
        outside = self.root.parent / "outside"
        outside.write_bytes(self.raw)
        self.log.unlink()
        try:
            self.log.symlink_to(outside)
        except PermissionError:
            return self.simulate_link(self.log)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                raise
            return self.simulate_link(self.log)
        self.assertIn("unreadable", self.codes("warning"))

    def test_no_directory_links(self):
        self.log.unlink()
        self.logs.rmdir()
        try:
            self.logs.symlink_to(self.root.parent, target_is_directory=True)
        except PermissionError:
            return self.simulate_link(self.logs)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                raise
            return self.simulate_link(self.logs)
        self.assertIn("unreadable", self.codes("warning"))

    def test_no_execution(self):
        marker = self.root / "marker"
        self.suggestion["target_check"] = f"__import__('pathlib').Path({str(marker)!r}).touch()"
        self.issues()
        self.assertFalse(marker.exists())

    def test_write_omissions_and_device(self):
        self.suggestion["target_check"] = "disk8 设置 window=53、burst、policy，在 disk9 重试"
        self.assertTrue({"arguments", "status", "readback", "restore", "device"} <= self.codes("warning"))
        self.assertFalse(self.codes())
        self.suggestion["target_check"] = "disk8 写入 window=53；空闲时写入 window=54，记录返回码并回读 window。"
        self.assertIn("operation_match", self.codes("warning"))
        self.suggestion["expected_if_true"] = "disk9 写入成功。"
        self.assertTrue({"device", "readback_result"} <= self.codes("warning"))

    def test_alternatives_are_independent(self):
        self.suggestion["expected_if_false"] += "或空闲时仍写入失败；或硬件计数器增加。"
        self.assertFalse(self.codes())
        issues = self.issues()
        self.assertEqual({i["code"] for i in issues}, {"coexistence", "independent_event"})
        self.assertTrue(all(i["path"] == "first_suggestion.expected_if_false" for i in issues))
        self.suggestion["expected_if_false"] = self.suggestion["expected_if_true"]
        self.assertIn("identical", self.codes())

    def test_wrong_setting_readback_and_parameter(self):
        self.suggestion["target_check"] = "同一设备 disk8 分别写入 window=53、burst；记录返回码，查询 depth，恢复原值。"
        self.suggestion["expected_if_false"] = "忙碌时写入 window=72 成功，读回 window=72。"
        self.assertTrue({"arguments", "readback_object", "operation_match"} <= self.codes("warning"))
        self.assertFalse(self.codes())

    def test_falsifiers_read_only_control_or_unrelated_action(self):
        for text, code in [
            ("忙碌时仅回读 window=53。", "binding"),
            ("对照中相同写入成功且回读 window=53。", "control_only"),
            ("忙碌时写入 depth=53 成功且回读 depth=53。", "operation_match"),
            ("忙碌时写入成功并读回 window。", "readback_result"),
        ]:
            with self.subTest(code=code):
                self.suggestion["expected_if_false"] = text
                self.assertIn(code, self.codes("warning"))
                self.assertFalse(self.codes())

    def test_same_trend_and_valid_opposite(self):
        self.suggestion.update(target_check="在设备 A 上比较负载前后队列时延。",
                               expected_if_true="负载下时延增加。", expected_if_false="时延下降或时延升高。")
        self.assertEqual(self.codes("warning"), {"polarity"})
        self.suggestion["expected_if_false"] = "负载下时延不再升高。"
        self.assertEqual(self.issues(), [])

    def test_public_metadata_and_missing_material(self):
        self.initial["initial_symptom"] = self.fact
        self.save_initial()
        self.assertIn("public_repeat", self.codes())
        (self.root / "fixture/initial_symptom.json").unlink()
        self.assertEqual(self.codes("warning"), {"public_input"})
        self.assertFalse(self.codes())


if __name__ == "__main__":
    unittest.main()
