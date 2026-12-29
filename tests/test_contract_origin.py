# SPDX-License-Identifier: MulanPSL-2.0
from pathlib import Path
import hashlib
import runpy
import tempfile
import unittest

api=runpy.run_path(str(Path(__file__).resolve().parents[1]/'skills/ub-workflow/scripts/submission_preflight.py'))

class ContractOrigin(unittest.TestCase):
    def test_producer_and_references(self):
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)/'fixture/revisions/v2'
            work.mkdir(parents=True)
            code='struct gate *read_gate(int key)\n{\n    if (!key)\n        return NULL;\n    return lookup(key);\n}\n'
            caller='struct gate *g = read_gate(key);\nif (!g) return -1;\n'
            files={'lib.c':code,'app.c':caller}
            for k,s in files.items():(work/k).write_bytes(s.encode())
            receipt={f:hashlib.sha256(v.encode()).hexdigest()for f,v in files.items()}
            def assess(loc,claim='external callers of read_gate',seen=None):
                obj=api['Review'](tmp)
                row=dict(verdict='insufficient',evidence_location=loc,
                         checked_materials=['revisions/v2/lib.c','revisions/v2/app.c'])
                context=dict(suspected_scope=claim,statement='Are all consumers handling the result?')
                api['_producer_scope'](obj,row,'review',context,dict(read_v2_files_sha256=receipt if seen is None else seen))
                return [(v['code'],v['level'])for v in obj.issues]
            self.assertEqual(assess('revisions/v2/app.c:1-2'),[('external_contract_origin','warning')])
            self.assertFalse(assess('revisions/v2/lib.c:3-5'))
            self.assertFalse(assess('revisions/v2/app.c:1-2','external callers of another_entry'))
            self.assertFalse(assess('revisions/v2/app.c:1-2','internal use of read_gate'))
            self.assertFalse(assess('revisions/v2/app.c:1-2',seen={'app.c':receipt['app.c']}))
            self.assertFalse(assess('revisions/v2/../app.c:1-2'))
            (work/'lib.c').write_text('changed')
            self.assertFalse(assess('revisions/v2/app.c:1-2'))
    def test_clauses(self):
        self.assertTrue(api['_implicit_transition']('v1 one returned 0. v2 both guards return 1.'))
        self.assertTrue(api['_implicit_transition']('v1 这里成立。v2 两个分支均返回标志位。'))
        self.assertFalse(api['_implicit_transition']('v1 flag==0 returns 0. v2 flag==0 returns 1.'))
        self.assertFalse(api['_implicit_transition']('v2 both cases return 0.'))
if __name__=='__main__':unittest.main()
