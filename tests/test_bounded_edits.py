# SPDX-License-Identifier: MulanPSL-2.0
from pathlib import Path
import unittest,runpy
api=runpy.run_path(str(Path(__file__).resolve().parents[1]/'skills/ub-workflow/scripts/native_edit_review.py'))
class Review(unittest.TestCase):
    def check_edits(self,old,new,task='reject unsupported prefixes'):
        findings=api['inspect_changes']({'x.c':old},{'x.c':new},iter([]),requirement=task)
        return [z['code']for z in findings if z['level']=='warning']
    def test_separator(self):
        a='/* syntax */\nchar *q = strtok_r(NULL, ",", &saved);\n'
        b=a.replace('syntax','explanation').replace('","','",:"')
        self.assertIn('widened_separator_only',self.check_edits(a,b))
        self.assertNotIn('widened_separator_only',self.check_edits(a,b,'allow alternative separators'))
        self.assertNotIn('widened_separator_only',self.check_edits(a,b+'if (!q) return -1;'))
        self.assertNotIn('widened_separator_only',self.check_edits(b,a))
        self.assertNotIn('widened_separator_only',self.check_edits(a,a.replace('syntax','strtok(NULL,"," )')))
    def test_numeric_gate(self):
        a='#if IS_ENABLED(CONFIG_SIZE)\n#define TOTAL (WIDTH + CONFIG_SIZE)\n#else\n#define TOTAL (WIDTH + LIMIT)\n#endif\n'
        b=a.replace(' + CONFIG_SIZE',' + max_t(int, CONFIG_SIZE, 1)')
        self.assertIn('numeric_config_selection',self.check_edits(a,b))
        self.assertNotIn('numeric_config_selection',self.check_edits(a,b.replace('IS_ENABLED','defined')))
        self.assertNotIn('numeric_config_selection',self.check_edits(a,b.replace(' + LIMIT',' + OTHER')))
        self.assertNotIn('numeric_config_selection',self.check_edits(a,a))
        self.assertNotIn('numeric_config_selection',self.check_edits('/*'+a+'*/','/*'+b+'*/'))
        self.assertNotIn('numeric_config_selection',self.check_edits(a,b.replace('CONFIG_SIZE,','CONFIG_ALT,')))
if __name__=='__main__':unittest.main()
