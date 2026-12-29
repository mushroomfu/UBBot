# SPDX-License-Identifier: MulanPSL-2.0
"""Advisory diagnostics must never change report text, proposed edits or the score contract."""
from pathlib import Path
import copy,runpy,unittest
root=Path(__file__).resolve().parents[1]/'skills/ub-workflow/scripts/native_edit_review.py'
checker=runpy.run_path(str(root))
inspect=checker['inspect_changes']
SRC='#include <stdio.h>\nvoid sample(int flag) {\n    emit(flag);\n}\n'
DST=SRC.replace('emit(flag);','emit(flag, device_state);')
A='#include <device_state.h>\nvoid example(int index) { emit(index, device_state); }\n'
B='#include <device_state.h>\nint alternate(void) { return convert(device_state); }\n'
DIM='This note lists the input, caller, verification command and observable result. It describes only verified outcomes.\n'


class Diagnostics(unittest.TestCase):
    def collect(self,source=SRC,dest=DST,peers=(A,B),report=DIM):
        args=({'source.c':source},{'source.c':dest},peers,report)
        base=copy.deepcopy(args)
        result=inspect(args[0],args[1],iter(peers),report=report)
        self.assertEqual(base,args)
        return [m for m in result if m['code']in {'unverified_argument_dependency','report_tail_unfinished'}]

    def test_bare_input_with_two_independent_examples(self):
        note,=self.collect()
        self.assertEqual(note['code'],'unverified_argument_dependency')
        self.assertIn('device_state',note['message'])
        self.assertNotIn('.h',note['message'])
        self.assertEqual(note['level'],'warning')
        self.assertEqual(self.collect(peers=(B,A,A)),[note])

    def test_skip_if_local_reference_or_direct_include(self):
        for line in ('#include <device_state.h>','#include "device_state.h"','int device_state;',
                     '#define device_state current_word'):
            self.assertFalse(self.collect(dest=line+'\n'+DST))
        self.assertFalse(self.collect(source='int device_state;\n'+SRC))
        for change in ('record->device_state','device_state()','"device_state"','42 /* device_state */'):
            self.assertFalse(self.collect(dest=DST.replace('device_state',change)))

    def test_requires_distinct_public_calls_and_matching_includes(self):
        for peers in ((),(A,),(A,A),(A,B.replace('device_state.h','packet.h')),
                      (A,'/*\n'+B+'*/'),(A,B.replace('convert(device_state)','convert(0)')),
                      (A,'#include <device_state.h>\n'),
                      (A,'#include <device_state.h>\n// check(device_state)\n')):
            self.assertFalse(self.collect(peers=peers))

    def test_bounded_input_walk(self):
        def stream():
            for _ in range(129):yield 'int unrelated(void);\n'
            self.fail('unbounded peer scan')
        flag=inspect({'file.c':SRC},{'file.c':DST},stream(),report=DIM)
        self.assertNotIn('unverified_argument_dependency',[x['code']for x in flag])
        self.assertFalse(self.collect(peers=(A,' '*524289+B)))

    def test_incomplete_last_identifier(self):
        warn,=self.collect(peers=(),report=DIM+'- Path: \x60entry_name\x60 calls \x60unfinished_sym')
        self.assertEqual(warn['code'],'report_tail_unfinished')
        self.assertNotIn('unfinished_sym',warn['message'])
        self.assertEqual(warn['level'],'warning')
        self.assertFalse(self.collect(peers=(),report=DIM+'- Path: \x60entry_name\x60 calls \x60complete_sym\x60.'))

    def test_ignore_markdown_variants_and_inconclusive_text(self):
        for note in [None,'',DIM,DIM+'- Function \x60entry\x60',DIM+'x \x60\x60any',DIM+'> quoted \x60result',
                     DIM+'~~~\n\x60unrelated',DIM+'\x60\x60\x60c\n\x60unrelated',
                     DIM+'Literal \\\x60word',DIM+'Start \x60symbol and explanation',DIM*700+'\x60trailing']:
            self.assertFalse(self.collect(peers=(),report=note))


if __name__=='__main__':unittest.main()
