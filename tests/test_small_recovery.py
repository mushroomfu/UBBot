# SPDX-License-Identifier: MulanPSL-2.0
"""Short technical retries retain the same evidence and admission checks."""
import unittest
import runpy,sys
from pathlib import Path
root = Path(__file__).resolve().parents[1]/'evals/cannbot'
sys.path.insert(0,str(root))
try:
    measure=runpy.run_path(str(root/'source_focus.py'))['brief_recovery']
finally:
    sys.path.pop(0)

ACTIVE=dict(active=True,elapsed_turns=1,read_count=0,used=7600,balance=93000,last_input=7300,
            waiting=False,closed=False,drafting=False,receipt=False)


class Recovery(unittest.TestCase):
    def test_initial_open_turn(self):
        message=measure(**ACTIVE)
        self.assertEqual(set(message),{'text','initial','previous_context'})
        self.assertEqual(message['initial'],100600)
        self.assertEqual(message['previous_context'],7300)
        self.assertNotRegex(message['text'],r'check_id|[0-9]|TASK-|\.patch')
        self.assertIn('证据',message['text'])

    def test_control_does_not_skip_tools(self):
        data=dict(ACTIVE,active=False,elapsed_turns=0,used=0,last_input=0)
        self.assertIn('source_view',measure(**data)['text'])
        for change in [dict(used=2),dict(last_input=1),dict(read_count=1),dict(elapsed_turns=1),dict(balance=95001)]:
            self.assertFalse(measure(**dict(data,**change)))

    def test_no_unrelated_turn(self):
        for key in ('waiting','closed','drafting','receipt'):
            self.assertFalse(measure(**dict(ACTIVE,**{key:True})))
        for change in [dict(active=False),dict(elapsed_turns=0),dict(elapsed_turns=2),dict(read_count=2),
                       dict(last_input=8000),dict(last_input=3000),dict(balance=350000),dict(balance=1040)]:
            self.assertFalse(measure(**dict(ACTIVE,**change)))

    def test_unknown_counter(self):
        for key in ('elapsed_turns','read_count','used','balance','last_input'):
            for value in (None,-5,True,2.2):
                self.assertFalse(measure(**dict(ACTIVE,**{key:value})))
        for key in ('active','waiting','closed','drafting','receipt'):
            self.assertFalse(measure(**dict(ACTIVE,**{key:0})))


if __name__=='__main__':unittest.main()
