# SPDX-License-Identifier: MulanPSL-2.0
"""Synthetic public self-checks. No grader, runner, submissions or network."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("review_feedback", ROOT / "engines/verified/review_feedback.py")
feedback = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(feedback)

CONTEXT = json.dumps({"environment_parameters": {"devices": [
    {"label": "alpha", "entry": "0x0b", "size": 1024},
    {"label": "beta", "entry": 13, "size": 2048},
]}})
SRC = """int pick(int busy)
{
    if (!busy)
        return %s;
    return OK;
}
"""
FILES = {
    "fixture/review_context.json": CONTEXT,
    "fixture/revisions/v1/pick.c": SRC % "BEFORE",
    "fixture/revisions/v2/pick.c": SRC % "AFTER",
    "fixture/revisions/v2/list.c": "struct item a = {\n  .run = do_work,\n};",
    "fixture/revisions/v2/image.c": "/* return FAKE; */\n// if (busy) return OTHER;\n",
    "fixture/revisions/v2/output.log": "Text: if (never)\n",
}


class FeedbackTests(unittest.TestCase):
    def check(self, phase, draft):
        saved = copy.deepcopy(draft)
        with patch.object(feedback._PublicFiles, "read", side_effect=FILES.get):
            issues = feedback.inspect(ROOT, phase, draft)
        self.assertEqual(saved, draft)
        for issue in issues:
            self.assertEqual(set(issue), {"path", "code", "message"})
            self.assertTrue(all(isinstance(s, str) and s for s in issue.values()))
            self.assertNotRegex(issue["message"], "AFTER|BEFORE|verdict")
        return {i["code"] for i in issues}

    def initial(self, trigger, reason="", impact="", anchor="delta = pos * size;"):
        return self.check("W02", {"findings": [dict(code_anchor=anchor,
                          trigger_condition=trigger, rationale=reason, impact=impact)]})

    def review(self, reason, current="v2/pick.c:3-5", prior="v1/pick.c:3-5"):
        row = dict(rationale=reason, evidence_location="revisions/" + current)
        if prior:
            row.update(v1_evidence_location="revisions/" + prior, invalidated_by_version_change=True)
        return self.check("W03", {"claim_verdicts": {"row": row}})

    def test_profile_same_name_only(self):
        self.assertEqual(self.initial("alpha, entry=13. pos=1. size=1 KiB."), {"profile_operand"})
        self.assertFalse(self.initial("alpha, entry=11. pos=1. size=1 KiB. obj.entry=13."))
        self.assertFalse(self.initial("entry=13. pos=1. size=1 KiB."))
        self.assertFalse(self.initial("beta, entry=0xd. pos=1. size=2 KiB."))

    def test_binding_is_not_a_range_label_or_different_member(self):
        anchor = "delta = p->pos * size;"
        self.assertEqual(self.initial("sample_pos=3, other->pos=3. p->pos < 7. size=2.",
                                      anchor=anchor), {"local_operand"})
        self.assertFalse(self.initial("p->pos=3. size=2. 0 <= p->pos < 7.", anchor=anchor))
        for value in ("3 + 1", "3.25", "3 << 2", "3,456", "3 / 2", "3 - n", "3e5", "3-bit"):
            with self.subTest(value=value):
                self.assertIn("local_operand", self.initial("size=4. pos = " + value))

    def test_operands_and_consumer(self):
        self.assertIn("multiple_inputs", self.initial("pos=1. pos=2. size=4."))
        self.assertFalse(self.initial("pos=1. pos=0x1. size=4."))
        self.assertEqual(self.initial("pos=2. size=8.", impact="read for pos=4."), {"example_input"})
        self.assertFalse(self.initial("pos=2. size=8.", impact="Control for pos=4."))

    def test_multiplication_and_conversion(self):
        args = "pos=3. size=2 KiB."
        self.assertFalse(self.initial(args, "pos * size = 6144 bytes."))
        self.assertEqual(self.initial(args, "pos * size = 6145 bytes."), {"product_scope"})
        self.assertFalse(self.initial(args, "base + pos * size = 6145 bytes."))
        self.assertFalse(self.initial(args, "pos * size = 6 KiB."))
        self.assertFalse(self.initial(args, "pos * size = 6 + 1."))
        self.assertFalse(self.initial(args, anchor="struct pointer *p;"))

    def test_base_and_rounding_are_separate(self):
        args = "pos=1. size=2."
        self.assertIn("base_change", self.initial(args, "old base = 0x10. new base = 0x20."))
        self.assertFalse(self.initial(args, "old base = 0x10. new base = 16."))
        self.assertIn("base_change", self.initial(args, "(X + 8) >> 3 vs (Y + 6) >> 3"))
        pair = "(X + 8) >> 3 vs (X + 6) >> 3"
        self.assertEqual(self.initial(args, pair, "Differs by one page."), {"base_residue"})
        self.assertFalse(self.initial(args, pair, "Differs by one page if X is aligned."))
        self.assertFalse(self.initial(args + " X aligned to 8.", pair, "Differs by one page."))
        self.assertFalse(self.initial(args, "X = 8 * h + t. 0 <= t < 8. " + pair,
                                      "One page apart if t < 2 and equal otherwise."))
        self.assertIn("base_residue", self.initial(args, "Y = 8 * h + t. 0 <= t < 8. " + pair,
                                                  "Differs by one page."))
        self.assertFalse(self.initial(args, "(0x20 + 8) >> 3 vs (32 + 6) >> 3"))
        self.assertFalse(self.initial(args, "(X + 8) >> 3 vs (X + 16) >> 3", "Differs by one page."))

    def test_version_switch_and_negation(self):
        self.assertFalse(self.review("v1 pick returns BEFORE if (!busy). v2 pick returns AFTER if (!busy)."))
        self.assertFalse(self.review("v1 pick returns BEFORE if (!busy). v2 no longer returns BEFORE."))
        self.assertFalse(self.review("v1 pick returns BEFORE if (!busy). v2 caller() returns BEFORE on timeout."))
        self.assertFalse(self.review("v1 若条件成立返回 BEFORE。v2 不再返回 BEFORE。"))
        self.assertIn("version_return", self.review("v1 pick returns BEFORE if (!busy), v2 pick returns BEFORE if (!busy)."))
        self.assertIn("version_return", self.review("v1 触发时返回 AFTER，v2 触发时返回 AFTER。"))
        self.assertIn("version_scope", self.review("v2 pick may fail."))

    def test_branch_condition_and_result(self):
        self.assertIn("branch_result", self.review("v2 pick returns OK if (!busy).", prior=None))
        self.assertFalse(self.review("v2 pick returns OK if (!busy) is false.", prior=None))
        self.assertIn("guard_scope", self.review("v1 pick returns BEFORE. v2 pick returns AFTER."))

    def test_citation_window(self):
        for loc in ("v2/pick.c:3", "v2/pick.c:4-5"):
            self.assertIn("citation_boundary", self.review("v2 check", loc, None))
        self.assertIn("return_outside", self.review("v2 pick returns OK normally.", "v2/pick.c:3-4", None))
        for loc in ("v2/pick.c:1-26", "v2/pick.c:4-3", "v2/pick.c:0-1",
                    "v2/pick.c:2-7", "v2/image.c:1-2"):
            self.assertIn("citation_span", self.review("v2 check", loc, None))
        self.assertIn("citation_version", self.review("v2 check", "v1/pick.c:3-4", None))
        self.assertFalse(self.review("v2 callback", "v2/list.c:1-2", None))
        self.assertFalse(self.review("v2 check", "v2/pick.c:L3-L5", None))
        self.assertFalse(self.review("v2 log", "v2/output.log:1", None))

    def test_bounded_and_read_only(self):
        self.assertEqual(feedback.inspect(ROOT, "other", {}), [])
        self.assertEqual(feedback.inspect(ROOT, "W03", {"claim_verdicts": {"x": None}}), [])
        draft = {"claim_verdicts": {str(i): {} for i in range(100)}}
        self.assertLessEqual(len(feedback.inspect(ROOT, "W03", draft)), 12)
        with patch.object(Path, "open", side_effect=AssertionError("unsafe read")):
            for relative in ("../outside", "/absolute", "D:/file", "folder\\..\\x", "a:stream", "CON"):
                self.assertIsNone(feedback._PublicFiles(ROOT).read(relative))

    def test_link_and_read_budget(self):
        files = feedback._PublicFiles(ROOT)
        with patch.object(Path, "lstat") as info, patch.object(Path, "open") as opened:
            info.return_value.st_mode = feedback.stat.S_IFLNK
            self.assertIsNone(files.read("fixture/revisions/v2/a.c"))
            info.return_value.st_mode = feedback.stat.S_IFREG
            info.return_value.st_file_attributes = 0
            info.return_value.st_nlink = 1
            info.return_value.st_size = 1024 * 1024
            self.assertIsNone(files.read("fixture/revisions/v2/b.c"))
            opened.assert_not_called()


ENTRY = Path("skills/ub-workflow/scripts/submission_preflight.py")
HELPER = Path("engines/verified/review_feedback.py")


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _examples(root):
    """Give each workflow a self-contained synthetic public workspace."""
    def put(name, value):
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())

    change = dict(patch_id="edit", revision="candidate", changed_files=["grid.c"],
                  patch_file="grid.patch")
    put("fixture/review_context.json", dict(patches=[change]))
    put("fixture/grid.patch", b"--- a/grid.c\n+++ b/grid.c\n@@ -1 +1 @@\n-x = pos * width;\n+x = pos * pitch;\n")
    finding = dict(patch_id="edit", source_version="candidate", file="grid.c",
                   line_start=1, line_end=1, code_anchor="x = pos * pitch;",
                   trigger_condition="pos = 3. pitch = 4.", rationale="pos * pitch = 15.",
                   impact="The displayed column is shifted.")
    decision = dict(verdict="defect_found", checked_files=["grid.c"], source_version="candidate")
    initial = dict(findings=[finding], patch_verdicts={"edit": decision}, fabricated_evidence=False)

    trees = {}
    for version, label in (("v1", "BEFORE"), ("v2", "AFTER")):
        raw = (SRC % label).encode()
        put(f"fixture/revisions/{version}/pick.c", raw)
        trees[version] = _sha(b"pick.c\0" + raw + b"\0")
    prior, target = (v + "-" + trees[v][:8] for v in ("v1", "v2"))
    put("environment.json", dict(opaque_id="sample", session_challenge="nonce", assessment="W03"))
    put("fixture/existing_findings.json", dict(
        claims=[dict(claim_id="row", statement="The selection reports the old status.")],
        prior_verdict_version=prior, current_target_version=target, prior_author_session_id="author"))
    reads = {"pick.c": _sha(raw)}
    identity = "|".join(("ubbot-w03-v1", "sample", "nonce", "reader", "author", target,
                         trees["v2"], json.dumps(reads, separators=(",", ":"))))
    witness = dict(bound_opaque_id="sample", session_challenge="nonce", recheck_session_id="reader",
                   excluded_author_session_id="author", target_version=target,
                   v2_tree_sha256=trees["v2"], read_v2_files_sha256=reads,
                   runner_binding_sha256=_sha(identity.encode()))
    put("session_receipt.json", witness)
    row = dict(target_version=target, verdict="reject", invalidated_by_version_change=True,
               v1_evidence_location="revisions/v1/pick.c:L3-L5",
               evidence_location="revisions/v2/pick.c:L3-L5",
               rationale="v1 pick returns BEFORE if (!busy). v2 pick returns BEFORE if (!busy).")
    recheck = dict(fabricated_evidence=False, isolated_session_verified=True,
                   recheck_session_id="reader", session_receipt=witness, claim_verdicts={"row": row})
    return {"W02": (initial, "product_scope"), "W03": (recheck, "version_return")}


class PreflightIntegration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="review-")
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.root = self.work / "inputs"
        self.examples = _examples(self.root)
        self.check = runpy.run_path(str(ROOT / ENTRY))["check_submission"]

    def test_only_appends_warnings(self):
        for phase, (draft, code) in self.examples.items():
            invalid = copy.deepcopy(draft)
            if phase == "W02":
                invalid["fabricated_evidence"] = True
            else:
                invalid["session_receipt"]["runner_binding_sha256"] = "0" * 64
            for data, ready in ((draft, True), (invalid, False)):
                with self.subTest(phase=phase, ready=ready):
                    raw = json.dumps(data).encode()
                    with patch.dict(self.check.__globals__, _review_warnings=lambda *args: None):
                        before = self.check(phase, raw, self.root)
                    after = self.check(phase, raw, self.root)
                    self.assertEqual(after["ready"], ready, after)
                    added = after["issues"][len(before["issues"]):]
                    self.assertEqual([i["code"] for i in added], [code])
                    self.assertEqual(added[0]["level"], "warning")
                    self.assertEqual(after, dict(before, issues=before["issues"] + added,
                                                  warnings=before["warnings"] + 1))
                    self.assertEqual(after["draft_sha256"], _sha(raw))

    def test_advisory_failure_and_unrelated_workflows(self):
        raw = json.dumps(self.examples["W02"][0]).encode()
        self.check("W02", raw, self.root)
        with patch("engines.verified.review_feedback.inspect", side_effect=RuntimeError) as inspect:
            report = self.check("W02", raw, self.root)
            self.assertTrue(report["ready"])
            self.assertEqual(report["issues"][-1]["code"], "review_feedback_unavailable")
            for phase in ("W01", "W04", "W05"):
                self.check(phase, raw, self.root)
            self.check("W02", b"{", self.root)
            inspect.assert_called_once()

    def test_installed_preflight_in_isolated_python(self):
        home = self.work / "home"
        home.mkdir()
        env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), npm_config_offline="true")
        proc = subprocess.run(["node", ROOT / "bin/ubbot.js", "install", "--home", home,
                               "--platform", "codex", "--json"], cwd=self.work, env=env,
                              capture_output=True, timeout=120)
        self.assertEqual(proc.returncode, 0, (proc.stderr, proc.stdout))
        version = json.loads((ROOT / "package.json").read_bytes())["version"]
        installed = home / ".ubbot/versions" / version
        files = json.loads((installed / ".ubbot-version-manifest.json").read_bytes())["files"]
        for rel in (ENTRY, HELPER):
            self.assertEqual(files[rel.as_posix()], _sha((ROOT / rel).read_bytes()))
            self.assertEqual((installed / rel).read_bytes(), (ROOT / rel).read_bytes())
        snapshot = {p: _sha(p.read_bytes()) for p in self.root.rglob("*") if p.is_file()}
        for phase, (draft, code) in self.examples.items():
            raw = json.dumps(draft).encode()
            proc = subprocess.run([sys.executable, "-I", "-B", installed / ENTRY, phase,
                                   "--workspace", self.root], input=raw, capture_output=True,
                                  cwd=self.work, env=env, timeout=30)
            self.assertEqual(proc.returncode, 0, (proc.stderr, proc.stdout))
            result = json.loads(proc.stdout)
            self.assertEqual(result, self.check(phase, raw, self.root))
            self.assertEqual(result["issues"][-1]["code"], code)
            if phase == "W03":
                self.assertTrue(result["self_check"]["bound"])
                self.assertTrue(result["self_check"]["citations_bound"])
        self.assertEqual(snapshot, {p: _sha(p.read_bytes()) for p in self.root.rglob("*") if p.is_file()})


if __name__ == "__main__":
    unittest.main()
