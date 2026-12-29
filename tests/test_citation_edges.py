# SPDX-License-Identifier: MulanPSL-2.0
"""Warnings for citation spans cutting off their controlling C branch."""
import runpy
import tempfile
import unittest
from pathlib import Path

CHECKS = runpy.run_path(str(Path(__file__).parents[1] / 'skills/ub-workflow/scripts/submission_preflight.py'))


class CitationEdges(unittest.TestCase):
    def inspect(self, before, excerpt, after='', suffix='.c'):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / 'fixture/revisions/v2'
            root.mkdir(parents=True)
            item = root / ('sample'+suffix)
            item.write_text(before+excerpt+after, encoding='utf-8')
            start = 1+before.count('\n')
            end = start+len(excerpt.splitlines())-1
            review = CHECKS['Review'](work)
            review.reference(f'revisions/v2/{item.name}:{start}-{end}', 'v2', 'excerpt')
            return [i['level'] for i in review.issues if i['code']=='outer_condition']

    def test_condition_excluded(self):
        payload = '\tflush(p);\n}\ncount++;\n'
        for head in ('if (count == cap) {\n', 'if (active()) { // selected\n', 'else if (ready) {\n'):
            with self.subTest(head=head):
                self.assertEqual(self.inspect(head, payload), ['warning'])
                self.assertEqual(self.inspect('',head+payload), [])

    def test_not_an_omitted_condition(self):
        body = '  use(x);\n}\nfinish(x);\n'
        for head in ('void setup(void) {\n','// if (x) {\n','/* if (x) { */\n','puts("if (x) {");\n','#if (x)\n'):
            with self.subTest(head=head):
                self.assertEqual(self.inspect(head,body), [])
        self.assertEqual(self.inspect('if (x) {\n',body,suffix='.log'), [])
        self.assertEqual(self.inspect('if (x) {\n','use(x);\n','}\n'), [])
        self.assertEqual(self.inspect('if (x) {\n','if (y) {\n use(y);\n}\ncount++;\n'), [])
        self.assertEqual(self.inspect('if (x) {\n','puts("}");\ncount++;\n'), [])

if __name__=='__main__':
    unittest.main()
