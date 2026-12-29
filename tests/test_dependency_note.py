# SPDX-License-Identifier: MulanPSL-2.0
"""Warnings use only unresolved dependencies named by the author in their own report."""
from pathlib import Path
import unittest, runpy, copy

api = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'skills/ub-workflow/scripts/native_edit_review.py'))
rule=api['unresolved_dependency']
START='int f(void) { return 0; }\n'
END='int f(void) { return trace_count; }\n'
NOTE='未核实当前单元是否引入 @trace_count@，需补充 <local/trace.h>。'.replace('@',chr(96))


class Unresolved(unittest.TestCase):
    def check(self, before=START, after=END, report=NOTE, name='module.c'):
        inputs=({name:before},{name:after},report)
        saved=copy.deepcopy(inputs)
        results=rule(*inputs)
        self.assertEqual(saved,inputs)
        return results

    def test_review_new_name_without_supplying_fix(self):
        flag,=self.check()
        self.assertEqual(flag['code'],'unresolved_header_dependency')
        self.assertEqual(flag['level'],'warning')
        self.assertNotRegex(flag['message'],r'trace|local/|#include|check_id')
        self.assertIn(flag,api['inspect_changes']({'module.c':START},{'module.c':END},[],report=NOTE))
        self.assertEqual(len(self.check(after='/*\n#include <local/trace.h>\n*/\n'+END)),1)

    def test_english_note_and_alternate_stem(self):
        msg='Not verified whether @status@ is included via <status.h>.'.replace('@',chr(96))
        self.assertEqual(len(self.check(after=END.replace('trace_count','status'),report=msg,name='unit.cc')),1)

    def test_no_known_or_prior_reference(self):
        for prefix in ('#include <local/trace.h>\n','# include "local/trace.h"\n','#define trace_count 1\n'):
            self.assertFalse(self.check(after=prefix+END))
        self.assertFalse(self.check(before='int flag = trace_count;\n'))
        self.assertFalse(self.check(after=START))
        self.assertFalse(self.check(after='char *p="trace_count"; /* trace_count */\n'))

    def test_no_unmatched_or_ambiguous_claims(self):
        for note in (None, '', NOTE.replace('未核实','已核实'), NOTE.replace('trace_count','profile_count'),
                     NOTE + ' <other.h>', NOTE.replace('local/','../'), NOTE.replace(chr(96),''),
                     'Unverified changes.', NOTE+' '*1024):
            self.assertFalse(self.check(report=note))
        self.assertFalse(self.check(name='program.py'))
        self.assertFalse(self.check(after=END+' '*524288))


if __name__=='__main__':unittest.main()
