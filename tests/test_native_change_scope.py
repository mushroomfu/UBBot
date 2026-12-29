# SPDX-License-Identifier: MulanPSL-2.0
from pathlib import Path
import runpy
import unittest

check=runpy.run_path(str(Path(__file__).resolve().parents[1]/'skills/ub-workflow/scripts/native_edit_review.py'))['inspect_changes']

def warnings(before,after,signals=()):
    return {item['code'] for item in check({'m.c':before},{'m.c':after},signals)}

class ChangeScope(unittest.TestCase):
    def test_complete_family(self):
        old='case ID_A_0_X: case ID_A_0_Y: return REV_A_0;\ncase ID_B_1_X: case ID_B_1_Y: return REV_B_1;\n'
        group='case ID_C_2_X: case ID_C_2_Y: return REV_C_2;\n'
        declarations=['#define ID_C_2_X 0x10\n#define ID_C_2_Y 0x11\n']
        ok=old+group+'#define REV_C_2 5\n'
        self.assertFalse(warnings(old,ok,declarations))
        self.assertIn('partial_family',warnings(old,ok.replace('case ID_C_2_Y: ',''),declarations))
        self.assertIn('indirect_family_alias',warnings(old,old+group+'#define REV_C_2 (REV_B_1)\n',declarations))
        self.assertNotIn('partial_family',warnings(old,ok.replace('case ID_C_2_Y: ',''),['/* #define ID_C_2_Y 1 */']))
        self.assertNotIn('partial_family',warnings('',ok.replace('case ID_C_2_Y: ',''),declarations))

    def test_initialization_alone(self):
        src='struct job opts;\nopts.a = item->a;\nopts.b = item->b;\nif(item->flags.on) send(&opts);'
        change=src.replace("opts;","opts = { 0 };")
        self.assertIn('initialization_only',warnings(src,change))
        self.assertNotIn('initialization_only',warnings(src,change+'\nopts.flags = item->flags;\n'))
        self.assertNotIn('initialization_only',warnings(src.replace('item->flags.on','active'),change.replace('item->flags.on','active')))

    def test_diagnostic_only(self):
        old='#define CHECK_MSG "Bad"\nif (strcmp(s, p)) return CHECK_MSG;\n'
        new=old.replace('CHECK_MSG','CORRECT_MSG').replace('"Bad"','"Invalid"')
        self.assertIn('diagnostic_only',warnings(old,new))
        self.assertNotIn('diagnostic_only',warnings(old,new.replace('strcmp','strcasecmp')))
        self.assertNotIn('diagnostic_only',warnings('','/* '+new+' */'))

if __name__=='__main__':unittest.main()
