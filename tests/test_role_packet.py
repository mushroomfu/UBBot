# SPDX-License-Identifier: MulanPSL-2.0
import copy
import hashlib
import json
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
role_packet = runpy.run_path(str(ROOT/'evals/cannbot/native_catalog.py'))['role_packet']


class DeferredSource(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        task = '修正显示\n保留原配置。\r\n'
        env = '{"allow_write":false}\n'
        self.original = '## task.md\n' + task + '\n## environment.json\n' + env
        excerpt = ' 15\t/* sample */\n'
        self.full = self.original + '\n## source-map.txt\n' + excerpt
        self.flow = SimpleNamespace(w='W01', enabled=True, sid='unique', inline=self.full, d=d)
        self.missing = ['role.txt']
        self.rec = dict(session='unique', role_stage_only=True, remaining_role_files=self.missing)
        h = lambda v: hashlib.sha256(v.encode()).hexdigest()
        self.pin = dict(files={'task.md':h(task), 'environment.json':h(env)},sha256=h(self.full),excerpt=h(excerpt))
        (d/'packet.json').write_bytes(json.dumps(self.pin).encode())
        (d/'inlined-packet.json').write_bytes(json.dumps(dict(sha256=h(self.full),bytes=len(self.full.encode()))).encode())

    def test_restoration_after_role(self):
        rec = copy.deepcopy(self.rec)
        got = role_packet(self.flow,rec,self.missing,False)
        self.assertEqual(got,self.original)
        self.assertEqual(self.flow.inline,self.full)
        self.assertEqual(rec['deferred_excerpt']['deferred_bytes'],len(self.full.encode())-len(got.encode()))
        self.assertEqual(role_packet(self.flow,{},[],False),self.full)
        self.assertEqual(rec['deferred_excerpt']['packet'],self.pin['sha256'])

    def test_cross_session_and_stage_fail_closed(self):
        for delta in [dict(receipt_only=True),dict(session='new'),dict(remaining_role_files=[]),
                      dict(role_stage_only=False),dict(delivery_window=True)]:
            with self.subTest(delta=delta):
                rec=dict(self.rec,**delta)
                self.assertEqual(role_packet(self.flow,rec,self.missing,False),self.full)
                self.assertNotIn('deferred_excerpt',rec)
        self.assertEqual(role_packet(self.flow,self.rec,self.missing,True),self.full)
        self.flow.enabled=False
        self.assertEqual(role_packet(self.flow,self.rec,self.missing,False),self.full)
        self.flow.enabled=True
        for w in ('W02','W03','W04','W05'):
            self.flow.w=w
            self.assertEqual(role_packet(self.flow,self.rec,self.missing,False),self.full)

    def test_modified_or_ambiguous_packet(self):
        for raw in (self.full+'x',self.full+'\n## source-map.txt\n',self.full.replace('原配置','新配置')):
            self.flow.inline=raw
            self.assertEqual(role_packet(self.flow,self.rec,self.missing,False),raw)
            self.assertNotIn('deferred_excerpt',self.rec)
        self.flow.inline=self.full
        for change in ({'files':{}},{'sha256':'0'*64},{'excerpt':'1'*64}):
            (self.flow.d/'packet.json').write_bytes(json.dumps(dict(self.pin, **change)).encode())
            self.assertEqual(role_packet(self.flow,self.rec,self.missing,False),self.full)
            self.assertNotIn('deferred_excerpt',self.rec)

if __name__ == '__main__':
    unittest.main()
