# SPDX-License-Identifier: MulanPSL-2.0
"""Check direct state-reading links and keep the first read stage distinct."""
import sys,copy,runpy,unittest
from types import SimpleNamespace
from pathlib import Path
directory=Path(__file__).resolve().parents[1]/'evals/cannbot'
sys.path.insert(0,str(directory))
try:
    readers=runpy.run_path(str(directory/'source_focus.py'))['_bitmap_consumers']
    note=runpy.run_path(str(directory/'native_catalog.py'))['open_role_notice']
finally:
    sys.path.pop(0)
SOURCE=['record_set_bitmap(&unit->info.pending[k], flags);','',
        'if (test_bit(SEEN_FLAG, &u->info.pending[n])) {','}', '',
        'if (test_and_clear_bit(SEEN_FLAG, &state->pending[idx])) {','}']


class StateReaders(unittest.TestCase):
    def windows(self, rows=None, h=None, more=None, seen=None):
        store={'unit.c':SOURCE if rows is None else rows,'decl.h':['#define SEEN_FLAG 3']if h is None else h}
        store.update(more or {})
        focus={'unit.c':{0}} if seen is None else seen
        prior=copy.deepcopy((store,focus))
        items=list(readers(store,focus))
        self.assertEqual(prior,(store,focus))
        self.assertTrue(all(0<=i<j<=len(store[p]) for p,i,j in items))
        return items

    def test_field_and_complementary_readers(self):
        items=self.windows()
        self.assertEqual(items[0],('decl.h',0,1))
        self.assertEqual(len(items),3)
        for i in (2,5):
            self.assertTrue(any(k=='unit.c' and first<=i<last for k,first,last in items))

    def test_ambiguous_or_unbound_definition(self):
        self.assertFalse(self.windows(h=[]))
        self.assertFalse(self.windows(h=['#define SEEN_FLAG (4']))
        self.assertFalse(self.windows(h=['#define SEEN_FLAG SOURCE']))
        self.assertFalse(self.windows(more={'other.h':['#define SEEN_FLAG 3']}))
        self.assertFalse(self.windows(seen={'unit.c':{1}}))

    def test_do_not_infer_names(self):
        for rows in [SOURCE[:-2],SOURCE+[SOURCE[2]],['// '+SOURCE[0]]+SOURCE[1:],
                     SOURCE[:2]+[SOURCE[2].replace('pending','another')]+SOURCE[3:],
                     SOURCE[:5]+[SOURCE[5].replace('SEEN_FLAG','OTHER_FLAG')]+SOURCE[6:],
                     SOURCE[:1]+['#if OTHER']+SOURCE[2:]]:
            self.assertFalse(self.windows(rows=rows))
        self.assertFalse(self.windows(rows=SOURCE[:4],more={'reader.c':SOURCE[4:]}))


class Opening(unittest.TestCase):
    def test_pre_read_only(self):
        agent=SimpleNamespace(w='W01',client='opencode',enabled=True,sid='good')
        state=dict(role_stage_only=True,session='good',remaining_role_files=['first'])
        content=note(agent,state,['first'])
        self.assertIn('文件工具',content)
        self.assertNotRegex(content,r'check_id|[0-9]|TASK-|\.patch|first')
        for kw in [dict(session='past'),dict(remaining_role_files=[]),dict(role_stage_only=False),
                   dict(delivery_window=True),dict(receipt_only=True)]:
            self.assertEqual(note(agent,dict(state,**kw),['first']),'')

    def test_no_cross_workflow_or_client(self):
        base=dict(w='W01',client='opencode',enabled=True,sid='good')
        state=dict(role_stage_only=True,session='good',remaining_role_files=['first'])
        for kw in [dict(w='W03'),dict(enabled=False),dict(client='codex'),dict(sid='')]:
            self.assertFalse(note(SimpleNamespace(**dict(base,**kw)),state,['first']))
        self.assertFalse(note(SimpleNamespace(**base),state,[]))


if __name__=='__main__':unittest.main()
