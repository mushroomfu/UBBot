# SPDX-License-Identifier: MulanPSL-2.0
import runpy
from pathlib import Path
import sys
import unittest

root=Path(__file__).parents[1]/'evals/cannbot'
sys.path.insert(0,str(root))
try:
    regions=runpy.run_path(str(root/'source_focus.py'))['_related_windows']
finally:
    sys.path.pop(0)


class Declarations(unittest.TestCase):
    def windows(self,chosen,headers):
        data={'src/file.c':chosen,**headers}
        return list(regions(data,{'src/file.c':set(range(len(chosen)))}))

    def test_result_names(self):
        headers={'include/model.h':['#define RESULT_A 1','#define RESULT_B 2','#define RESULT_C 3']}
        names=[' return RESULT_A;', ' return RESULT_C;']
        self.assertEqual(self.windows(names,headers),[('include/model.h',0,3)])
        self.assertFalse(self.windows(names[:1]*2,headers))
        self.assertFalse(self.windows([' return RESULT_AUX;', ' return RESULT_C;'],headers))
        self.assertFalse(self.windows(names,{'note.txt':headers['include/model.h']}))

    def test_member_context(self):
        lines=['typedef struct target {','  int key;','  int mode;','} target_t;']
        headers={'unit.h':lines}
        body=[' target_t dst;', ' dst.key = 2;', ' dst.mode = 1;']
        self.assertEqual(self.windows(body,headers),[('unit.h',0,4)])
        self.assertFalse(self.windows(body,{'unit.h':lines,'duplicate.h':lines}))
        self.assertFalse(self.windows(body[:2]+[' dst.key = 3;'],headers))
        self.assertFalse(self.windows(body[:2]+[' dst.mode == 3;'],headers))
        self.assertFalse(self.windows(body,{'unit.h':lines[:1]+[' int unused;']*30+lines[1:]}))
        self.assertFalse(self.windows(body,{'unit.h':lines[:-1]}))
if __name__=='__main__':unittest.main()
