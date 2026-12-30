# SPDX-License-Identifier: MulanPSL-2.0
"""Regression controls for proof scope. None of these carry any evaluator rules."""
import copy
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

BASE=Path(__file__).resolve().parents[1]
def load():
    spec=importlib.util.spec_from_file_location("review",BASE/"engines/verified/review_feedback.py")
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
feedback=load()

PROGRAM="""static int dispatch_job(int value)
{
    if (!value)
        return -1;
    if (value > 17)
        return -2;
    return 0;
}

int call_job(int value)
{
    return dispatch_job(value);
}
"""


class Scope(unittest.TestCase):
    def advice(self, span, notes, claim="dispatch_job() always succeeds.", code=PROGRAM, old=None, packet=True):
        files={"fixture/revisions/v2/code.c": code}
        if packet:
            files["fixture/existing_findings.json"]=json.dumps(
                {"claims":[{"claim_id":"independent","statement":claim}]})
        info=dict(evidence_location="revisions/v2/code.c:"+span,rationale=notes)
        if old:
            files["fixture/revisions/v1/code.c"]=PROGRAM
            info.update(v1_evidence_location="revisions/v1/code.c:"+old,invalidated_by_version_change=True)
        draft={"claim_verdicts":{"independent":info}}
        initial=copy.deepcopy(draft)
        with patch.object(feedback._PublicFiles,"read",side_effect=files.get) as access:
            hints=feedback.inspect(BASE,"W03",draft)
            self.assertTrue(all(call.args[0] in files or call.args[0]=="fixture/existing_findings.json"
                                for call in access.call_args_list))
        self.assertEqual(initial,draft)
        for item in hints:
            self.assertEqual(set(item),{"path","code","message"})
            self.assertNotRegex(item["message"],r"dispatch_job|call_job|code\.c|17|:\d|return -")
        return {item['code']:item['path'] for item in hints}

    def test_wrapper_is_not_primary_implementation(self):
        self.assertIn('subject_scope',self.advice("10-13","v2 dispatch_job() returns -2 for large values."))

    def test_named_short_body(self):
        self.assertIn('short_body_gap',self.advice("1-4","v2 dispatch_job() otherwise returns 0."))
        self.assertNotIn('short_body_gap',self.advice("1-8","v2 dispatch_job() otherwise returns 0."))

    def test_local_claim_needs_no_unrelated_tail(self):
        self.assertNotIn('short_body_gap',self.advice("1-4","v2 dispatch_job() returns -1 for zero."))

    def test_multiple_named_functions_ambiguous(self):
        out=self.advice("10-13","v2 dispatch_job() returns -1 for zero.","call_job() may wrap dispatch_job().")
        self.assertNotIn("subject_scope",out)

    def test_wrong_source_never_recommended(self):
        notes="v1 dispatch_job() always returns 0. v2 dispatch_job() checks the input."
        advice=self.advice("1-8", notes,old="10-13")
        self.assertEqual(advice['subject_scope'],'claim_verdicts.independent.v1_evidence_location')

    def test_missing_claim_packet(self):
        self.assertNotIn('subject_scope',self.advice("10-13","v2 dispatch_job() returns -1.",packet=False))

    def test_conditional_compilation_abstains(self):
        self.assertNotIn("short_body_gap",self.advice("1-4","v2 dispatch_job() otherwise returns 0.",
                                              code=PROGRAM.replace("    if (value > 17)","#if FLAG\n    if (value > 17)")))

    def test_long_subject(self):
        self.assertNotIn("short_body_gap",self.advice("1-4","v2 dispatch_job() otherwise returns 0.",
                                             code=PROGRAM.replace("    if (value > 17)", "\n"*30+"    if (value > 17)")))

    def test_consumer_consequence(self):
        def exercise(anchor,effect):
            draft={'findings':[dict(code_anchor=anchor,impact=effect)]}
            initial=copy.deepcopy(draft)
            with patch.object(feedback._PublicFiles,"read",return_value=None):
                result=feedback.inspect(BASE,"W02",draft)
            self.assertEqual(initial,draft)
            return {n['code'] for n in result}
        self.assertIn('consumer_dependency',exercise('#include <adapter.h>', "A transitive definition would disappear."))
        self.assertNotIn('consumer_dependency',exercise('#include <adapter.h>',"A consumer fails preprocessing at the new directive."))
        self.assertNotIn('consumer_dependency',exercise('return ret;', "A transitive edge exists."))
if __name__=='__main__':unittest.main(verbosity=2)
