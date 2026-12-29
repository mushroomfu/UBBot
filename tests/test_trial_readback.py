# SPDX-License-Identifier: MulanPSL-2.0
import unittest
import runpy
from pathlib import Path
check=runpy.run_path(str(Path(__file__).resolve().parents[1]/'evals/cannbot/contrast_review.py'))['review']
class TrialReview(unittest.TestCase):
    def test_guard_refutation(self):
        v=dict(target_check='Run the write on the UP control and repeat it DOWN.',expected_if_true='UP is rejected, DOWN succeeds.', expected_if_false='UP write succeeds, readback changes.')
        self.assertEqual(check(v),[])
        self.assertTrue(any('inconclusive'in m for m in check(dict(v,expected_if_false='DOWN also fails.'))))
        self.assertTrue(any('inconclusive'in m for m in check(dict(v,expected_if_false='DOWN exit=1.'))))
    def test_distinct_error(self):
        v=dict(target_check='Run the baseline and repeat after reset.',expected_if_true='Reset completed, gate_count=1.',expected_if_false='Different error or other_counter=0.')
        original=v.copy();notes=check(v)
        self.assertEqual(v,original)
        self.assertEqual(len(notes),3)
        self.assertTrue(check(dict(v,target_check='a'*401)))
        self.assertTrue(check(None))
        self.assertTrue(check(dict(extra='stuff',**v)))
        self.assertFalse(check(dict(v,expected_if_false='Reset completed, gate_count=0.')))
if __name__=='__main__':unittest.main()
