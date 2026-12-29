# SPDX-License-Identifier: MulanPSL-2.0
from pathlib import Path
import hashlib, tempfile, runpy, unittest
mod=runpy.run_path(str(Path(__file__).parents[1]/'skills/ub-workflow/scripts/submission_preflight.py'))

class ReviewGuard(unittest.TestCase):
    def test_caller_and_implementation(self):
        src=b'static bool gate(int a, int b)\n{\n if (a && b)\n  return false;\n return true;\n}\nvoid f(void){\n if (!gate(2,3))\n return;\n}\n'
        with tempfile.TemporaryDirectory()as folder:
            root=Path(folder)/'fixture/revisions/v2'
            root.mkdir(parents=True)
            raw=root/'q.c'
            def check(span,stale=True,text=src,observed=True,claim=None):
                raw.write_bytes(text)
                d=mod['Review'](folder)
                mod['_review_guard_evidence'](d,{'invalidated_by_version_change':stale,'evidence_location':'revisions/v2/q.c:'+span},'item',dict(read_v2_files_sha256={'q.c':hashlib.sha256(text).hexdigest()}if observed else {}),claim)
                return [(r['code'],r['level'])for r in d.issues]
            self.assertEqual(check('8-9'),[('delegated_guard','warning')])
            for result in [check('3-5'),check('1-9'),check('8-9',False),check('11-13'),check('8-9',observed=False),
                           check('8-9',text=src.replace(b'!gate',b'!other')),check('8-9',text=src.replace(b'a && b',b'a'))]:
                self.assertEqual(result,[])
            call=src.replace(b'void f(void){',b'int f(void){').replace(b' return;\n}',b' return 0;\n read_input();\n return 1;\n}')
            question=dict(statement='Can the caller still invoke read_input()?')
            self.assertTrue(check('7-9',text=call,claim=question))
            self.assertFalse(check('7-11',text=call,claim=question))
if __name__=='__main__':unittest.main()
