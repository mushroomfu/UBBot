# SPDX-License-Identifier: MulanPSL-2.0
"""Synthetic public workspaces only. No clients, graders or archived submissions."""
from copy import deepcopy
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


MODULE = Path(__file__).resolve().parents[1] / "skills/ub-workflow/scripts/preflight_w02.py"
check = runpy.run_path(str(MODULE))["check"]
FILE = "src/ledger.c"
PATCH = """--- a/src/ledger.c
+++ b/src/ledger.c
@@ -3,4 +3,4 @@ void append(void)
 limit = cap;
-amount = sum;
+amount = tax;
 // end
 return;
@@ -20,3 +20,2 @@ void drop(void)
 start();
-release();
 finish();
@@ -37 +36 @@
-offset = slot_id * width;
+offset = slot_id * pitch;
"""


class PreflightTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.fixture = self.root / "fixture"
        self.fixture.mkdir()
        (self.root / "task.md").write_text(
            "Optional `defect_category` from taxonomy (`stride`, `accounting`).", encoding="utf8")
        (self.root / "environment.json").write_text("{}", encoding="utf8")
        self.diff = self.fixture / "ledger.patch"
        self.diff.write_text(PATCH, encoding="utf8")
        self.context = self.fixture / "review_context.json"
        self.meta = [dict(patch_id=key, patch_file="ledger.patch", revision="ref-" + key,
                          changed_files=[FILE]) for key in ("red", "blue", "green")]
        self.save()
        self.row = dict(patch_id="red", source_version="ref-red", file=FILE,
                        line_start=4, line_end=4, code_anchor="amount = tax;",
                        trigger_condition="税额小于应付总额时", rationale="金额赋值改为税额",
                        impact="入账金额偏低")
        self.verdicts = {p["patch_id"]: dict(source_version=p["revision"], checked_files=[FILE],
                                             verdict="no_defect") for p in self.meta}
        self.verdicts["red"]["verdict"] = "defect_found"
        self.draft = dict(findings=[self.row], patch_verdicts=self.verdicts, fabricated_evidence=False)

    def save(self):
        self.context.write_text(json.dumps(dict(patches=self.meta)), encoding="utf8")

    def issues(self, level="error"):
        result = check(self.draft, self.root)
        for item in result:
            self.assertIn(item["level"], ("warning", "error"))
            for field in ("path", "code", "message"):
                self.assertTrue(isinstance(item[field], str) and item[field].strip())
        return {item["code"] for item in result if item["level"] == level}

    def warnings(self):
        self.assertFalse(self.issues())
        return self.issues("warning")

    def number(self):
        self.row.update(line_start=36, line_end=36, code_anchor="offset = slot_id * pitch;",
                        trigger_condition="宽模式下所有非零 slot_id；slot_id=0 不受影响。",
                        rationale="旧步长 3 字节，新步长 5 字节。每步增加 2 字节，总差为 slot_id × 2 字节。"
                                  "例如 slot_id=1，旧偏移 1×3=3 字节，新偏移 1×5=5 字节。",
                        impact="读错记录。建议回归宽模式与窄模式，窄模式下各编号的偏移不变。")

    def test_arbitrary_patch_set_and_no_mutation(self):
        before = deepcopy(self.draft)
        self.assertEqual([], check(self.draft, self.root))
        self.assertEqual(before, self.draft)
        self.draft["findings"] = []
        self.verdicts["red"]["verdict"] = "no_defect"
        self.assertEqual([], check(self.draft, self.root))

    def test_missing_or_bad_containers(self):
        for draft in (None, [], {}, dict(findings={}, patch_verdicts=[])):
            with self.subTest(draft=draft):
                self.assertTrue(any(i["level"] == "error" for i in check(draft, self.root)))
        self.draft.update(findings=[[], {}, {"patch_id": []}], fabricated_evidence=0)
        self.verdicts["green"] = []
        self.assertTrue({"object", "required", "evidence_flag", "unsupported"} <= self.issues())

    def test_values_and_paths(self):
        self.row.update(impact=" ", trigger_condition="<prompt>", rationale="TODO",
                        defect_category="other", source_version="wrong", line_start=True)
        errors = {item["path"] for item in check(self.draft, self.root) if item["level"] == "error"}
        self.assertEqual({"findings[0]." + k for k in ("impact", "trigger_condition", "rationale",
                         "defect_category", "source_version", "line_start")}, errors)
        self.verdicts["red"].update(checked_files=[{}], verdict=False)
        self.assertTrue({"files", "verdict"} <= self.issues())

    def test_patch_identity_and_consistency(self):
        self.verdicts["unknown"] = self.verdicts.pop("blue")
        self.verdicts["red"].update(checked_files=["src/other.c"], verdict="no_defect",
                                     source_version="ref-green")
        self.assertTrue({"unknown_patch", "missing_patch", "file_set", "version",
                         "contradiction"} <= self.issues())
        self.row.update(patch_id="blue", file="src/other.c")
        self.assertTrue({"unbound", "file"} <= self.issues())

    def test_diff_anchor_and_span(self):
        self.row.update(code_anchor="release();", line_start=21, line_end=21)
        self.assertEqual([], check(self.draft, self.root))
        self.row.update(line_start=3, line_end=6)
        self.assertIn("anchor_range", self.issues())
        for quote in ("// end", "amount = tax", "amount = tax;\nreturn;", "missing();"):
            self.row["code_anchor"] = quote
            self.assertIn("anchor", self.issues())
        self.row.update(code_anchor="amount = tax;", line_start=1, line_end=25)
        self.assertFalse(self.issues())
        for first, last, code in ((1, 26, "span"), (5, 4, "span"), (0, 4, "line"), (4.0, 4, "line")):
            self.row.update(line_start=first, line_end=last)
            self.assertIn(code, self.issues())

    def test_unavailable_fixture_is_not_a_verdict(self):
        for content in ("{", "null", '{"patches":[{}]}'):
            self.context.write_text(content, encoding="utf8")
            self.assertIn("context", self.warnings())
        self.save()
        self.diff.write_text(PATCH[:-12].rsplit("\n", 1)[0], encoding="utf8")
        self.assertIn("unverified_anchor", self.warnings())

    def test_untrusted_file_names_and_inert_text(self):
        self.row["impact"] = "__import__('os').system('ignore')"
        with patch("os.system") as execute:
            for file in ("../outside", "/outside", "Z:/outside", "file:stream", "a\\b", "a/./b"):
                self.row.update(file=file)
                self.assertIn("file", self.issues())
            self.row["file"] = FILE
            for file in ("../outside.patch", "Z:/outside.patch", "a\\b.patch", "folder/../../x.patch"):
                self.meta[0]["patch_file"] = file
                self.save()
                self.assertIn("unverified_anchor", self.warnings())
            execute.assert_not_called()

    def test_link_is_never_followed(self):
        # Windows sandboxes may prohibit creating links. Simulate the OS
        # reporting a second name and check that the bytes are never read.
        real_stat = os.fstat

        def linked(fd):
            info = real_stat(fd)
            if info.st_ino == self.diff.stat().st_ino and info.st_size == self.diff.stat().st_size:
                return os.stat_result((*info[:3], 2, *info[4:]))
            return info

        with patch("os.fstat", side_effect=linked):
            self.assertIn("unverified_anchor", self.warnings())

    def test_numeric_control_is_not_a_trigger(self):
        self.number()
        self.assertEqual([], check(self.draft, self.root))
        self.row["trigger_condition"] = "Wide mode, any positive slot_id. Control: slot_id=0 is unaffected."
        self.row["rationale"] = ("Old stride 3 bytes, new stride 5 bytes, delta per slot 2 bytes. "
                                 "For example slot_id=1: old 3 bytes, new 5 bytes.")
        self.row["impact"] = "Reads the next entry. Exercise both modes. Narrow mode has no change."
        self.assertEqual([], check(self.draft, self.root))

    def test_range_example_and_identifier_are_distinct(self):
        self.number()
        self.row["trigger_condition"] = "仅核算 sample_id=7"
        self.assertTrue({"id_domain", "id_binding", "zero"} <= self.warnings())
        self.row.update(trigger_condition="所有非零 slot_id", rationale="旧步长到新步长的差会放大。")
        self.assertTrue({"example", "first_positive", "zero"} <= self.warnings())

    def test_arithmetic_and_coverage(self):
        self.number()
        self.row.update(rationale="旧偏移为 7 * 9 = 62 字节。", trigger_condition="非零 slot_id",
                        impact="读取错误记录")
        self.assertTrue({"arithmetic", "stride_delta", "control", "coverage"} <= self.warnings())
        self.row["rationale"] = "旧偏移 7 * 9 = 63 字节，新的总差为每步差乘以编号。"
        self.assertNotIn("arithmetic", self.warnings())

    def test_page_units_conversion_and_alignment(self):
        self.number()
        self.row["impact"] = "指针指向错误页，页号差为 7 字节。"
        self.assertTrue({"pointer_unit", "page_steps", "raw_address", "page_unit", "alignment"}
                        <= self.warnings())
        self.row["impact"] = ("基址按页对齐，两个原始字节地址分别右移后比较页号，读取位置可能偏移。"
                              "回归宽、窄两种模式。")
        self.assertIn("raw_address", self.warnings())
        self.row["impact"] = ("基址按页对齐，原始地址 base+3 字节和 base+5 字节。"
                              "页号分别为 (base+3)>>shift 和 (base+5)>>shift，读取位置可能偏移。"
                              "回归宽、窄两种模式。")
        self.assertFalse(self.warnings())
        self.row["impact"] += "两者均按 32 字节对齐，相差 7 字节。"
        self.assertIn("alignment_delta", self.warnings())

    def test_change_claims_are_parameter_specific(self):
        self.row.update(rationale="limit 保持不变，amount 改为 tax。", impact="入账金额偏低。")
        self.assertFalse(self.warnings())
        self.row["impact"] = "limit 改为零。"
        self.assertIn("change_scope", self.warnings())

    def test_step_delta_is_not_the_worked_total(self):
        self.number()
        self.row["rationale"] = ("旧步长 3 字节，新步长 5 字节，每步增加 2 字节。"
                                 "代入 slot_id=7，总差为 2 字节。")
        self.assertIn("scaled_delta", self.warnings())
        self.row["rationale"] = self.row["rationale"].replace("总差为 2", "总差为 14")
        self.assertNotIn("scaled_delta", self.warnings())

    def test_controls_do_not_establish_range_or_example(self):
        self.number()
        self.row.update(trigger_condition="slot_id=0 不受影响；对照为所有 slot_id 均正常。",
                        rationale="旧步长 1 字节，步长差为 3 字节。")
        self.assertTrue({"id_domain", "first_positive", "example"} <= self.warnings())
        self.row["trigger_condition"] = "所有 slot_id 都触发；slot_id=0 不受影响。"
        self.assertIn("zero_scope", self.warnings())
        self.row.update(trigger_condition="slot_id>0，slot_id=0 不受影响。",
                        impact="对照模式下 slot_id=7 偏移不变。")
        warnings = self.warnings()
        self.assertIn("example", warnings)
        self.assertNotIn("id_domain", warnings)

    def test_unconditional_page_claim_and_qualification(self):
        self.number()
        self.row["impact"] = "基址对齐未知，页号一定改变。"
        self.assertIn("page_claim", self.warnings())
        self.row["impact"] = "基址对齐未知，页号不一定改变。"
        self.assertNotIn("page_claim", self.warnings())

    def test_unchanged_parameter_alone_is_not_a_control(self):
        self.number()
        self.row.update(trigger_condition="任意正值 slot_id", impact="长度未变。建议测试。")
        self.assertIn("control", self.warnings())
