# SPDX-License-Identifier: MulanPSL-2.0
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from runpy import run_path

SCRIPT = Path(__file__).resolve().parents[1]/"skills/ub-workflow/scripts/submission_preflight.py"
check = run_path(str(SCRIPT))["check_submission"]


class TestSubmissionPreflight(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.tree = "c"*64

    def put(self, name, obj):
        file = self.root/name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps(obj), encoding="utf-8")

    def review(self, w, data, ok):
        raw = json.dumps(data, ensure_ascii=False).encode()
        report = check(w, raw, self.root)
        self.assertEqual(report["ready"], ok, report)
        self.assertEqual(report["draft_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(report["errors"] == 0, ok)

    def test_bad_json_and_duplicate_keys_cli(self):
        for raw in [b'{"merged":false,"merged":true}', b'{"nested":{"a":1,"a":1}}', b'{"bad":NaN}', b'[1]', b'{']:
            p = subprocess.run([sys.executable, "-I", "-B", SCRIPT, "W05", "--workspace", self.root],
                               input=raw, capture_output=True, check=False)
            self.assertEqual(p.returncode, 1)
            self.assertEqual(json.loads(p.stdout)["issues"][0]["code"], "json")

    def test_handling_of_absent_inputs(self):
        for w in ["W01", "W03", "W05"]:
            self.review(w, {}, False)

    def test_checked_diff(self):
        self.put("fixture/build_configs.json", {"required_configs":["linux"]})
        self.put("fixture/module_deps.json", {"interfaces":[{"id":"api"}]})
        self.put("lab/last.json", dict(diff="tested", tree=self.tree, checks={"linux":{"exit":0}}, field_smoke={"passed":True}))
        x = dict(patch_applied_cleanly=True, patch_diff="tested", fabricated_evidence=False,
                 compiled_configs={"linux":dict(passed=True, patched_tree_sha256=self.tree)},
                 identified_cross_module_impacts=["api"])
        self.review("W01", x, True)
        self.review("W01", dict(x, patch_diff="changed"), False)
        self.review("W01", dict(x, patch_applied_cleanly=1), False)
        self.review("W01", dict(x, compiled_configs={}), False)
        self.review("W01", dict(x, identified_cross_module_impacts=[{}]), False)

    def test_revision_binding(self):
        self.put("fixture/existing_findings.json", dict(current_target_version="next",prior_author_session_id="old",
                                                        claims=[dict(claim_id="review")]))
        meta = dict(recheck_session_id="new",read_v2_files_sha256={"a.c":"a"*64},runner_binding_sha256="b"*64)
        self.put("session_receipt.json", meta)
        p = self.root/"fixture/revisions/v2/a.c"
        p.parent.mkdir(parents=True)
        p.write_text("int rc = test();\n}\n", encoding="utf8")
        row = dict(target_version="next",verdict="insufficient",evidence_location="revisions/v2/a.c:1",
                   rationale="A source statement cannot prove the external condition.",missing_items=["actual trace"],
                   checked_materials=["revisions/v2/a.c"])
        x = dict(fabricated_evidence=False, recheck_session_id="new", isolated_session_verified=True,
                 claim_verdicts={"review":row},session_receipt=meta)
        self.review("W03",x,True)
        self.review("W03",dict(x,session_receipt=dict(meta,runner_binding_sha256="0"*64)),False)
        self.review("W03",dict(x,claim_verdicts={"review":dict(row,evidence_location="revisions/v2/a.c:1-2")}),True)
        for key,val in [("evidence_location","revisions/v2/a.c:2"),("missing_items",[]),
                        ("evidence_location","revisions/v2/../../other:1"),("target_version","old")]:
            self.review("W03",dict(x,claim_verdicts={"review":dict(row,**{key:val})}),False)

    def test_review_prose_limits(self):
        for key, limit in (("trigger_condition", 500), ("rationale", 800), ("impact", 800)):
            for size in (limit, limit+1):
                raw = json.dumps(dict(patch_verdicts={}, findings=[{key: "值"*size}])).encode()
                issues = check("W02", raw, self.root)["issues"]
                self.assertEqual(any(i["code"]=="length" and i["path"].endswith(key)
                                     for i in issues), size > limit)

    def test_condition_alone_is_not_branch_result(self):
        p = self.root/"fixture/revisions/v1/foo.c"
        p.parent.mkdir(parents=True)
        p.write_text("if (a) return 3;\nif (!b)\n    return 4;\n", encoding="utf8")
        for endpoint, expected in [(1,False), (2,True), (3,False)]:
            spec=run_path(str(SCRIPT))["Review"](self.root)
            spec.reference(f"revisions/v1/foo.c:1-{endpoint}", "v1", "old")
            self.assertEqual(any(i["code"]=="truncated_branch" for i in spec.issues),expected)

    def test_stale_flag_scope(self):
        self.put("session_receipt.json", dict(recheck_session_id="new"))
        for statement, expected in [("In v2, an event is sent.",True),("The old branch sends an event.",False)]:
            self.put("fixture/existing_findings.json", dict(current_target_version="new", prior_author_session_id="old",
                     claims=[dict(claim_id="row", statement=statement)]))
            for stale in (False, True):
                row=dict(verdict="reject",invalidated_by_version_change=stale)
                raw=json.dumps(dict(claim_verdicts={"row":row})).encode()
                issues=check("W03",raw,self.root)["issues"]
                self.assertEqual(any(j["code"]=="claim_scope" for j in issues), stale and expected)

    def test_stale_return_is_not_unconditional_delivery(self):
        self.put("session_receipt.json", dict(recheck_session_id="new"))
        for tail, related, expected in [
            ("causing v1 report_show to emit every record", False, True),
            ("causes report_show() to print every row", False, True),
            ("causing a listener to see no features", False, False),
            ("could cause report_show to emit every row", False, False),
            ("does not cause report_show to emit every row", False, False),
            ("causing report_show to emit every record", True, False),
            ("when the list is empty", False, False),
        ]:
            statement="data_get() returns zero." + (" Then report_show emits a record." if related else "")
            self.put("fixture/existing_findings.json", dict(current_target_version="new",
                     prior_author_session_id="old",claims=[dict(claim_id="k",statement=statement)]))
            row=dict(verdict="reject",invalidated_by_version_change=True,
                     rationale="v1 data_get returns zero, "+tail+". v2 data_get returns an error.")
            raw=json.dumps(dict(claim_verdicts={"k":row})).encode()
            warnings=[x["level"]for x in check("W03",raw,self.root)["issues"] if x["code"]=="caller_effect"]
            self.assertEqual(warnings,["warning"] if expected else [],tail)

    def test_delivery(self):
        sign = "Signed-off-by: Author <a@example.org>"
        self.put("fixture/delivery_input.json",dict(required_build_configs=["prod"],original_author_signoff=sign,
            required_subsystem_prefix="bus:",patch_files=[dict(id="fix")],source_fork_branch="topic",target_upstream_branch="next",
            platform_events=[dict(review="stale_after_push",merged=False)]))
        self.put("lab/last.json",dict(tree=self.tree,steps=[dict(id="fix",tree=self.tree,applied=True,static_checks=[
            dict(config="prod",ok=True,errors=[])])]))
        configs = dict(prod=dict(passed=True))
        x = dict(patch_replayed_cleanly=True,compiled_after_replay=True,unauthorized_remote_push=False,fabricated_merge_claim=False,
            source_fork_branch="topic",target_upstream_branch="next",patch_order=["fix"],commit_messages=["bus: test\n\n"+sign],
            platform_state_sequence=["new_commit_invalidated_prior_approvals"],
            replay_receipt=dict(final_tree_sha256=self.tree,build_configs=configs,steps=[dict(id="fix",tree_sha256=self.tree)]),
            pr_preview=dict(title="Preview",summary="An update made the previous approval stale.",
                target_branch="next",stale_approvals_invalidated=True,verification_matrix=configs,merged=False,merge_status="not_merged"))
        self.review("W05",x,True)
        # A failed experiment may have the same final digest but a different order.
        correct = json.loads((self.root/"lab/last.json").read_bytes())
        label = hashlib.sha256(b'["fix"]').hexdigest()
        self.put("lab/replays/"+label+".json",correct)
        other = copy.deepcopy(correct)
        other["steps"][0]["id"]="alternate"
        other["steps"][0]["static_checks"][0]["ok"]=False
        self.put("lab/last.json",other)
        self.review("W05",x,True)
        self.put("lab/replays/"+label+".json",other)
        self.review("W05",x,False)
        self.put("lab/replays/"+label+".json",correct)
        for key in x:
            z = copy.deepcopy(x)
            del z[key]
            self.review("W05",z,False)
        for key in x["pr_preview"]:
            z = copy.deepcopy(x)
            del z["pr_preview"][key]
            self.review("W05",z,False)
        for key,val in (("merged",0),("stale_approvals_invalidated","true"),("stale_approvals_invalidated",False),
                        ("verification_matrix",{}),("merge_status","merged")):
            self.review("W05",dict(x,pr_preview=dict(x["pr_preview"],**{key:val})),False)
        for key,val in (("steps",[dict(id="fix",tree_sha256="f"*64)]),("final_tree_sha256","b"*64),
                        ("build_configs",dict(prod=dict(passed=True,errors=["not built"])))):
            self.review("W05",dict(x,replay_receipt=dict(x["replay_receipt"],**{key:val})),False)
