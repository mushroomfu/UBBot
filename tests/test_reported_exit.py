# SPDX-License-Identifier: MulanPSL-2.0
"""The optional advisory must be tied to a unique unchanged literal in an edited function."""
from pathlib import Path
import copy,runpy,unittest
root=Path(__file__).resolve().parents[1]
script=root/'skills/ub-workflow/scripts/native_edit_review.py'
api=runpy.run_path(str(script))
review=api['unchanged_reported_exit']
CODE="""static int visitor(int entry)
{
    int saved;
    saved = fetch_value(entry);
    if (saved == 4) {
        return -2;
    }
    return 3;
}
"""
UPDATE=CODE.replace('return 3;', 'return 8;')
CLAIM='在 visitor() 中，当 \x60fetch_value(entry)\x60 返回 4 时，原代码返回 -2，修改后直接 \x60return 9;\x60。'
OTHER='In visitor(), when fetch_value(entry) returns 4, previously returned -2, now returns 9.'


class ExitReview(unittest.TestCase):
    def check(self,old=CODE,new=UPDATE,report=CLAIM,name='unit.c'):
        pair=({name:old},{name:new},report)
        previous=copy.deepcopy(pair)
        verdict=review(*pair)
        self.assertEqual(previous,pair)
        return verdict

    def test_claim_compared_to_guard_only(self):
        for claim in (CLAIM,OTHER):
            item,=self.check(report=claim)
            self.assertEqual(item['path'],'unit.c')
            self.assertEqual(item['code'],'return_change_unmatched')
            self.assertEqual(item['level'],'warning')
            self.assertIn('visitor',item['message'])
            self.assertNotRegex(item['message'],r'\d|check_id|[{}=]')
        new=UPDATE.replace('return -2;','return 9;')
        self.assertEqual(self.check(new=new),[])

    def test_no_claim_or_only_a_proposal(self):
        for report in ('',None,'not a change',CLAIM[:22],CLAIM.replace('9;','-2;'),
                CLAIM.replace('原代码返回','原来的预期为'),CLAIM.replace('修改后','建议修改后'),
                CLAIM.replace('修改后','并未修改后'),CLAIM.replace('4 时','41 时'),
                CLAIM.replace('visitor()','different()'),CLAIM.replace('9;', '9 + status;'),
                OTHER.replace('now','should now'),'> '+CLAIM,'~~~\n'+CLAIM+'\n~~~',CLAIM*2):
            self.assertEqual(self.check(report=report),[],report)

    def test_other_branch_or_function(self):
        for new in (CODE,UPDATE.replace('4)', '5)'),UPDATE.replace('saved ==','other =='),
                    UPDATE.replace('fetch_value(entry)','fetch_value(other)'),
                    UPDATE.replace('visitor','not_visitor'),UPDATE.replace('return -2;', 'return 1;'),
                    UPDATE.replace('return -2;', 'return -2 + extra;')):
            self.assertFalse(self.check(new=new))
        self.assertFalse(self.check(new=CODE+'int unrelated;\n'))
        self.assertFalse(self.check(name='unit.txt'))
        self.assertFalse(self.check(new='/*\n'+UPDATE+'*/\n'))

    def test_duplicates_and_conditional_definitions(self):
        for new in (UPDATE+UPDATE,UPDATE+UPDATE.replace('visitor','second'),
                    '#define fetch_value(y) read(y)\n'+UPDATE,'#if OPTION\n'+UPDATE+'#endif\n',
                    UPDATE.replace('return 8;', 'return fetch_value(entry);'),
                    UPDATE.replace('return 8;', 'goto exit;')):
            self.assertFalse(self.check(new=new))
        self.assertFalse(review({'a.c':CODE,'b.c':CODE},{'a.c':UPDATE,'b.c':UPDATE},CLAIM))
        self.assertFalse(self.check(new=UPDATE+' '*524289))
        self.assertFalse(self.check(report=CLAIM+'\n'+' '*65537))

    def test_second_argument_and_pointer_guard(self):
        def sample(s):
            return s.replace('int saved;', 'void *saved;').replace('fetch_value(entry)','inspect(entry, item)').replace('saved == 4','NULL == saved')
        report=CLAIM.replace('fetch_value(entry)','inspect(entry,item)').replace('返回 4','返回 NULL')
        rows=self.check(old=sample(CODE),new=sample(UPDATE),report=report)
        self.assertEqual(len(rows),1)
        self.assertEqual(self.check(old=sample(CODE),new=sample(UPDATE),report=report.replace('NULL','0')),[])

    def test_inspection_only_and_deterministic(self):
        args=({'unit.c':CODE},{'unit.c':UPDATE},[])
        audit=api['inspect_changes'](*args,report=CLAIM)
        self.assertEqual(audit,self.check())
        self.assertEqual(api['inspect_changes'](*args,report=CLAIM),audit)
        self.assertEqual(api['inspect_changes'](*args,report='no claim'),[])
        self.assertEqual((args[0]['unit.c'],args[1]['unit.c']),(CODE,UPDATE))


if __name__=='__main__':unittest.main()
