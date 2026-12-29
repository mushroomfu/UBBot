# SPDX-License-Identifier: MulanPSL-2.0
"""The model sees estimates only. These checks do not remove reads or return a solution."""
from pathlib import Path
import runpy,sys,unittest
where=Path(__file__).resolve().parents[1]/'evals/cannbot'
sys.path.insert(0,str(where))
try:lib=runpy.run_path(str(where/'source_focus.py'))
finally:sys.path.pop(0)
scope=lib['switch_scope']
warn=lib['delivery_pressure']
INTRO='Public text search, with original line numbers and explicit gaps. All other source remains available by request.\n'
EXCERPT=INTRO+'''FILE a.c
2 switch (val) {
3 case TAG_ID_BIRD_L:
4 case TAG_ID_BIRD_S:
5   return RESP_ALPHA;
6 case TAG_ID_LEAF_A:
7   return RESP_BETA;
8 }
FILE a.h
1 #define TAG_ID_BIRD_L 0
2 #define TAG_ID_BIRD_S 1
3 #define TAG_ID_LEAF_A 2
4 #define TAG_ID_OTHER 3
5 #define RESP_ALPHA 4
6 #define RESP_BETA 5
'''
class Advisory(unittest.TestCase):
    def test_source_scope_returns_no_identifiers_or_values(self):
        found=scope(EXCERPT)
        self.assertEqual((found['cases'],found['returns'],found['related_declarations']),(3,2,4))
        self.assertNotIn('TAG_ID',found['text'])
        self.assertNotIn('RESP_',found['text'])
        self.assertNotRegex(found['text'],r'[0-9]')
    def test_incomplete_or_ambiguous_evidence(self):
        for bad in [EXCERPT.replace('8 }','...'),EXCERPT.replace('7   return','...\n7   return'),
                    EXCERPT.replace('4 #define TAG_ID_OTHER 3',''),EXCERPT+'7 #define TAG_ID_BIRD_L 20\n',
                    EXCERPT.replace('FILE a.h','FILE a.md'),EXCERPT.replace('2 switch','2 // switch'),
                    EXCERPT.replace('RESP_BETA','RESP_ALPHA'),EXCERPT.replace('FILE a.c','FILE ../a.c'),
                    EXCERPT.replace('2 switch (val) {','2 if (val) {')]:
            self.assertIsNone(scope(bad))
    def test_small_history_and_review_state(self):
        base=dict(balance=325000,last_input=6000,calls=2,turns=1,attempted=False,closed=False)
        self.assertIsNone(warn(**base))
        for state in [dict(attempted=True),dict(closed=True),dict(calls=-1),dict(balance=True),dict(last_input=0),dict(turns=0)]:
            self.assertIsNone(warn(**dict(dict(base,calls=14),**state)))
    def test_advice_has_no_admission_controls(self):
        for args in (dict(balance=300000,last_input=12000,calls=12),dict(balance=208000,last_input=23000,calls=2)):
            result=warn(**args,turns=3,attempted=False,closed=False)
            self.assertEqual(set(result),{'phase','last_input','lookups','margin','text'})
            self.assertEqual(result['last_input'],args['last_input'])
            self.assertEqual(result['lookups'],args['calls'])
            self.assertTrue(result['text'])
if __name__=='__main__':unittest.main()
