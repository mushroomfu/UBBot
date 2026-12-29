# SPDX-License-Identifier: MulanPSL-2.0
"""Bound review to an explicit producer, an adjacent branch and an author's own claim."""
from pathlib import Path
from copy import deepcopy
import runpy
import unittest

src = Path(__file__).resolve().parents[1] / 'skills/ub-workflow/scripts/native_edit_review.py'
api = runpy.run_path(str(src))
review = api['missing_result_path']

PRODUCER = '''
static int inspect_part(int token)
{
    if (!token) {
        return -3;
    }
    return 0;
}
'''
CONSUMER = '''
static const char *report_state(int token)
{
    int status;
    while (token) {
        status = inspect_part(token);
        if (status == 0) {
            continue;
        }
        if (status > 0) {
            return REJECT_NOTE;
        }
    }
    return FALLBACK_NOTE;
}
'''
OLD = PRODUCER + CONSUMER.replace('status > 0', 'status != 0')
NEW = PRODUCER + CONSUMER
REPORT = 'report_state inspects the value produced by inspect_part.'

def run_check(after=NEW, before=OLD, report=REPORT, path='api.c'):
    args = ({path: before}, {path: after}, report)
    snap = deepcopy(args)
    results = review(*args)
    assert snap == args
    return results


class ReturnGuard(unittest.TestCase):
    def test_inconsistent_sign(self):
        item, = run_check()
        self.assertEqual((item['path'], item['level'], item['code']),
                         ('api.c', 'warning', 'result_branch_unverified'))
        self.assertIn('report_state', item['message'])
        self.assertIn('inspect_part', item['message'])
        self.assertNotRegex(item['message'], r'REJECT_NOTE|FALLBACK_NOTE|return [0-9]|check_id')
        self.assertEqual(api['inspect_changes']({'api.c': OLD}, {'api.c': NEW}, [], report=REPORT)[-1], item)

    def test_reverse_sign_and_no_continue(self):
        body = NEW.replace('return -3', 'return 9').replace('status >', 'status <')
        body = body.replace('        if (status == 0) {\n            continue;\n        }\n', '')
        self.assertEqual(len(run_check(body)), 1)

    def test_real_branch_and_existing_issue(self):
        self.assertFalse(run_check(NEW.replace('return -3;', 'return 1;')))
        self.assertFalse(run_check(NEW.replace('status >', 'status <')))
        self.assertFalse(run_check(NEW + '\n', NEW))
        self.assertFalse(run_check(NEW.replace('REJECT_NOTE', 'OTHER_NOTE'), NEW))

    def test_no_guessing_nonliteral_producer(self):
        for value in ['mode', 'other(token)', '(int)token', '12U', 'token ? 2 : 0', '-ERR', '(3)', '0x09']:
            with self.subTest(value=value):
                self.assertFalse(run_check(NEW.replace('-3', value)))
        self.assertFalse(run_check(NEW.replace('static int inspect_part', 'static unsigned inspect_part')))
        self.assertFalse(run_check(NEW.replace('    return 0;', '    if (token) return 0;')))
        self.assertFalse(run_check(NEW.replace('    return 0;', '    if (token)\n        return 0;')))

    def test_ambiguous_scope_or_configuration(self):
        for code in ('#ifdef SPECIAL\n' + PRODUCER + '#endif\n' + CONSUMER,
                     PRODUCER + PRODUCER + CONSUMER,
                     NEW.replace('return -3;', '#if MODE\nreturn -3;\n#endif'),
                     '#define inspect_part fn\n' + NEW,
                     NEW.replace('int status;', 'int status;\n    unsigned status;'),
                     NEW.replace('int status;', 'unsigned status;')):
            self.assertFalse(run_check(code))

    def test_status_can_change_or_be_unrelated(self):
        for code in (NEW.replace('inspect_part(token);', 'inspect_part(token);\n    status++;'),
                     NEW.replace('status >', 'other >'), NEW.replace('status >', 'status >='),
                     NEW.replace('= inspect_part(token);', '= (int)inspect_part(token);'),
                     NEW.replace('    if (status >', '    update(&status);\n    if (status >')):
            self.assertFalse(run_check(code))

    def test_lexical_noise_does_not_create_evidence(self):
        self.assertFalse(run_check('/*\n' + NEW + '\n*/'))
        self.assertEqual(len(run_check(NEW.replace('return -3;', '/* return 1; */ return -3;'))), 1)
        self.assertFalse(run_check(NEW.replace('return -3;', 'return status; /* return -1; */')))
        self.assertFalse(run_check(NEW.replace('return REJECT_NOTE;', 'log_event(status);')))

    def test_only_reported_interfaces_and_changed_files(self):
        for text in [None, '', 'report_state only', 'inspect_part only', 'report_state inspect_part2']:
            self.assertFalse(run_check(report=text))
        self.assertFalse(run_check(path='lib.rs'))
        self.assertFalse(run_check(NEW, NEW))
        self.assertFalse(run_check(NEW + (' ' * 524288)))


if __name__ == '__main__':
    unittest.main()
