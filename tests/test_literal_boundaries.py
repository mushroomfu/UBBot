# SPDX-License-Identifier: MulanPSL-2.0
from pathlib import Path
import runpy
import tempfile
import unittest

scripts=Path(__file__).resolve().parents[1]/'skills/ub-workflow/scripts'
mismatches=runpy.run_path(str(scripts/'preflight_w02.py'))['_page_quantity_mismatches']
Review=runpy.run_path(str(scripts/'submission_preflight.py'))['Review']

class Boundaries(unittest.TestCase):
    def test_shift_stride(self):
        self.assertEqual(mismatches('PAGE_SIZE=0x2000, PAGE_SHIFT=13. hardware_page_size_bytes=1024',8192,1024),[])
        self.assertEqual(mismatches('PAGE_SHIFT=12. PAGE_SIZE=0x1000. hardware_page_size_bytes=8192',8192,1024),
                         ['PAGE_SHIFT','PAGE_SIZE','hardware_page_size_bytes'])
        self.assertEqual(mismatches('PAGE_SIZE = 8 KiB. PAGE_SHIFT = 12 + 1. BASE_PAGE_SIZE=128',8192,1024),[])
        self.assertEqual(mismatches('PAGE_SHIFT=0x0D. PAGE_SIZE=1 << PAGE_SHIFT',8192,1024),[])
        self.assertEqual(mismatches('PAGE_SHIFT=0',7,4096),[])
        self.assertEqual(mismatches('PAGE_SIZE=0x80*64',8192,1024),[])

    def test_window_edges(self):
        with tempfile.TemporaryDirectory() as folder:
            location=Path(folder)/'fixture/revisions/v2'
            location.mkdir(parents=True)
            code="if (active &&\n    !suspended)\n    return 9;\nreturn 3; // &&\n"
            for name in ('logic.c','notes.log'):
                (location/name).write_text(code)
            def check(span):
                v=Review(folder)
                v.reference('revisions/v2/'+span,'v2','citation')
                return {(x['code'],x['level']) for x in v.issues}
            self.assertIn(('split_expression','warning'),check('logic.c:2-3'))
            self.assertIn(('split_expression','warning'),check('logic.c:1-1'))
            self.assertNotIn(('split_expression','warning'),check('logic.c:1-3'))
            self.assertNotIn(('split_expression','warning'),check('notes.log:2-3'))
            self.assertIn(('location','error'),check('logic.c:1-8'))
            self.assertIn(('location','error'),check('../v2/logic.c:1-3'))
if __name__=='__main__':unittest.main()
