# SPDX-License-Identifier: MulanPSL-2.0
"""Receipt prompts may express format constraints only."""
import runpy, unittest
from pathlib import Path
note=runpy.run_path(str(Path(__file__).resolve().parents[1]/'evals/cannbot/native_catalog.py'))['local_stage_note']


class CompactMessage(unittest.TestCase):
    def test_one_line_no_values_or_examples(self):
        text=note('W01','dsh','receipt')
        self.assertIn('同一行',text)
        self.assertIn('紧凑',text)
        self.assertIn('原始字符串',text)
        self.assertNotRegex(text,r'[\r\n{}0-9]|check_id\s*[:=]|[a-f0-9]{12}')

    def test_no_other_phase(self):
        for client in ('codex','unknown','claude','opencode','zcode','kimi','agy'):
            self.assertNotIn('首尾大括号',note('W01',client,'receipt'))
        for flow in ('W02','W03','W04','W05',None):
            self.assertFalse(note(flow,'dsh','receipt'))
        for step in ('report','pending','inspect',None):
            self.assertNotIn('check_id',note('W01','dsh',step))


if __name__=='__main__':unittest.main()
