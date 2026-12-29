# SPDX-License-Identifier: MulanPSL-2.0
"""Witnessed distinctions in public source. No synthesis or scoring."""
from pathlib import Path
import runpy
import sys
import unittest
root = Path(__file__).resolve().parents[1] / 'evals/cannbot'
sys.path.insert(0, str(root))
try:
    api = runpy.run_path(str(root/'source_focus.py'))
finally:
    sys.path.pop(0)
contrast = api['partition_contrast']
scope = api['switch_scope']
EXAMPLE = '''Public text search, with original line numbers and explicit gaps. Test fixture.
FILE data.c
5 switch (mode) {
6 case ITEM_KIND_RED:
7 case ITEM_KIND_GREEN:
8 case ITEM_KIND_BLUE:
9     break;
10 default:
11     return false;
12 }
...
25 switch (mode) {
26 case ITEM_KIND_RED:
27     return RESULT_A;
28 case ITEM_KIND_GREEN:
29     return RESULT_B;
30 case ITEM_KIND_GRAY:
31     return RESULT_A;
32 default:
33     return RESULT_OTHER;
34 }
FILE input.h
4 #define ITEM_KIND_RED 0x04
5 #define ITEM_KIND_GREEN 0x06
6 #define ITEM_KIND_BLUE 0x07
7 #define ITEM_KIND_GRAY 0x09
11 #define RESULT_A (10U)
12 #define RESULT_B 0xB
13 #define RESULT_OTHER 22
'''


class Contrast(unittest.TestCase):
    def test_counterexample_does_not_name_or_fill_any_output(self):
        self.assertEqual(contrast(EXAMPLE), 1)
        result = scope(EXAMPLE)
        self.assertEqual(result['contrasting_groups'], 1)
        self.assertIn('反例', result['text'])
        self.assertNotRegex(result['text'], r'[0-9]|ITEM|RESULT|GRAY|RED|mode|data\.c|input\.h|check_id')
        self.assertEqual(contrast(EXAMPLE.replace('break;', 'return true;')), 1)

    def test_do_not_count_numeric_aliases_or_missing_values(self):
        for target in ('10', '0xA', '(10u)', 'RESULT_A', 'BASE + 4', '011'):
            sample = EXAMPLE.replace('RESULT_B 0xB', 'RESULT_B ' + target)
            self.assertFalse(contrast(sample))
            self.assertNotIn('contrasting_groups', scope(sample))
        self.assertFalse(contrast(EXAMPLE.replace('ITEM_KIND_GREEN 0x06', 'ITEM_KIND_GREEN 4U')))
        self.assertFalse(contrast(EXAMPLE + '14 #define RESULT_B 0xB\n'))

    def test_different_switch_or_source_unit_is_insufficient(self):
        for sample in (EXAMPLE.replace('25 switch (mode)', '25 switch (other)'),
                       EXAMPLE.replace('25 switch', 'FILE other.c\n25 switch'),
                       EXAMPLE.replace('5 switch (mode)', '5 switch (getValue(mode, 1))', 1),
                       EXAMPLE.replace('30 case ITEM_KIND_GRAY', '30 case ITEM_KIND_BLUE')):
            self.assertFalse(contrast(sample))

    def test_gaps_duplicates_or_nonliteral_control(self):
        for sample in (EXAMPLE.replace('8 case', '...\n8 case'), EXAMPLE.replace('27     return', '27     if (ok) return'),
                       EXAMPLE.replace('27     return', '26     return'), EXAMPLE.replace('break;', 'log_it(); break;'),
                       EXAMPLE.replace('9     break;', '9     return false;'), EXAMPLE.replace('10 default:', '10 case ITEM_KIND_GREEN:'),
                       EXAMPLE.replace('12 }', '12 #endif'), EXAMPLE.replace('31     return RESULT_A;', '31     return get_kind();')):
            self.assertFalse(contrast(sample))

    def test_untrusted_or_incomplete_packets(self):
        for sample in (None, {}, EXAMPLE[20:], EXAMPLE + 'a'*12000, EXAMPLE.replace('data.c', '../data.c'),
                       EXAMPLE.replace('input.h', '/input.h'), EXAMPLE + 'FILE input.h\n',
                       EXAMPLE.replace('ITEM_KIND_GREEN 0x06', 'ITEM_KIND_GREEN UNKNOWN_CODE')):
            self.assertFalse(contrast(sample))


if __name__ == '__main__':
    unittest.main()
