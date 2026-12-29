# SPDX-License-Identifier: MulanPSL-2.0
"""Keep the caller, header, raw line numbers and a hard upper byte limit."""
from pathlib import Path
import sys,runpy,unittest,copy
root=Path(__file__).resolve().parents[1]/'evals/cannbot'
sys.path.insert(0,str(root))
try:
    run=runpy.run_path(str(root/'source_focus.py'))
finally:
    sys.path.pop(0)


def sample():
    data=['void put_state(int flags)','{','    set_bitmap(&obj->sample[k], flags);','}']
    for fn,kind in [('check_one','test_bit'),('take_one','test_and_clear_bit')]:
        data.extend(['','static int '+fn+'(int key)','{','    int flag = 0;',
            '    if ('+kind+'(MARKED, &obj->sample[key])) {',
            '        flag = 1;','    }','    event(flag);','    reset_local();','    return flag;','}'])
    store={'origin.c':data,'fixture.h':['#define MARKED 2'],
           'entry.c':['void main_action(int f)','{','    put_state(f);','}'],
           'other.c':['int compose_index(int t)','{']+['    independent_operation(t);']*24+['    return t;','}']}
    chosen={k:set(range(len(v)))for k,v in store.items()}
    chosen['origin.c']=set(range(4))
    links=list(run['_bitmap_consumers'](store,chosen))
    assert len(links)==3
    for name,a,b in links:chosen[name].update(range(a,b))
    return store,chosen,links


class CompleteReaders(unittest.TestCase):
    def trial(self,store,indices,readers,goal=frozenset()):
        original=copy.deepcopy((store,indices,readers))
        plain=run['_enrich'](store,indices,[],32768)
        limit=len(plain.encode())
        proposal=run['_enrich'](store,indices,[],limit,readers,goal)
        self.assertLessEqual(len(proposal.encode()),limit)
        self.assertEqual(original,(store,indices,readers))
        for part in proposal.split('\nFILE ')[1:]:
            path,_,source=part.partition('\n')
            for line in source.splitlines():
                if line=='...':continue
                n,txt=line.split(' ',1)
                self.assertEqual(txt,store[path][int(n)-1])
        return plain,proposal

    def test_linked_reader_pair_fits(self):
        store,chosen,links=sample()
        before,after=self.trial(store,chosen,links)
        self.assertNotEqual(before,after)
        self.assertNotIn('FILE other.c',after)
        self.assertIn('FILE entry.c',after)
        self.assertIn('FILE fixture.h',after)
        for i,line in enumerate(store['origin.c'],1):
            if line:self.assertIn(str(i)+' '+line,after.splitlines())

    def test_retain_unrelated_when_room(self):
        store,chosen,links=sample()
        result=run['_enrich'](store,chosen,[],32768,links)
        self.assertIn('FILE other.c',result)
        self.assertEqual(result.count('return flag;'),2)

    def test_never_evict_direct_evidence(self):
        for expr in ('put_state(t);','check_one(t);','take_one(t);','sample[t]=0;','show(MARKED);'):
            store,chosen,links=sample()
            store['other.c'][4]='    '+expr
            before,after=self.trial(store,chosen,links)
            self.assertEqual(before,after)
        for goal in ({'other'},{'compose'}):
            before,after=self.trial(*sample(),goal)
            self.assertEqual(before,after)

    def test_conditional_or_incomplete(self):
        for code in ('#if GO','// continued \\','static int other_name(void)'):
            store,chosen,links=sample()
            store['origin.c'][7]=code
            before,after=self.trial(store,chosen,links)
            self.assertEqual(before,after)
        store,chosen,links=sample()
        store['origin.c'][-1]=''
        before,after=self.trial(store,chosen,links)
        self.assertEqual(before,after)

    def test_missing_links_or_multiple_definitions(self):
        store,chosen,links=sample()
        for loc in ([],links[:-1],links[::-1],links+[links[1]]):
            before,after=self.trial(store,chosen,loc)
            self.assertEqual(before,after)
        store['origin.c'].extend(store['origin.c'][5:15])
        before,after=self.trial(store,chosen,links)
        self.assertEqual(before,after)

    def test_only_one_omission_and_measure_real_bytes(self):
        store,chosen,links=sample()
        store['origin.c'][-2]='    log("'+('试验'*270)+'");'
        before,after=self.trial(store,chosen,links)
        self.assertEqual(before,after)


if __name__=='__main__':unittest.main()
