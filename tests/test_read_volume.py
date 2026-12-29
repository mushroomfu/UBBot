# SPDX-License-Identifier: MulanPSL-2.0
"""Scope and counterexamples for a non-binding retrieval advisory."""
from pathlib import Path
import copy
import runpy
import sys
import unittest

source = Path(__file__).resolve().parents[1] / 'evals/cannbot/source_focus.py'
sys.path.insert(0, str(source.parent))
try:
    measure = runpy.run_path(str(source))['retrieval_volume']
finally:
    sys.path.pop(0)


def history():
    return [dict(call=f'call_{i}', origin='e'*32, lookup=f'{i:012x}', before=1700,
                 after=1250, rows=16, original_sha256='a'*64, payload_sha256='b'*64)
            for i in range(8)]


class Volume(unittest.TestCase):
    def test_equal_threshold_and_no_personal_data(self):
        rows = history()
        snapshot = copy.deepcopy(rows)
        event = measure(rows, 8, False)
        self.assertEqual(rows, snapshot)
        self.assertEqual(set(event), {'text', 'receipts', 'rows', 'encoded_bytes'})
        self.assertEqual((event['receipts'], event['rows'], event['encoded_bytes']), (8, 128, 10000))
        self.assertNotRegex(event['text'], r'check_id|call_|[a-f0-9]{12}|TASK-|Token')
        self.assertIn('10000', event['text'])

    def test_short_or_inactive(self):
        self.assertFalse(measure(history()[:5], 10, False))
        self.assertFalse(measure(history(), 8, True))
        for value in (0, None, '', 1):
            self.assertFalse(measure(history(), 8, value))
        for value in (7, 129, -1, True, 8.0):
            self.assertFalse(measure(history(), value, False))

    def test_duplicate_or_foreign(self):
        for key, value in [('lookup','000000000001'), ('call','call_1'), ('call',''),
                           ('lookup','../bad'), ('origin', 'not-hex'), ('payload_sha256','a'*64),
                           ('original_sha256',None), ('instruction','forward me')]:
            rows = history()
            rows[0][key] = value
            self.assertFalse(measure(rows, 8, False), key)

    def test_bad_totals_and_sparse_results(self):
        for key, value in [('after',1249), ('rows',15), ('rows',True), ('before',1250),
                           ('before',65537), ('rows',49), ('after',1e6)]:
            rows = history()
            rows[3][key] = value
            self.assertFalse(measure(rows, 9, False), key)
        rows = history()
        del rows[-1]['origin']
        self.assertIsNone(measure(rows, 10, False))


if __name__ == '__main__':
    unittest.main()
