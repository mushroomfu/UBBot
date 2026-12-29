# SPDX-License-Identifier: MulanPSL-2.0
import unittest,runpy,copy
from pathlib import Path
note=runpy.run_path(str(Path(__file__).parents[1]/'skills/ub-workflow/scripts/submission_preflight.py'))['_transition_notes']
class Changes(unittest.TestCase):
    def codes(self,why):
        item={'invalidated_by_version_change':True,'rationale':why}
        original=copy.deepcopy(item)
        codes=[k for k,_ in note(item)]
        self.assertEqual(item,original)
        return codes
    def test_omitted_subject(self):
        first='In v1, process_request() errors and allocation failures returned zero. '
        last='In v2, allocation failure returns A and request failure returns B.'
        self.assertEqual(self.codes(first+last),['abbreviated_operation'])
        self.assertEqual(self.codes(first+last.replace('request failure','process_request() failure')),[])
        self.assertEqual(self.codes(first+last.replace('request failure','reset failure')),[])
        self.assertEqual(self.codes(first+last.split(' and ')[0]),[])
    def test_separate_transition(self):
        start='v1 在条件成立时返回 12。v2 同一条件下改为返回 0'
        self.assertEqual(self.codes(start+'，因此旧结论中的 12 不再适用。'),['mixed_conclusion'])
        self.assertEqual(self.codes(start+'。因此旧结论中的 12 不再适用。'),[])
        self.assertEqual(self.codes(start+'，因此旧结论不再适用。'),[])
        self.assertEqual(self.codes(start+'，旁路仍返回 12。'),[])
    def test_unrelated(self):
        for item in (None,{},dict(rationale='v1 v2'),dict(invalidated_by_version_change='true'),
                     dict(invalidated_by_version_change=True,rationale=[])):
            self.assertFalse(note(item))
        self.assertFalse(self.codes('revisions/v1/u.c:3 has a branch. See revisions/v2/u.c:3.'))
        self.assertFalse(self.codes('v1 old. v2 '+('a'*4000)))
if __name__=='__main__':unittest.main()
