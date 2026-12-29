# SPDX-License-Identifier: MulanPSL-2.0
"""Preflight is advisory. It cannot change source, decide a remedy or create an acknowledgement."""
import copy
from pathlib import Path
import runpy
import unittest

path=Path(__file__).resolve().parents[1]/'skills/ub-workflow/scripts/native_edit_review.py'
if not path.is_file():
    path=Path(__file__).resolve().with_name('native_edit_review.py')
inspect=runpy.run_path(str(path))['_counted_index_changes']
example = r"""
static int mark(struct flags *items, unsigned position)
{
    if (position >= CAPACITY) {
        return -1;
    }
    bits[position] = 1;
    return 0;
}
static unsigned total(struct flags *items)
{
    for (int i = 0; i < CAPACITY; i++) {
        if (items->a[i] == 1) {
            items->first++;
        }
        if (items->b[i] == 1) {
            items->second++;
        }
    }
    return items->first + items->second;
}
static int process(unsigned key)
{
    int n;
    if (mark(&active, key)) {
        return -1;
    }
    n = total(&active);
    if (n > MAX_SELECTED) {
        return -1;
    }
    return n;
}
"""


class IndexAndCardinality(unittest.TestCase):
    def review(self, source=example, destination=None, name='one.c'):
        if destination is None:
            destination=source.replace('position >= CAPACITY','position >= MAX_SELECTED')
        raw, changed = {name:source}, {name:destination}
        preserved=copy.deepcopy((raw,changed))
        rows=list(inspect(raw,changed))
        self.assertEqual((raw,changed),preserved)
        return rows

    def test_record_observations_without_providing_values(self):
        row,=self.review()
        self.assertEqual(set(row),{'level','message','code','path'})
        self.assertEqual(row['code'],'index_count_boundary')
        self.assertEqual(row['level'],'warning')
        for token in ('position', 'return -1', 'bits[', '>=', 'check_id', 'reviewed_changes'):
            self.assertNotIn(token,row['message'])
        self.assertIn('mark',row['message'])
        self.assertIn('total',row['message'])

    def test_other_identifiers_and_direct_return(self):
        renamed=example.replace('mark','record_status').replace('CAPACITY','ARRAY_LENGTH').replace('MAX_SELECTED','LIMIT')
        renamed=renamed.replace('unsigned total','unsigned sum').replace('= total','= sum')
        query=renamed.replace('position >= ARRAY_LENGTH','position >= LIMIT')
        row,=self.review(renamed,query,'renamed.cc')
        self.assertIn('record_status',row['message'])
        self.assertIn('sum',row['message'])

    def test_no_change_or_independent_bound(self):
        for alt in (example,example.replace('position >= CAPACITY','position >= OTHER_CAP'),
                    example.replace('n > MAX_SELECTED','n > OTHER_LIMIT')):
            self.assertFalse(self.review(destination=alt))
        self.assertFalse(self.review(name='notes.md'))

    def test_caller_must_pass_same_object_and_call_both(self):
        for alt in (example.replace('total(&active)','total(&other)'),
                    example.replace('mark(&active,','another(&active,'),
                    example.replace('total(&active)','other_total(&active)'),
                    example.replace('n = total','return 0;\n}\nstatic int separate(void)\n{\n    n = total')):
            self.assertFalse(self.review(alt))

    def test_uncertain_count_or_guard_gives_no_conclusion(self):
        for alt in (example.replace('items->a[i]', 'items->a[k]'),example.replace('bits[position]', 'bits[other]'),
                    example.replace('items->first + items->second', 'items->first + 7'),
                    example.replace('i < CAPACITY', 'i < OTHER'),
                    example.replace('n > MAX_SELECTED', 'other > MAX_SELECTED'),
                    example.replace('bits[position] = 1;', '#if EDIT\n    bits[position] = 1;\n#endif')):
            self.assertFalse(self.review(alt))

    def test_comments_duplicates_and_incomplete_fragments(self):
        for alt in ('/*\n'+example+'\n*/',example+'\n'+example,example.rstrip()[:-1],
                    example.replace('mark(&active, key)', 'different(/* mark(&active, key) */ key)')):
            self.assertFalse(self.review(alt))

    def test_renamed_count_contract_or_caller_cannot_use_old_evidence(self):
        post=example.replace('position >= CAPACITY','position >= MAX_SELECTED')
        for new in (post.replace('total(', 'count('), post.replace('&active','&different'),
                    post.replace('int process(', 'int new_process(')):
            self.assertFalse(self.review(destination=new))


if __name__=='__main__':
    unittest.main()
