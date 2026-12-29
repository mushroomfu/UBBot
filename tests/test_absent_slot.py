# SPDX-License-Identifier: MulanPSL-2.0
from pathlib import Path
import runpy
import copy
import unittest

inspect = runpy.run_path(str(Path(__file__).parents[1]/'skills/ub-workflow/scripts/preflight_w02.py'))['_check_consumer_bounds']


class AbsentSlot(unittest.TestCase):
    def warnings(self, effect, trigger='small', profile=None):
        fixture = profile or dict(profile_id='small', ctrlq_vl_bitmap='0x0090',
                                  ctp_sl=[8], ue_sl_vl_map={'8':4})
        row = dict(trigger_condition=trigger, rationale='separate mapping', impact=effect)
        before = copy.deepcopy((row,fixture))
        records = []
        inspect(row,[fixture],'finding',lambda field, code, message:records.append((field,code)))
        self.assertEqual(before,(row,fixture))
        return ('finding.impact','absent_slot_comparison') in records

    def test_configured_lane_is_not_a_prior_read(self):
        for text in ['7 instead of 4','7 rather than request VL 4','7 vs. the expected request VL 4','7 而非 4']:
            self.assertTrue(self.warnings('cdma_cfg_ctp_vl sl_idx=1 reads '+text),text)

    def test_new_guard_is_not_an_old_return(self):
        self.assertTrue(self.warnings('cdma_cfg_ctp_vl sl_idx=1 passes the -EINVAL guard, reads 7 instead of 4'))
        self.assertFalse(self.warnings('cdma_cfg_ctp_vl sl_idx=1 reads 7 instead of 4. Returned -EINVAL on baseline.'))

    def test_check_scope(self):
        start = 'cdma_cfg_ctp_vl sl_idx=1 reads 7 instead of 4'
        for phrase in (start+' (old access rejected)',start+' baseline -EINVAL',start+'，原数组越界',
                       start.replace('sl_idx=1','sl_idx=0'), start.replace('sl_idx=1','sl_idx=5'),
                       start.replace('instead of 4','instead of 6'),start+' or sl_idx=0',
                       'other_reader sl_idx=1 reads 7 instead of 4'):
            self.assertFalse(self.warnings(phrase),phrase)
        self.assertFalse(self.warnings(start,trigger='another'))
        self.assertFalse(self.warnings(start,profile={'profile_id':'small'}))


if __name__=='__main__':
    unittest.main()
