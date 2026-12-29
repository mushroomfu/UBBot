# SPDX-License-Identifier: MulanPSL-2.0
"""The DSH hint must never create an operation, a source result or a proof of reading."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import copy,runpy,sys,unittest

ROOT=Path(__file__).resolve().parents[1]/'evals/cannbot'
plan=runpy.run_path(str(ROOT/'native_catalog.py'))['dsh_source_plan']
BASE=dict(session='this',delivery_window=False,used_tokens=0,case_remaining=350000,source_projection=[])
OPTIONS=dict(waiting=False,saved=False,attempted=False,calls=0)


def view():
    return [dict(call='call'+str(i),origin='a'*32,lookup=f'{i:012x}',original_sha256='b'*64,
                 payload_sha256='c'*64,before=2200,after=1700,rows=48 if i%2 else 17)for i in range(8)]


def merged():
    return dict(BASE,used_tokens=30001,case_remaining=319999,source_projection=view(),
                retrieval_size=dict(receipts=8,rows=260,encoded_bytes=13600))


class SourcePlan(unittest.TestCase):
    def apply(self,rec=BASE,flow=None,**kwargs):
        item=dict(w='W01',client='dsh',enabled=False,sid='this')
        user=SimpleNamespace(**dict(item,**(flow or {})))
        old=copy.deepcopy((vars(user),rec))
        with patch.object(sys,'path',[str(ROOT),*sys.path]):
            got=plan(user,rec,**dict(OPTIONS,**kwargs))
        self.assertEqual((vars(user),rec),old)
        if got:
            self.assertNotRegex(got['text'],r'check_id|\.patch|TASK-|RUN-|\.c\b|sha256|/|已通过')
        return got

    def test_real_read_still_needed(self):
        note=self.apply()
        self.assertIn('source_view',note['text'])
        self.assertIn('48',note['text'])
        self.assertFalse(note['short'])
        self.assertTrue(self.apply(dict(BASE,case_remaining=140000))['short'])
        self.assertFalse(self.apply(dict(BASE,case_remaining=140001))['short'])

    def test_after_workflow_only(self):
        active=dict(enabled=True)
        obj=dict(BASE,used_tokens=3200,case_remaining=111000)
        self.assertIsNone(self.apply(obj,active))
        self.assertIsNone(self.apply(dict(obj,remaining_role_files=['file']),active))
        self.assertIsNone(self.apply(dict(BASE,remaining_role_files=[]),active))
        actual=self.apply(dict(obj,remaining_role_files=[]),active)
        self.assertIn('工作流',actual['text'])
        self.assertTrue(actual['short'])

    def test_scope_and_order(self):
        for options in [dict(client='codex'),dict(w='W05'),dict(enabled=0),dict(sid='other'),dict(sid='')]:
            self.assertIsNone(self.apply(flow=options))
        for key in ['waiting','saved','attempted']:
            for value in [True,None,0]:
                self.assertIsNone(self.apply(**{key:value}))
        for key in ['role_stage_only','receipt_only','delivery_window']:
            self.assertIsNone(self.apply(dict(BASE,**{key:True})))
            self.assertIsNone(self.apply(dict(merged(),**{key:True}),calls=8))
        self.assertIsNone(self.apply({k:v for k,v in BASE.items()if k!='delivery_window'}))

    def test_invalid_counters(self):
        for bad in [True,-1,None,3.1,'2']:
            for key in ['used_tokens','case_remaining']:
                self.assertIsNone(self.apply(dict(BASE,**{key:bad})))
            self.assertIsNone(self.apply(calls=bad))
        self.assertIsNone(self.apply(dict(BASE,source_projection=view())))
        self.assertIsNone(self.apply(dict(BASE,case_remaining=0)))
        self.assertIsNone(self.apply(dict(BASE,used_tokens=1)))

    def test_only_actual_full_windows(self):
        rec=merged()
        result=self.apply(rec,calls=8)
        self.assertEqual(result['phase'],'review')
        self.assertEqual(result['full_pages'],4)
        self.assertNotIn('截断',result['text'])
        for item in rec['source_projection']:item['rows']=32
        rec['retrieval_size']['rows']=256
        self.assertIsNone(self.apply(rec,calls=8))

    def test_no_unbound_counts(self):
        for change in [dict(rows=49),dict(rows=True),dict(call='call2'),dict(lookup='bad'),
                       dict(lookup='000000000002'),dict(after=0),dict(payload_sha256='b'*64)]:
            rec=merged()
            rec['source_projection'][0].update(change)
            self.assertIsNone(self.apply(rec,calls=8))
        self.assertIsNone(self.apply(merged(),calls=7))
        for bad in [None,{},dict(receipts=8,rows=260,encoded_bytes=13601),
                    dict(receipts=8.0,rows=260,encoded_bytes=13600)]:
            self.assertIsNone(self.apply(dict(merged(),retrieval_size=bad),calls=8))


if __name__=='__main__':unittest.main()
