# SPDX-License-Identifier: MulanPSL-2.0
"""Synthetic public-source-only regression fixtures. No submitted edits or benchmark labels."""
from pathlib import Path
from tempfile import TemporaryDirectory
import runpy
import unittest
import sys

ROOT=Path(__file__).resolve().parents[1]/'evals/cannbot'
sys.path.insert(0,str(ROOT))
try:
    lib=runpy.run_path(str(ROOT/'source_focus.py'))
finally:
    sys.path.pop(0)


class PublicLinks(unittest.TestCase):
    def links(self,f,code,others):
        data={f:code,**others}
        seeds=[(f,0,len(code),'test_entry')]
        return list(lib['_boundary_links'](data,{f:set(range(len(code)))},seeds,
                    lambda words:len(words&{'notify','update'}),lambda name:0,{'batch','size'},lambda words:words))

    def test_declaration_requires_a_consumed_input(self):
        declaration=['typedef struct unit {',' int y;',' int x;','} unit_t;']
        data={'input.h':declaration}
        a=['int test_entry(unit_t *obj) {',' return obj->x + obj->y;','}']
        self.assertEqual(self.links('demo.c',a,data),[('input.h',0,4)])
        self.assertFalse(self.links('demo.c',[a[0],' return obj->y;',a[2]],data))
        self.assertFalse(self.links('demo.c',a,{**data,'other.h':declaration}))

    def test_matching_invocation_not_prefix(self):
        src=['int test_entry(void) {',' update_event();','}']
        other={'peer.c':[' update_event();'],'prefix.c':[' update_eventual();'],
               'lib.c':['void update_event(void) {',' record();','}']}
        self.assertEqual(self.links('src.c',src,other),[('lib.c',0,3),('peer.c',0,1)])
        self.assertFalse(self.links('src.c',['nothing()'],other))

    def test_expansion_stops_after_two_macro_edges(self):
        src=['#if CONFIG_BATCH_SIZE','#define LIMIT_BASE 3','#else','#define LIMIT_BASE 4','#endif']
        where={'first.h':['#define N_PLUS (LIMIT_BASE + 5)'],'second.c':['f(N_PLUS);'],
               'third.h':['#define NEXT_PLUS (N_PLUS + 1)'],'far.c':['f(NEXT_PLUS);'],'wrong.c':['f(OTHER_LIMIT_BASE);']}
        self.assertEqual({k for k,_,_ in self.links('x.h',src,where)},{'first.h','second.c','third.h'})
        self.assertFalse(self.links('x.h',['#if CONFIG_SIZE',*src[1:]],where))

    def test_diagnostic_siblings_need_an_actual_return(self):
        src=['#define VALUE_RED 1','#define VALUE_BLUE 2',' return VALUE_RED;']
        self.assertIn(('module.c',0,3),self.links('module.c',src,{}))
        self.assertFalse(self.links('module.c',src[:-1],{}))

    def test_rank_and_exact_line_origin(self):
        with TemporaryDirectory()as tmp:
            cache=Path(tmp);root=cache/'project';root.mkdir()
            files={'unit/module.c':'int read_meter(void) {\n\treturn 17;\n}',
                   'tests/example.c':'int read_meter(void) {\n\treturn 22;\n}',
                   'unit/ignored.json':'read_meter\nnever show'}
            for name,content in files.items():
                p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(content,encoding='utf8')
            (cache/'private.c').write_text('never show',encoding='utf8')
            fn=lib['source_excerpt']
            result=fn(cache,'**meter**',{},'unit',1500)
            self.assertEqual(result,fn(cache,'**meter**',{},'unit',1500))
            self.assertIn('2 \treturn 17;',result)
            self.assertEqual(result.splitlines()[1],'FILE unit/module.c')
            self.assertNotIn('never show',result)
            self.assertLessEqual(len(result.encode()),1500)
            self.assertLessEqual(len(fn(cache,'**meter**',{},'unit',58).encode()),58)
            for line in result.splitlines()[1:]:
                if line.startswith('FILE '):actual=files[line[5:]].splitlines()
                elif line!='...':
                    n,value=line.split(' ',1)
                    self.assertEqual(actual[int(n)-1],value)

if __name__=='__main__':unittest.main()
