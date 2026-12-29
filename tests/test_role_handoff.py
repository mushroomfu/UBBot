# SPDX-License-Identifier: MulanPSL-2.0
import unittest,tempfile,hashlib,json,runpy,copy
from pathlib import Path
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1]
api=runpy.run_path(str(ROOT/'evals/cannbot/native_catalog.py'))
class NativeHandoff(unittest.TestCase):
    def test_activation(self):
        for client in ('agy','dsh','claude','opencode'):
            f=SimpleNamespace(client=client,sid='actor',enabled=True,w='W01')
            stage=dict(session='actor',remaining_role_files=['r'],role_stage_only=True)
            self.assertTrue(api['initial_native'](f,stage))
            self.assertTrue(api['needs_roles'](f,stage))
            self.assertTrue(api['needs_roles'](f,dict(session='wrong',remaining_role_files=[])))
            self.assertFalse(api['needs_roles'](f,dict(session='actor',remaining_role_files=[])))
            f.enabled=False;self.assertFalse(api['initial_native'](f,stage))
    def test_no_inferred_permission(self):
        with tempfile.TemporaryDirectory()as tmp:
            d=Path(tmp);f=SimpleNamespace(client='dsh',sid='actor',w='W01',d=d)
            rec=dict(start='2',tools=[],session='actor')
            probe=api['repeated_placeholder']
            for i in range(2):
                key='0'*11+str(i)
                orig=d/'preflight'/key;orig.mkdir(parents=True)
                raw=json.dumps(dict(edits=[dict(path='p')],report='x')).encode()
                (orig/'draft.txt').write_bytes(raw)
                event=dict(check_id=key,draft_sha256=hashlib.sha256(raw).hexdigest(),ready=False,error='A report must provide a validation plan.')
                (orig/'report.json').write_text(json.dumps(event))
                self.assertFalse(probe(f,rec))
                file=d/('wire-'+str(i)+'.json')
                write=dict(status=200,session='actor',draft_checks=[key],end='1')
                file.write_text(json.dumps(write))
            self.assertTrue(probe(f,rec))
            self.assertFalse(probe(f,dict(rec,session='different')))
            self.assertFalse(probe(f,dict(rec,receipt_only=True)))
            self.assertFalse(probe(f,dict(rec,remaining_role_files=['agent'])))
            for c in [dict(status=500),dict(session='other'),dict(draft_checks=[]),dict(end='3')]:
                file.write_text(json.dumps(dict(write,**c)))
                self.assertFalse(probe(f,rec))
            file.write_text(json.dumps(write))
            for c in [dict(ready=True),dict(error='substantive problem'),dict(draft_sha256='invalid')]:
                (orig/'report.json').write_text(json.dumps(dict(event,**c)))
                self.assertFalse(probe(f,rec))
            (orig/'report.json').write_text(json.dumps(event))
            (orig/'draft.txt').write_text('modified')
            self.assertFalse(probe(f,rec))
    def test_role_links(self):
        leader=(ROOT/'agents/ub-leader.md').read_text(encoding='utf8')
        spec=(ROOT/'skills/ub-workflow/leader-stages.md').read_text(encoding='utf8')
        catalog=json.loads((ROOT/'catalog/lock.json').read_bytes())['skills']['ub-workflow']
        entry=ROOT/'skills/ub-workflow/SKILL.md'
        self.assertEqual(catalog['path'],entry.relative_to(ROOT).as_posix())
        self.assertEqual(catalog['sha256'],hashlib.sha256(entry.read_bytes()).hexdigest())
        self.assertIn('skills/ub-workflow/leader-stages.md',leader)
        self.assertIn('## 测试/验证状态语义',leader)
        self.assertIn('## 核心禁止行为',leader)
        for section in ('## 输入契约','## 流程类型定义','## Dispatch 契约','## 执行流程'):
            self.assertIn(section,spec)
            self.assertNotIn(section,leader)
        for item in ('routing.md','dispatch-protocol.md','SKILL.md'):
            self.assertIn('leader-stages.md',(ROOT/'skills/ub-workflow'/item).read_text(encoding='utf8'))
if __name__=='__main__':unittest.main()
