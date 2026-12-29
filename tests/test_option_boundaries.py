# SPDX-License-Identifier: MulanPSL-2.0
"""Recover original declarations only from a directly included, unambiguous file."""
import copy,sys,unittest,runpy
from pathlib import Path
base=Path(__file__).resolve().parents[1]/'evals/cannbot'
sys.path.insert(0,str(base))
try: follow=runpy.run_path(str(base/'source_focus.py'))['_option_boundaries']
finally:sys.path.pop(0)

IMPL=['#include <cmd.h>', 'struct flags *first;',
      'struct flags *second;', 'if (count > MAX_ITEMS) return -1;',
      'while ((entry = getopt(argc, argv, MODE_OPTS)) != -1) {']
HEAD=['#define MODE_OPTS "ha:p:"','#define MAX_ITEMS 18',
      'struct flags {','    int values[MAX_ITEMS];','};']
PATH='src/start.c'
HEADER='include/cmd.h'


class Boundaries(unittest.TestCase):
    def windows(self, impl=None, header=None, extra=None, selected=None):
        files={PATH:list(IMPL if impl is None else impl),HEADER:list(HEAD if header is None else header)}
        files.update(extra or {})
        selected={PATH:set(range(len(files[PATH])))} if selected is None else selected
        old=copy.deepcopy((files,selected))
        records=list(follow(files,selected))
        self.assertEqual(old,(files,selected))
        for name,i,j in records:
            self.assertTrue(0<=i<j<=len(files[name]))
        return records

    def test_context_and_parameter_type(self):
        self.assertEqual(self.windows(),[(HEADER,0,1),(PATH,0,1),(HEADER,2,5),(HEADER,1,2)])
        self.assertEqual(self.windows(impl=[x.replace('getopt(argc, argv, MODE_OPTS)','getopt_long(argc, argv, MODE_OPTS, table, NULL)') for x in IMPL]),
                         self.windows())

    def test_unrelated_unseen_or_ambiguous_header(self):
        self.assertFalse(self.windows(impl=['#include <misc.h>']+IMPL[1:]))
        self.assertFalse(self.windows(impl=['#include <../cmd.h>']+IMPL[1:]))
        self.assertFalse(self.windows(extra={'other/cmd.h':HEAD}))
        self.assertFalse(self.windows(header=HEAD+HEAD[:1]))
        self.assertFalse(self.windows(impl=IMPL+IMPL[:1]))
        self.assertFalse(self.windows(selected={PATH:{0,1,2,3}}))
        self.assertFalse(self.windows(selected={PATH:{4},HEADER:{0}}))

    def test_expressions_and_unrelated_types_not_expanded(self):
        self.assertFalse(self.windows(header=['#define MODE_OPTS EARLIER']+HEAD[1:]))
        without_use=[s.replace('count > MAX_ITEMS','count > 0')for s in IMPL]
        self.assertEqual(self.windows(impl=without_use),[(HEADER,0,1),(PATH,0,1)])
        self.assertEqual(self.windows(header=HEAD[:-1]),[(HEADER,0,1),(PATH,0,1)])
        self.assertEqual(self.windows(header=HEAD[:1]+['#define MAX_ITEMS SIZE+1']+HEAD[2:]),
                         [(HEADER,0,1),(PATH,0,1),(HEADER,2,5)])

    def test_not_in_strings_or_comments(self):
        for line in ('while (flag) { /* getopt(argc, argv, MODE_OPTS) */',
                     'if (x) log("getopt(argc, argv, MODE_OPTS)");',
                     '// while (getopt(argc, argv, MODE_OPTS))'):
            self.assertFalse(self.windows(impl=IMPL[:-1]+[line]))

    def test_bounded_structure_without_partial_body(self):
        for head in [HEAD[:3]+['#if CHOICE']+HEAD[3:],HEAD[:3]+[' int x;']*31+HEAD[3:],
                     HEAD[:3]+['char '+('v'*901)+';']+HEAD[3:], HEAD+HEAD[2:]]:
            self.assertEqual(self.windows(header=head),[(HEADER,0,1),(PATH,0,1)])


if __name__=='__main__':unittest.main()
