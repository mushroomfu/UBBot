# SPDX-License-Identifier: MulanPSL-2.0
import json
from pathlib import Path
import runpy
import tempfile
import unittest

lib=runpy.run_path(str(Path(__file__).resolve().parents[1]/'evals/cannbot/order_review.py'))

class Orders(unittest.TestCase):
    def setUp(self):
        location=tempfile.TemporaryDirectory()
        self.addCleanup(location.cleanup)
        self.root=Path(location.name)
        self.changes=self.root/'changes'
        self.changes.mkdir()
        self.source=self.root/'project/file.txt'
        self.source.parent.mkdir()
        self.source.write_bytes(b'one\n')
        for key,old,new in [('last','two','three'),('first','one','two')]:
            (self.changes/(key+'.patch')).write_bytes(
                f'--- a/file.txt\n+++ b/file.txt\n@@ -1 +1 @@\n-{old}\n+{new}\n'.encode())
        self.order=['first.patch','last.patch']
    def call(self, order):
        key,out=lib['preview'](self.root,self.root/'preview',dict(order=order))
        self.assertFalse(out['submitted'] or out['compiled'])
        self.assertNotIn('check_id',out)
        self.assertFalse((self.root/'delivery.json').exists())
        self.assertEqual(self.source.read_bytes(),b'one\n')
        stored=json.loads((self.root/'preview'/(key+'.json')).read_bytes())
        self.assertEqual(stored,dict(arguments=dict(order=order),result=out))
        return out
    def test_actual_application(self):
        valid=self.call(self.order)
        self.assertTrue(valid['applied'])
        self.assertEqual(valid['count'],2)
        bad=self.call(self.order[::-1])
        self.assertFalse(bad['applied'])
        self.assertEqual(bad['stopped_at'],1)
        self.assertEqual(bad['patch_sha256'],valid['patch_sha256'][::-1])
    def test_missing_or_outside(self):
        for seq in [[],None,{},self.order[:1],self.order+self.order,self.order[:1]*2,['../first.patch','last.patch'],[{},'last.patch']]:
            out=self.call(seq)
            self.assertFalse(out['applied'])
            self.assertNotIn('patch_sha256',out)
    def test_rename_is_checked(self):
        p=self.changes/self.order[-1]
        p.write_bytes(b'diff --git a/file.txt b/new.txt\nsimilarity index 100%\nrename from file.txt\nrename to new.txt\n')
        self.assertTrue(self.call(self.order)['applied'])
        p.write_bytes(p.read_bytes().replace(b'rename from file.txt',b'rename from ../file.txt'))
        self.assertIn('error',self.call(self.order))
    def test_unsafe_source_rejected(self):
        p=self.changes/self.order[0]
        for field in [b'../bad', b'/other', b'.git/HEAD', b'a/../../f', b'x:y']:
            p.write_bytes(b'--- a/'+field+b'\n+++ b/file.txt\n@@ -1 +1 @@\n-one\n+two\n')
            self.assertIn('error',self.call(self.order))

if __name__=='__main__':unittest.main()
