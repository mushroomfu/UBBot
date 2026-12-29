# SPDX-License-Identifier: MulanPSL-2.0
"""Source windows may gain original lines but may never lose the earlier excerpt or affect scoring."""
from pathlib import Path
import unittest,runpy,sys,copy
root=Path(__file__).resolve().parents[1]/'evals/cannbot'
sys.path.insert(0,str(root))
try:lib=runpy.run_path(str(root/'source_focus.py'))
finally:sys.path.pop(0)
def fake(start=2,code=' beta',path='test.c'):
    return dict(request=dict(path=path,start=start),response=dict(path=path,start=start,rows=[str(start)+' '+code],sha256='a'*64))
class Windows(unittest.TestCase):
    def setUp(self):
        self.source={'test.c':['alpha',' beta','γ'*8,'delta'],'other.c':['other']}
        self.index={'test.c':{0,1,3}}
        self.raw=lib['_enrich'](self.source,self.index,[],2048)
    def test_roundtrip_and_gaps(self):
        self.assertIn('2  beta\n3 '+'γ'*8+'\n4 delta',self.raw)
        self.assertNotIn('other.c',self.raw)
        self.assertEqual(self.index,{'test.c':{0,1,3}})
        self.assertIn('FILE other.c\n1 other',lib['_enrich'](self.source,self.index,[('other.c',0,1)],2048))
    def test_exact_byte_limit(self):
        n=len(self.raw.encode())
        self.assertEqual(lib['_enrich'](self.source,self.index,[('other.c',0,1)],n),self.raw)
        smaller=lib['_enrich'](self.source,self.index,[('other.c',0,1)],n-1)
        self.assertIn('1 alpha\n2  beta\n...\n4 delta',smaller)
        self.assertLessEqual(len(smaller.encode()),n-1)
        self.assertEqual(lib['_enrich'](self.source,self.index,[],1),'')
    def test_complete_function_only(self):
        lines=['int one(void);','static void run(void)','{',' call(1);','}','static void other(void);']
        fn=lib['_enclosing']
        self.assertEqual(fn(lines,3),(1,5))
        self.assertIsNone(fn(lines,5))
        self.assertIsNone(fn(lines[:-2],3))
        self.assertIsNone(fn(lines,0))
    def test_link_written_member_and_exact_read(self):
        store={'src.c':['int invoke(void) {',' update_flag(MOD_FAULT_FLAG);','}'],
               'header.h':['#define MOD_FAULT_FLAG 7'],
               'fields.c':['void update_flag(int v) {',' set_bits(&item->active_flag, v);','}'],
               'uses.c':[' use(item->active_flag);'],'wrong.c':[' use(item->active_flag_extra);']}
        chosen={'src.c':{0,1,2},'fields.c':{0,1,2}}
        rows=list(lib['_links_for_reads'](store,chosen,[('src.c',0,3,'invoke')],lambda terms:len(terms&{'flag','update'})))
        self.assertIn(('uses.c',0,1),rows)
        self.assertIn(('header.h',0,1),rows)
        self.assertNotIn('wrong.c',{r[0] for r in rows})
    def test_equal_text_different_scope_and_repeated_reads(self):
        fn=lib['repeated_ranges'];pack=[fake(),fake(path='other.c'),fake(path='other.c')]
        copy_of=copy.deepcopy(pack)
        self.assertEqual(fn(self.raw,pack),dict(requested=3,overlap=2))
        self.assertEqual(pack,copy_of)
        self.assertIsNone(fn(self.raw,[fake(path='other.c')]))
        self.assertIsNone(fn(self.raw,[dict(request=dict(query='beta'),response=dict(rows=['2  beta']))]))
    def test_disagreeing_sources_suppress_the_advisory(self):
        fn=lib['repeated_ranges']
        for name,val in [('path','../unsafe'),('sha256','x'),('rows',['2 beta']),('start',1),('rows',['beta'])]:
            sample=fake()
            sample['response'][name]=val
            self.assertIsNone(fn(self.raw,[fake(),sample]),name)
        bad=fake();bad['response']['sha256']='b'*64
        self.assertIsNone(fn(self.raw,[fake(),bad]))
        self.assertIsNone(fn(self.raw,[fake()]*129))
if __name__=='__main__':unittest.main()
