# SPDX-License-Identifier: MulanPSL-2.0
"""Only public feedback. Synthetic numbers are not solutions to any assignment."""
from copy import deepcopy
import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch

FILE=Path(__file__).resolve().parents[1]/"skills/ub-workflow/scripts/preflight_w02.py"
spec=importlib.util.spec_from_file_location("scope_review", FILE)
module=importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class Editorial(unittest.TestCase):
    def test_different_roles(self):
        pairs=('actual "flags: 96MHz" versus expected "flags: 48MHz"',
               'previous display "flags: 12KB" vs. new display "flags: 36KB"',
               'expected "flags: 16Gbps,12Gbps\\n" -> revised "flags: 16Gbps\\n"')
        for p in pairs:
            with self.subTest(p=p):
                self.assertTrue(module._explicit_display_pair('flags',p))
        for p in ('printed "flags: 96MHz".','actual "flags: 96MHz" versus expected "other_flags: 48MHz"',
                  'actual "flags: 96MHz" versus actual "flags: 48MHz"',
                  'not actual "flags: 9GHz" versus expected "flags: 8GHz"',
                  'actual "flags: 4GHz" versus an unknown output',
                  'pseudoprevious "flags: 50MHz" -> new "flags: 60MHz"'):
            self.assertFalse(module._explicit_display_pair('flags',p),p)

    def test_reserve(self):
        separate=dict(trigger_condition='x'*418,rationale='y'*611,impact='z'*191)
        base=deepcopy(separate)
        note=module._edit_reminder(separate)
        self.assertIn('418/500',note)
        self.assertIn('611/800',note)
        self.assertIn('191/800',note)
        self.assertNotIn("yyy",note)
        self.assertEqual(separate,base)
        self.assertFalse(module._edit_reminder(dict.fromkeys(base,"short text")))

    def exercise(self,trigger,reason,impact):
        sample={"protocol_bit_layout":{"bit1":"slow","bit3":"fast"},
                "sample_register_inputs":[{"case":"first","flags":"0x02"},{"case":"second","flags":"0x08"}]}
        finding={"file":"adapter.c","patch_id":"B","trigger_condition":trigger,
                 "rationale":reason,"impact":impact}
        before=deepcopy(finding)
        messages={}
        with patch.object(module,"_read",return_value=json.dumps({"environment_parameters":sample})):
            module._review_scenarios(Path("."),[finding],lambda path,code,detail:messages.update({code:detail}))
        self.assertEqual(before,finding)
        return messages
    def test_changes(self):
        m=self.exercise("first flags=2. Compare second flags=8.", "bits 1 and 3. "+"A"*685,
                        'actual "flags: 24MHz" versus expected "flags: 72MHz".')
        self.assertIn("combined_input_examples",m)
        self.assertIn("/800",m["combined_input_examples"])
        self.assertNotIn("register_bit",m)
        self.assertNotIn("register_display_scope",m)
        for key in ("1U << 3","1ul << 3","bit3","bits 1,3","第3位"):
            self.assertNotIn("register_bit",self.exercise("first flags=2",key,"observe"))
        for key in ("left << 7", "1U << unknown", "1 << 71", "unexplained bits"):
            self.assertIn("register_bit",self.exercise("first flags=2",key,"observe"))

    def test_bad_input_is_still_reported(self):
        view='actual "flags: 80MHz" versus expected "flags: 40MHz".'
        m=self.exercise("first flags=0x08. flags bit3 set.","1U << 3",view)
        self.assertIn("register_sample",m)
        self.assertIn("register_bit_state",m)
        self.assertIn("register_display_scope",self.exercise("first flags=2","1U << 1",'Printed "flags: 40MHz".'))


class ClaimContinuity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path=FILE.parents[3]/"engines/verified/review_feedback.py"
        module_spec=importlib.util.spec_from_file_location("check_claims",path)
        cls.rev=importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(cls.rev)
    def assess(self,wording,previous="old",where=None,text="v2 read_state returns the status.",verdict="reject"):
        source={"claims":[{"claim_id":"test","prior_version":previous,"statement":wording}]}
        item=dict(verdict=verdict,target_version="current",rationale=text)
        if where:
            item["v1_evidence_location"]=where
        snapshot=deepcopy(item)
        warnings=[]
        files=self.rev._PublicFiles(Path("."))
        with patch.object(files,"read",return_value=json.dumps(source)):
            self.rev._check_subject(files,"test",{},text,lambda a,b,c:warnings.append((a,b,c)),item)
        self.assertEqual(snapshot,item)
        for path,code,note in warnings:
            self.assertEqual(path,"rationale")
            self.assertNotRegex(note,r"read_state|\.c:|true|false|v1-|v2-")
        return [code for _,code,_ in warnings]
    def test_conditional(self):
        for wording in ("The consumer still resets the output.","装载后仍然返回原值。","The logic remains unchanged."):
            self.assertIn("continuity_scope",self.assess(wording))
    def test_already_checked(self):
        w="The consumer still resets the output."
        where="revisions/v1/reader.c:3-7"
        self.assertNotIn("continuity_scope",self.assess(w,where=where,text="v1 uses an older rule. v2 uses the new one."))
        self.assertIn("continuity_scope",self.assess(w,where=where))
        self.assertNotIn("continuity_scope",self.assess(w,previous="current"))
        self.assertNotIn("continuity_scope",self.assess(w,previous=""))
        self.assertNotIn("continuity_scope",self.assess(w,verdict="insufficient"))
        self.assertNotIn("continuity_scope",self.assess("The consumer returns the status."))

if __name__=="__main__":unittest.main()
