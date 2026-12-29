# SPDX-License-Identifier: MulanPSL-2.0
"""Review parallel variants using only complete and unambiguous source switches."""
import unittest,copy,runpy
from pathlib import Path
root=Path(__file__).resolve().parents[1]/'skills/ub-workflow/scripts/native_edit_review.py'
api=runpy.run_path(str(root))


def build(extra=(),families=('BLUE','WHITE'),members=('LEFT_SLOT','RIGHT_SLOT'),changes=None):
    lines=['int lookup(int item)','{','    switch (kind(item)) {']
    for group in families:
        for suffix,out in [('BASE','P'),('NEXT','Q')]:
            for label in members:
                lines.append('    case SYS_KIND_'+group+'_'+suffix+'_'+label+':')
            if (group,out)==('WHITE','Q'):
                lines.extend('    case '+name+':' for name in extra)
            label=(changes or {}).get((group,suffix),out)
            lines.append('        return SYS_STYLE_'+group+'_'+label+';')
    lines+=['    default:', '        return SYS_STYLE_OTHER;', '    }','}']
    return '\n'.join(lines)+'\n'


newcases=('SYS_KIND_GRAY_BASE_LEFT_SLOT','SYS_KIND_GRAY_BASE_RIGHT_SLOT')


class Groups(unittest.TestCase):
    def compare(self,old,new):
        pair={'source.c':old},{'source.c':new}
        base=copy.deepcopy(pair)
        answers=api['inspect_changes'](*pair,[])
        self.assertEqual(pair,base)
        return [a for a in answers if a['code']=='parallel_return_alias']

    def test_reused_result_on_a_different_version(self):
        note,=self.compare(build(),build(newcases))
        self.assertEqual(note['level'],'warning')
        self.assertIn(newcases[0],note['message'])
        self.assertIn('SYS_STYLE_WHITE_Q',note['message'])
        self.assertNotIn('SYS_STYLE_GRAY',note['message'])
        self.assertEqual(self.compare(build(),build(newcases)),[note])

    def test_old_alias_and_brand_new_result(self):
        self.assertFalse(self.compare(build(newcases),build(newcases)+'\n'))
        own=build(newcases).replace('    case SYS_KIND_GRAY_BASE_LEFT_SLOT:',
             '        return SYS_STYLE_WHITE_Q;\n    case SYS_KIND_GRAY_BASE_LEFT_SLOT:').replace(
             'case SYS_KIND_GRAY_BASE_RIGHT_SLOT:\n        return SYS_STYLE_WHITE_Q;',
             'case SYS_KIND_GRAY_BASE_RIGHT_SLOT:\n        return SYS_STYLE_GRAY_P;')
        self.assertFalse(self.compare(build(),own))
        self.assertFalse(self.compare(build(),build(tuple(x.replace('BASE','NEXT') for x in newcases))))

    def test_unknown_or_mixed_input(self):
        for labels in (newcases[:1],(newcases[0],newcases[0]),(newcases[0],newcases[1].replace('GRAY','BLACK')),
                       (newcases[0],newcases[1].replace('RIGHT_SLOT','NEW_SLOT')),
                       tuple(x.replace('BASE','OTHER')for x in newcases)):
            self.assertFalse(self.compare(build(),build(labels)))

    def test_require_parallel_existing_partitions(self):
        opts=dict(families=('WHITE',))
        self.assertFalse(self.compare(build(**opts),build(newcases,**opts)))
        opts=dict(changes={('BLUE','NEXT'):'R'})
        self.assertFalse(self.compare(build(**opts),build(newcases,**opts)))
        for variant in (build(newcases).replace('return SYS_STYLE_OTHER;', 'return bad;'),
                        build(newcases).replace('case SYS_KIND_BLUE_NEXT_LEFT_SLOT:', '#if ENABLED\ncase SYS_KIND_BLUE_NEXT_LEFT_SLOT:'),
                        build(newcases).replace('kind(item)','unrelated(item)')):
            self.assertFalse(self.compare(build(),variant))

    def test_do_not_merge_independent_selectors(self):
        neighbor=build().replace('lookup(', 'different_call(')
        self.assertEqual(len(self.compare(neighbor+build(),neighbor+build(newcases))),1)
        self.assertFalse(self.compare(build()+build(),build()+build(newcases)))
        self.assertFalse(self.compare(build(),build(newcases).replace('lookup(', 'replaced(')))

    def test_preserve_existing_branches(self):
        changed=build(newcases).replace('return SYS_STYLE_BLUE_Q;', 'return SYS_STYLE_BLUE_P;')
        self.assertFalse(self.compare(build(),changed))
        self.assertFalse(self.compare(build(),build(newcases).replace('return SYS_STYLE_OTHER;', 'return SYS_STYLE_WHITE_P;')))
        self.assertFalse(self.compare(build(),build()+'/*\n'+build(newcases)+'*/\n'))


if __name__=='__main__':unittest.main()
