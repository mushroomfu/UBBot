# SPDX-License-Identifier: MulanPSL-2.0
"""A role read remains preparation. A path must be read by the respondent."""
from pathlib import Path
import inspect
import itertools
import json
import runpy
import unittest

api = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'evals/cannbot/native_catalog.py'))
step = api['source_step']


class SourceStep(unittest.TestCase):
    def test_codex_both_arms(self):
        for enabled, read in itertools.product([True, False], repeat=2):
            hint = step('W01', 'codex', enabled, False, False, False, read, False)
            for token in ('path', 'start', 'count', 'source_view'):
                self.assertIn(token, hint)
            if read:
                self.assertIn('若仅有', hint)
                self.assertNotIn('先调用', hint)
            else:
                self.assertIn('不传 query', hint)

    def test_no_new_turn_after_close_or_report(self):
        for client in ('opencode', 'codex'):
            for flags in itertools.product([True, False], repeat=4):
                waiting, checked, closed, drafting = flags
                if any(flags):
                    self.assertEqual(step('W01', client, True, waiting, checked, closed, False, drafting), '')

    def test_roles_do_not_conclude_the_task(self):
        args = ('W01', 'opencode')
        self.assertIn('继续', step(*args, True, False, False, False, False, False))
        self.assertFalse(step(*args, False, False, False, False, False, False))
        self.assertFalse(step(*args, True, False, False, False, True, False))
        self.assertFalse(step(*args, True, True, False, False, False, False))

    def test_outside_scope(self):
        for name in ('agy', 'claude', 'kimi', 'zcode', 'dsh', None, 'codex2'):
            self.assertFalse(step('W01', name, True, False, False, False, False, False))
        for flow in ('W02', 'W03', 'W04', 'W05', None):
            self.assertFalse(step(flow, 'codex', True, False, False, False, False, False))

    def test_no_input_material_or_generated_operation(self):
        self.assertEqual(list(inspect.signature(step).parameters),
            ['workflow', 'client', 'enabled', 'waiting', 'checked', 'closed', 'inspected', 'drafting'])
        for client in ('opencode', 'codex'):
            for flags in itertools.product([True, False], repeat=6):
                hint = step('W01', client, *flags)
                self.assertNotRegex(hint, r'check_id|TASK-|RUN-|[{}]|[a-f0-9]{12}|\w+\.[ch]\b|/|[0-9]')
                with self.assertRaises(ValueError):
                    json.loads(hint)


if __name__ == '__main__':
    unittest.main()
