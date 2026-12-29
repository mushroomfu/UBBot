# SPDX-License-Identifier: MulanPSL-2.0
"""Regression checks for case identity, deadlines, and reading counters."""
import importlib.util
import json
from pathlib import Path
import socket
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1] / 'evals' / 'cannbot'

def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

budget = load('budget_book')
deadlines = load('deadlines')
window = load('window_budget')
late = load('late')

class CloudBudgets(unittest.TestCase):
    def test_case_identity_cannot_reset_with_new_run_id(self):
        limits = {f'W0{i}': dict(token_limit=100, timeout_seconds=30) for i in range(1, 6)}
        with tempfile.TemporaryDirectory() as td:
            book = budget.BudgetBook(Path(td) / 'book', limits)
            card = dict(client='client', opaque_task_id='task', round=1, arm='candidate', assessment='W01', run_id='one')
            book.open(card, 'first')
            book.reserve('first', 'request', 100)
            book.settle('first', 'request', 'response', 100)
            book.close('first', 1)
            with self.assertRaises(budget.Limit):
                book.open(dict(card, run_id='two'), 'reset')
            book.open(card, 'retry')
            with self.assertRaises(budget.Limit):
                book.reserve('retry', 'second', 1)
            book.open(dict(card, opaque_task_id='other', run_id='other'), 'separate')
            book.reserve('separate', 'separate-request', 100)

    def test_deadline_preserves_socket_timeout(self):
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        class Connection:
            sock = left
        import time
        ctx = dict(started=time.monotonic(), wall_ms=30000)
        left.settimeout(60)
        with deadlines.bound(Connection(), ctx, {}):
            self.assertLess(left.gettimeout(), 60)
        self.assertEqual(left.gettimeout(), 60)
        left.setblocking(False)
        with deadlines.bound(Connection(), ctx, {}):
            self.assertEqual(left.gettimeout(), 0)
        self.assertEqual(left.gettimeout(), 0)

    def test_late_response_requires_matching_frame_and_is_charged(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            result = base / 'results' / 'client' / 'task' / 'attempt'
            gateway = base / 'gateway' / 'session'
            result.mkdir(parents=True)
            gateway.mkdir(parents=True)
            def write(path, value):
                path.write_text(json.dumps(value))
            receipt = dict(session_id='session', run_id='run', ended_at_utc='2026-01-01T00:00:01+00:00')
            row = dict(session='session', response_id='reply', status=200, effort='high',
                       req='cannbot/deepseek-v4.1-flash', served='deepseek-v4-1-flash-261214',
                       provider='cannbot', **{'in': 10, 'cache_read': 3, 'cache_write': 2, 'out': 5})
            frame = dict(session='session', status=200, controller_request='call', response_ids=['reply'],
                         start='2026-01-01T00:00:00+00:00', end='2026-01-01T00:00:02+00:00')
            write(result / 'receipt.json', receipt)
            write(result / 'usage.json', [])
            write(gateway / 'index.json', [row])
            write(result / 'wire-1', frame)
            proof, = late.reconcile(base)['run']
            self.assertEqual(proof['tokens'], 20)
            self.assertFalse(proof['accepted_as_client'])
            write(result / 'wire-1', dict(frame, session='wrong'))
            with self.assertRaises(AssertionError):
                late.reconcile(base)
            write(result / 'wire-1', frame)
            write(result / 'usage.json', [row])
            self.assertEqual(late.reconcile(base), {})

    def test_invalid_counters_rejected_even_when_inactive(self):
        state = dict(balance=100000, last_input=100, turns=1, reads=1, role_pending=False, written=False)
        self.assertFalse(window.finish_reading(**dict(state, written=True)))
        self.assertFalse(window.finish_reading(**dict(state, reads=0)))
        for change in (dict(reads=-1), dict(turns=-1), dict(balance=-1, written=True), dict(reads=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                window.finish_reading(**dict(state, **change))

if __name__ == '__main__':
    unittest.main()
