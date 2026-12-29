# SPDX-License-Identifier: MulanPSL-2.0
import copy
import hashlib
from pathlib import Path
import runpy
import tempfile
import unittest

api = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'skills/ub-workflow/scripts/submission_preflight.py'))


class CitationPairs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.review = api['Review'](self.root)
        self.row = dict(invalidated_by_version_change=True, v1_evidence_location='revisions/v1/lib/flow.c:L1-L5',
                        evidence_location='revisions/v2/lib/flow.c:1-5',
                        rationale='v1 returned the prior value. In v2 both guards return a new value.')
        self.source = 'if (empty(&pool))\n    return FLAG;\nnext = first(pool);\nif (!next->slot)\n    return FLAG;\n'
        self.witness = dict(read_v2_files_sha256={})
        self.write('v1', self.source.replace('FLAG', '0'))
        self.write('v2', self.source)

    def write(self, version, src):
        path = self.root / 'fixture/revisions' / version / 'lib/flow.c'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(src.encode())
        if version == 'v2':
            self.witness['read_v2_files_sha256']['lib/flow.c'] = hashlib.sha256(path.read_bytes()).hexdigest()

    def paired(self, **changes):
        return api['_joint_return_sites'](self.review, dict(self.row, **changes), self.witness)

    def test_advice_only(self):
        before = copy.deepcopy((self.row, self.witness))
        self.assertTrue(self.paired())
        note = api['_branch_notice'](self.review, self.row, self.witness)
        self.assertIn('shared outcome', note)
        self.assertNotIn('FLAG', note)
        self.assertNotIn('pool', note)
        self.assertEqual((self.row, self.witness), before)
        self.assertEqual(self.review.issues, [])
        self.assertTrue(api['_implicit_transition'](self.row['rationale']))

    def test_no_guessed_or_unbound_source(self):
        for v in ('revisions/v1/lib/flow.c:1-5', 'revisions/v2/lib/flow.c:1-4', 'revisions/v2/lib/flow.c:1-6',
                  'revisions/v2/lib/flow.c:5-1', 'revisions/v2/lib/flow.c:1-26', 'revisions/v2/lib/../lib/flow.c:1-5',
                  'revisions/v2/lib/other.c:1-5', 'revisions/v2/lib/flow.c:1-5:4', 'revisions/v2//lib/flow.c:1-5'):
            with self.subTest(v=v):
                self.assertFalse(self.paired(evidence_location=v))
        self.assertFalse(self.paired(invalidated_by_version_change=False))
        self.assertFalse(self.paired(v1_evidence_location=''))
        self.witness['read_v2_files_sha256']['lib/flow.c'] = '0'*64
        self.assertFalse(self.paired())
        self.assertNotIn('shared outcome', api['_branch_notice'](self.review, self.row, self.witness))

    def test_unequal_ambiguous_and_nondirect_results(self):
        for wrong in (self.source.replace('FLAG', 'OTHER', 1), self.source.replace('FLAG', 'fail()'),
                      self.source.replace('!next->slot', 'next->slot'), self.source.replace('!next->slot','empty(&pool)'),
                      self.source.replace('if', 'else if',1), self.source.replace('if', '// if',1),
                      self.source.replace('if', '/* if',1), self.source.replace('return', 'FAIL: return',1),
                      self.source.replace('next = first(pool);', '#else'), self.source.replace('!next->slot', '!active && test()')):
            with self.subTest(wrong=wrong):
                self.write('v2', wrong)
                self.assertFalse(self.paired())
        self.write('v2', self.source)
        self.write('v1', self.source.replace('FLAG', '1',1))
        self.assertFalse(self.paired())

    def test_unrelated_claims_keep_the_original_check(self):
        self.assertFalse(self.paired(invalidated_by_version_change=1))
        self.assertTrue(api['_implicit_transition']('v1 旧说明。v2 两个分支均返回标志位。'))
        self.assertFalse(api['_implicit_transition']('v2 both branches use the current value.'))
        self.assertFalse(api['_joint_return_sites'](self.review, self.row, None))
        self.assertFalse(api['_joint_return_sites'](self.review, None, self.witness))


if __name__ == '__main__':
    unittest.main()
