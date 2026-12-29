# SPDX-License-Identifier: MulanPSL-2.0
import copy
import runpy
import unittest
from pathlib import Path

api = runpy.run_path(str(Path(__file__).resolve().parents[1] / "skills/ub-workflow/scripts/preflight_w02.py"))


class ScopeChecks(unittest.TestCase):
    def collect(self, effect, basis="old offset=4 bytes, new offset=9 bytes", profiles=None):
        row=dict(trigger_condition='sample_A, id=1', rationale=basis, impact=effect)
        base=copy.deepcopy(row)
        seen=[]
        if profiles is None:
            profiles=[dict(config_id='sample_A', kernel_page_size_bytes=8),
                      dict(config_id='sample_B', kernel_page_size_bytes=16)]
        api['_scoped_quantities'](row,'sample_A',profiles,8,4,'x',lambda f,c,m:seen.append((f,c)))
        self.assertEqual(row,base)
        return seen

    def test_exhaustive_page_residues(self):
        for page in (1,2,4,8,16,32,64):
            for a in range(2*page+1):
                for b in range(2*page+1):
                    truth={(i+b)//page-(i+a)//page for i in range(page)}
                    self.assertEqual(api['_page_steps'](a,b,page),truth)
        self.assertEqual(api['_page_steps'](4096,0,4096),{-1})
        for invalid in (0,12,-1,True,None,2**64):
            with self.assertRaises(ValueError):
                api['_page_steps'](4,5,invalid)

    def test_same_base_and_direction(self):
        self.assertEqual(self.collect('PFN delta=3.'),[('x.impact','page_step_conflict')])
        self.assertEqual(self.collect('PFN delta=1'),[('x.impact','unbound_page_step')])
        self.assertEqual(self.collect('PFN delta=1 for an aligned base.'),[])
        self.assertEqual(self.collect('PFN delta=0 if the residue changes.'),[])
        self.assertEqual(self.collect('PFN delta=-1','原始偏移量为8字节，新偏移量为0字节'),[])
        self.assertEqual(self.collect('页号差为1。','原始偏移量为8字节，新偏移量为0字节'),
                         [('x.impact','page_step_conflict')])

    def test_profile_literals_are_local(self):
        self.assertEqual(self.collect('sample_A PAGE_SHIFT=3. sample_B PAGE_SIZE=16.'),[])
        self.assertEqual(self.collect('sample_B PAGE_SIZE=8.'),[('x.impact','literal_profile_conflict')])
        self.assertEqual(self.collect('sample_A PAGE_SHIFT=3 and sample_B PAGE_SHIFT=4'),[])
        self.assertEqual(self.collect('For sample_A, not PAGE_SIZE=9.'),[])
        self.assertEqual(self.collect('sample_A PAGE_SIZE=4+4'),[])
        self.assertEqual(self.collect('sample_A PAGE_SIZE=8 KiB'),[])

    def test_uncertain_pairs_do_not_supply_values(self):
        for statement in ('PFN delta=4+1','PFN delta=3.5','PFN delta=3 or 4',
                          'PFN delta=7 if the initial address was changed','sample_B PFN delta=7'):
            self.assertEqual(self.collect(statement),[])
        for basis in ('old offset=4 bytes','old offset=4 bytes. old offset=6 bytes.',
                      'old offset=4 KiB. new offset=9 bytes','old offset=4 bytes, new offset=9 bytes + x'):
            self.assertEqual(self.collect('PFN delta=10',basis),[])
        self.assertEqual(self.collect('PFN delta=5',profiles=[{},dict(config_id='sample_A')]),[])

    def test_index_path_with_separate_page_conversion(self):
        row=dict(code_anchor="item->id * PAGE_SIZE;", trigger_condition="sample_A item->id=1", rationale="old item->id * DEV_HW_PAGE_SIZE", impact="PFN changes.")
        def review(**options):
            hints=[]
            api['_index_conversion_scope'](dict(row,**options),'sample_A',16,4,'field',lambda f,c,m:hints.append(c))
            return hints
        self.assertEqual(review(),['frame_case_split'])
        self.assertEqual(review(code_anchor='PAGE_SIZE * item->id;'),['frame_case_split'])
        self.assertEqual(review(trigger_condition='sample_A item->id=4'),[])
        self.assertEqual(review(trigger_condition='sample_A item->id=2, item->id=3'),[])
        self.assertEqual(review(trigger_condition='sample_A other->id=2'),[])
        self.assertEqual(review(rationale='old sample->id * DEV_HW_PAGE_SIZE'),[])
        self.assertEqual(review(impact='PFN changes depending on the alignment'),[])
        self.assertEqual(review(impact='The resulting byte address changes.'),[])
        self.assertEqual(review(code_anchor='PAGE_SIZE * item->id + n'),[])

    def test_initial_state_and_reached_state(self):
        for trigger,flag in [('Fresh allocation, prior count=0',True),
                             ('全新对象 count 为零',True),
                             ('if fresh allocation starts with count=0',False),
                             ('fresh allocation, count=20',False),
                             ('after initialization, size=0',False),
                             (None,False)]:
            result=[]
            api['_precondition_review'](dict(trigger_condition=trigger),'field',lambda k,c,msg:result.append(c))
            self.assertEqual(result,['initial_state_at_use'] if flag else [])


if __name__=='__main__':unittest.main()
