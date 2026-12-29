# SPDX-License-Identifier: MulanPSL-2.0
"""Cross-capture evidence checks must never open uncited logs or infer a diagnosis."""
from pathlib import Path
import unittest
import runpy

review=runpy.run_path(str(Path(__file__).resolve().parents[1]/'skills/ub-workflow/scripts/preflight_w04.py'))['_compare_readout_keys']

class Capture(unittest.TestCase):
    def label(self,n,value):
        return f"word+{n}    status_word_{n} (RX)    = {value}"
    def run_check(self,a,b,cited=1):
        snapshots={}
        receipts={}
        for i,source in enumerate((a,b)):
            snapshots[str(i)]=([source[0],source[1]],{cited})
            receipts[str(i)]=dict(supporting_fact=source[2])
        issues=[]
        review(snapshots,receipts,lambda p,k,text,level: issues.append((k,level,text)))
        return issues
    def test_different_keys(self):
        x=self.label(7,'0x2234')
        y=self.label(8,'0x2234')
        self.assertFalse(self.run_check([x,y,x],[x,y,x]))
        self.assertFalse(self.run_check([x,y,x],[y,x,x]))  # The original citation validator reports the bad span.
        notes=self.run_check([x,y,x],[y,x,y])
        self.assertEqual([(k,l)for k,l,_ in notes],[('cross_capture_identity','warning')])
        self.assertNotIn('0x2234',notes[0][2])
        self.assertNotIn('word+7',notes[0][2])
    def test_changed_reading_and_incomplete_quote(self):
        x=self.label(7,'0x2234')
        y=self.label(7,'0x2235')
        self.assertFalse(self.run_check([x,'',x],[y,'',y]))
        self.assertTrue(self.run_check([x,'',x],[x,'',x[:27]]))
        self.assertFalse(self.run_check([x,'',x],[x,'','']))
        self.assertFalse(self.run_check([x,'',x],[x,'',x],cited=2))
    def test_cited_summary_requires_two_direct_facts(self):
        x=self.label(7,'0x2234')
        diff='[diff summary] 0/3 numeric values changed in two captures'
        snapshots={str(i):([x,diff],{1,2})for i in range(3)}
        receipts={str(i):dict(supporting_fact=x if i<2 else diff)for i in range(3)}
        def flags():
            out=[]
            review(snapshots,receipts,lambda *r:out.append(r[1]))
            return out
        self.assertFalse(flags())
        snapshots['2']=([x,diff],{2})
        self.assertTrue(flags())
        snapshots['2']=([x,diff],{1,2})
        receipts['1']['supporting_fact']=diff
        self.assertTrue(flags())

if __name__=='__main__':unittest.main()
