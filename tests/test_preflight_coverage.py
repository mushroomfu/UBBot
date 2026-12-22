# SPDX-License-Identifier: MulanPSL-2.0
"""Coverage diagnostics must not decide which edits are defective."""
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

SCRIPTS=Path(__file__).resolve().parents[1]/"skills/ub-workflow/scripts"


class ReviewCoverage(unittest.TestCase):
    def test_parallel_rename(self):
        check=runpy.run_path(str(SCRIPTS/'preflight_w02.py'))['_coverage_recheck']
        sample={
            'a.c':[[('-',1,'row = A_UNIT * i;'),('+',1,'row = B_UNIT * i;')]],
            'b.c':[[('-',3,'q = j * A_UNIT;'),('+',3,'q = j * B_UNIT;')]],
            'c.c':[[('-',5,'k = i;'),('+',5,'k = j;')]],
        }
        meta={'X':{'changed_files':list(sample)}}
        a=dict(file='a.c',patch_id='X',code_anchor='row = B_UNIT * i;')
        b=dict(file='b.c',patch_id='X',code_anchor='q = j * B_UNIT;')
        for items, expected in (([a],1),([a,b],0),([],0)):
            with patch.dict(check.__globals__,_evidence=lambda root,patch,cache,name:sample[name]):
                out=[]
                check(None,meta,items,{},lambda *args:out.append(args))
                self.assertEqual(len(out),expected)
                if expected:
                    self.assertIn('b.c',out[0][2])
                    self.assertEqual(out[0][1],'parallel_change')

    def test_attempt_and_state_citations(self):
        check=runpy.run_path(str(SCRIPTS/'preflight_w04.py'))['_pair_evidence']
        write='ethtool -L port9 combined 35'
        draft={'first_suggestion':{'target_check':'Run '+write}}
        first=['notice',write+' -> exit=1','kernel error']
        other=['notice','ip link set dev port9 down -> exit=0',write+' -> exit=0']
        for a,b,expected in (({2},{2,3},[]),({3},{2,3},['paired_write']),
                             ({2},{3},['state_context']),({2},{2},['paired_write'])):
            out=[]
            check(draft,{'A':(first,a),'B':(other,b)},lambda *args:out.append(args))
            self.assertEqual([x[1] for x in out],expected)
            self.assertTrue(all(x[3]=='warning' for x in out))
        out=[]
        check(draft,{'A':(first,{2}),'B':([other[2].replace("35","351")],{1})},lambda *args:out.append(args))
        self.assertEqual(out,[])

    def test_decision_trace_not_only_symptoms(self):
        check=runpy.run_path(str(SCRIPTS/'preflight_w04.py'))['_decision_evidence']
        raw=['context','request rejected by policy','zero writes detected']
        for lines, refs, expected in [(raw, {3}, 1), (raw, {2,3}, 0), (raw, {2}, 0),
                                      (['notice','no events'], {2}, 0)]:
            out=[]
            check({'A':(lines,refs)},lambda *args:out.append(args))
            self.assertEqual(len(out),expected)
            if expected:self.assertEqual(out[0][1],'decision_trace')

    def test_separate_outcome_hint(self):
        branch=runpy.run_path(str(SCRIPTS/'preflight_w04.py'))['_extra_outcome']
        self.assertTrue(branch("write succeeds, or another hardware timeout occurs"))
        self.assertTrue(branch("write exits zero or while offline it still fails"))
        self.assertFalse(branch("write succeeds and readback becomes 7"))
        self.assertFalse(branch("the observed value is 2 or 3"))

    def test_configuration_and_device_restoration(self):
        missing=runpy.run_path(str(SCRIPTS/"preflight_w04.py"))["_restore_omitted"]
        cmd="Run ethtool -L nic8 combined 32, then set nic8 down and repeat. "
        self.assertTrue(missing(cmd+"Restore link UP."))
        self.assertFalse(missing(cmd+"Restore combined 8 then link UP."))
        self.assertFalse(missing(cmd+"Restore the original setting then return the link UP."))
        self.assertFalse(missing("Collect statistics then restart monitoring."))

    def test_independent_conditions(self):
        weak=runpy.run_path(str(SCRIPTS/"preflight_w04.py"))["_only_persistent_failure"]
        yes="When active the setter is denied; when inactive it succeeds."
        self.assertTrue(weak(yes,"When inactive the setter is still denied."))
        self.assertTrue(weak("When idle and active_flag=0 exit=0, unlike exit=1 at active_flag=1",
                             "When inactive exit=1, matching the active result"))
        self.assertFalse(weak("While inactive exit=0, unlike exit=1 from a previous run",
                              "When inactive exit=1"))
        self.assertFalse(weak(yes,"When active the setter succeeds and the value is applied."))
        self.assertFalse(weak(yes,"When inactive it is denied after the request crossed the check."))
        self.assertFalse(weak("Check the sample output.", "The timer fails."))

    def test_displacement_and_page_size(self):
        check=runpy.run_path(str(SCRIPTS/'preflight_w02.py'))['_mapped_units']
        for obj,delta,expected in [('physical pages',512,1),('device page',8192,0),
                                   ('the raw address',512,0),('the region',1030,1)]:
            alerts=[]
            check(dict(trigger_condition='kernel PAGE_SIZE=8192',
                       impact=f"VMA maps {obj} {delta} bytes beyond the base."),"x",
                  lambda *args:alerts.append(args))
            self.assertEqual(len(alerts),expected)

    def test_distinct_control_state(self):
        check=runpy.run_path(str(SCRIPTS/'preflight_w04.py'))['_suggestion']
        trial="On nic5 UP run ethtool -L nic5 combined 9 and read back the value."
        for step,expected in [("",True),(" Set nic5 down and repeat the same write.", False)]:
            issues=[]
            check(dict(target_check=trial+step,expected_if_true="With nic5 UP the setter fails.",
                       expected_if_false="With nic5 UP the setter succeeds."),
                  lambda *args:issues.append(args))
            self.assertEqual(any(k[1]=="single_phase" for k in issues),expected)

    def test_intervention_prediction(self):
        check=runpy.run_path(str(SCRIPTS/"preflight_w04.py"))["_missing_phase_prediction"]
        for first, second in (("UP","DOWN"),("online","offline"),("locked","unlocked")):
            action=f"Run while {first}. Switch to {second}, repeat."
            self.assertTrue(check(action, f"While {first} the write is blocked."))
            self.assertFalse(check(action, f"While {first} the write is blocked. While {second}, it succeeds."))
        self.assertFalse(check("UP control and DOWN trial","UP fails; with netif_running=0 write succeeds."))
        self.assertFalse(check("One sample","succeeds"))

    def test_return_codes_and_explanations_are_separate(self):
        check=runpy.run_path(str(SCRIPTS/"preflight_w04.py"))["_only_persistent_failure"]
        yes="While active the setter is denied. While inactive it returns 0."
        self.assertTrue(check(yes,"While inactive the setter is still denied."))
        self.assertTrue(check(yes,"While inactive it fails; the active gate is not the cause."))
        self.assertFalse(check(yes,"While active it returns 0 and the readback changes."))
        self.assertFalse(check(yes,"In the inactive state it fails; in the active state the write succeeds."))
        self.assertFalse(check(yes,"While inactive the request crossed the check but still failed."))
