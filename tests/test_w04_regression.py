# SPDX-License-Identifier: MulanPSL-2.0
"""The reset advisory must honor the same public evidence scope as validation."""
import runpy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / 'skills/ub-workflow/scripts/preflight_w04.py'
check = runpy.run_path(str(SCRIPT))['check']


class W04EvidenceScope(unittest.TestCase):
    def test_reset_advisories_skip_invalid_references(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'fixture' / 'observations').mkdir(parents=True)
            (root / 'task.md').write_text('Synthetic task')
            symptom = {'initial_symptom': 'reset recovery',
                       'observation_catalog': [{'id': 'OBS-01'}, {'id': 'OBS-02', 'available': False},
                                               {'id': 'OBS-03'}, {'id': 'OBS-05'}],
                       'unavailable_observations': ['OBS-03']}
            (root / 'fixture' / 'initial_symptom.json').write_text(json.dumps(symptom))
            for key in ('01', '02', '03', '04', '05'):
                (root / 'fixture' / 'observations' / ('OBS-' + key + '.log')).write_text(
                    'reset recovery\ngate blocked\n')
            draft = {'observed_evidence_refs': ['OBS-01:L1', 'OBS-02:L1', 'OBS-03:L1',
                                                 'OBS-04:L1', 'OBS-05:L1-L9'],
                     'first_suggestion': {'target_check': 'Read control group port1.',
                                          'expected_if_true': 'Reset counter increases.',
                                          'expected_if_false': 'Reset counter stays unchanged.'}}
            with patch.dict(check.__globals__, _read=Mock(wraps=check.__globals__['_read'])):
                read = check.__globals__['_read']
                issues = check(draft, root)
            paths = [call.args[-1] for call in read.call_args_list if 'observations' in call.args]
            self.assertEqual(paths.count('OBS-01.log'), 1)
            self.assertFalse(set(paths) & {'OBS-02.log', 'OBS-03.log', 'OBS-04.log', 'OBS-05.log'})
            self.assertTrue(any(issue['code'] == 'unavailable' for issue in issues))
            self.assertTrue(any(issue['code'] == 'span' for issue in issues))
            self.assertTrue(any(issue['code'] == 'timeline' for issue in issues))
            self.assertTrue(any(issue['code'] == 'timeline_decision' and 'OBS-01' in issue['message']
                                for issue in issues))


    def test_sentences_separate_cleanup_from_the_second_measurement(self):
        proposal = dict(
            target_check="Run set dev2 rate 1.5 for control, record rc and read rate. "
                         "Restore original rate. Run set dev2 rate 1.5 for intervention, record rc and read rate.",
            expected_if_true="Immediate readback is 1.5 in both phases.",
            expected_if_false="Immediate readback remains 0 in the intervention.")
        with tempfile.TemporaryDirectory() as temp:
            def codes():
                issues = check(dict(first_suggestion=proposal), Path(temp))
                return {item['code'] for item in issues}
            self.assertFalse({'pair', 'operation_match', 'measurement_reference'} & codes())
            proposal['target_check'] = proposal['target_check'].replace('1.5 for intervention', '2.5 for intervention')
            self.assertIn('operation_match', codes())
            proposal['expected_if_true'] = "Readback is 1.5 in both phases."
            self.assertIn('measurement_reference', codes())


if __name__ == '__main__':
    unittest.main()
