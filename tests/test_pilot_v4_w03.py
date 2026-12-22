# SPDX-License-Identifier: MulanPSL-2.0
"""Synthetic revisions only. No evaluator, archived response or model is needed."""
import copy
import difflib
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from engines.recheck_component import run_isolated_recheck_process
from engines.recheck_sources import verify_source_binding


class PairedSourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.name = "lib/sample.c"
        self.old = "int read_item(void)\n{\n    if (!p->item) return 5;\n    return 8;\n}\n"
        self.new = self.old.replace("return 5", "return 7")
        self.claim = "When p->item is NULL, read_item() returns 7."

    def prepare(self):
        versions = []
        for label, text in (("v1", self.old), ("v2", self.new)):
            path = self.root / "revisions" / label / self.name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode())
            tree = hashlib.sha256(self.name.encode() + b"\0" + text.encode() + b"\0").hexdigest()
            versions.append(label + "-" + tree[:8])
        claims = [dict(claim_id="example", prior_version=versions[0], statement=self.claim,
                       suspected_scope=self.name + ": read_item")]
        meta = dict(prior_author_session_id="owner", prior_verdict_version=versions[0],
                    current_target_version=versions[1], claims=claims)
        (self.root / "existing_findings.json").write_bytes(json.dumps(meta).encode())
        patch = "".join(difflib.unified_diff(self.old.splitlines(True), self.new.splitlines(True),
                                             "a/" + self.name, "b/" + self.name))
        return dict(change_id="change", source_commit=versions[1], patch_text=patch, findings=claims,
                    reviewer_session_id="owner", versioned_source_root=self.root)

    def check(self, expected, params=None):
        result = run_isolated_recheck_process(**(params or self.prepare()))
        row, = result["verdicts"]
        self.assertEqual(expected, row["verdict"], row)
        self.assertEqual(expected == "insufficient", bool(row["missing_materials"]))
        return result

    def test_bound_worker_reads_and_verdict_replay(self):
        report = self.check("support")
        self.assertTrue(report["independent_session"] and report["source_bundle_verified"])
        self.assertTrue(verify_source_binding(report))
        row, = report["verdicts"]
        self.assertTrue(row["evidence_complete"])
        self.assertEqual(row["category"], "guarded_return")
        for ref, label in zip(row["source_evidence"], ("v1", "v2"), strict=True):
            self.assertEqual(ref["path"], "revisions/" + label + "/" + self.name)
            raw = (self.root / ref["path"]).read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), ref["sha256"])
            self.assertEqual(ref["sha256"], report["session_receipt"]["read_materials_sha256"][ref["path"]])
            lines = raw.splitlines(True)[ref["start_line"] - 1:ref["end_line"]]
            self.assertEqual(hashlib.sha256(b"".join(lines)).hexdigest(), ref["range_sha256"])
        second = self.check("support")
        self.assertNotEqual(report["recheck_session_id"], second["recheck_session_id"])
        for key in ("recheck_session_id", "source_commit", "patch_sha256"):
            self.assertFalse(verify_source_binding({**report, key: "different"}))
        forged = copy.deepcopy(report)
        forged["verdicts"][0]["source_evidence"][0]["start_line"] += 1
        self.assertFalse(verify_source_binding(forged))
        forged["session_receipt"] = second["session_receipt"]
        self.assertFalse(verify_source_binding(forged))

    def test_target_not_prior_controls_result(self):
        self.claim = self.claim.replace("7", "5")
        self.check("reject")
        self.old, self.new = self.new, self.old
        self.check("support")

    def test_direct_call_and_conflicting_branch_results(self):
        self.claim = "read_item() calls update()."
        self.new = self.old.replace("if (!p->item) return 5;", "update();")
        self.check("support")
        self.claim = "read_item() does not call update()."
        self.check("reject")
        self.claim = "When p->item is NULL or q is NULL, read_item() returns 5."
        self.new = self.old.replace("return 8;", "if (!q) return 6;\n    return 8;")
        self.check("insufficient")

    def test_incomplete_or_conflicting_materials(self):
        for label in ("v1", "v2"):
            params = self.prepare()
            path = self.root / "revisions" / label / self.name
            path.write_bytes(path.read_bytes() + b"\n")
            self.assertFalse(self.check("insufficient", params)["source_bundle_verified"])
            path.unlink()
            self.check("insufficient", params)
        for override in (dict(patch_text=self.prepare()["patch_text"].replace("return 7", "return 1")),
                         dict(recheck_session_id="owner"), dict(source_commit="wrong"),
                         dict(reviewer_session_id="another"),
                         dict(evidence_materials={"example": {"decisive_verdict": "reject",
                                                               "rationale": "assertion"}})):
            self.check("insufficient", {**self.prepare(), **override})
        params = self.prepare()
        params["findings"][0]["statement"] = "read_item() calls other()."
        self.check("insufficient", params)

    def test_unresolved_caller_external_and_ambiguous_control_flow(self):
        self.claim += " This establishes device behavior."
        self.check("insufficient")
        self.claim = "All devices have the same state."
        self.check("insufficient")
        self.claim = "When p->item is NULL, read_item() returns 7, causing all callers to stop."
        self.check("insufficient")
        self.claim = self.claim.split(", causing")[0]
        for prefix in ("if (ready) ", "return 4; ", "/* if (!p->item) return 7; */ if (ready) "):
            self.new = self.old.replace("if (", prefix + "if (")
            self.check("insufficient")

    def test_indexed_output_requires_matching_table_and_formatted_write(self):
        self.claim = "read_item() omits rows from labels."
        self.old = 'char *labels[] = { { FIRST } };\nint read_item(void)\n{\n    return 0;\n}\n'
        loop = 'for (i = 0; i < ARRAY_SIZE(labels); i++)\n        printf("%s", labels[i]);'
        self.new = self.old.replace("return 0;", loop + "\n    return 0;")
        self.check("reject")
        self.claim = "read_item() prints only cached rows from labels."
        self.check("insufficient")
        self.claim = "read_item() prints rows from labels."
        self.check("support")
        for wrong in (loop.replace("labels[i]", "other[i]"), "/* " + loop + " */",
                      "if (0) " + loop, "return 0; " + loop, loop.replace("%s", "fixed")):
            self.new = self.old.replace("return 0;", wrong + "\n    return 0;")
            self.check("insufficient")
