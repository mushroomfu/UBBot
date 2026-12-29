# SPDX-License-Identifier: MulanPSL-2.0
"""Check transition to delivery for repeated large source requests."""
import runpy
from pathlib import Path
import unittest

finish = runpy.run_path(str(Path(__file__).parents[1]/'evals/cannbot/window_budget.py'))['finish_reading']


class ReadingBudget(unittest.TestCase):
    def closing(self, **changes):
        context = dict(balance=200000, last_input=28000, turns=5, reads=10, role_pending=False, written=False)
        context.update(changes)
        return finish(**context)

    def test_reserve_the_write_and_confirmation(self):
        for balance, context in ((194816, 28580), (203948, 28280), (226911, 35580)):
            self.assertTrue(self.closing(balance=balance, last_input=context))
        self.assertFalse(self.closing(balance=320000, last_input=14000, turns=14))
        self.assertTrue(self.closing(balance=155000, last_input=30000))

    def test_pending_evidence(self):
        for args in (dict(reads=0), dict(turns=0), dict(role_pending=True), dict(written=True), dict(last_input=0)):
            self.assertFalse(self.closing(**args))

    def test_reject_bad_counters(self):
        for name in ('balance','last_input'):
            for v in (-1, None, False, '1'):
                with self.assertRaises(ValueError):
                    self.closing(**{name:v})
if __name__=='__main__':unittest.main()
