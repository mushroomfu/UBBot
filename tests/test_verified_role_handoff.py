# SPDX-License-Identifier: MulanPSL-2.0
"""Prompt-level checks only. Tool integrity and final workflow receipts remain independent."""
from pathlib import Path
from types import SimpleNamespace
import json, tempfile, unittest, runpy, copy, hashlib
after=runpy.run_path(str(Path(__file__).resolve().parents[1]/'evals/cannbot/native_catalog.py'))['continue_after_parts']
h=lambda val:hashlib.sha256(val).hexdigest()


class Parts(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        d=Path(temp.name).resolve()
        items={'workflow/manifest.yaml':b'index','workflow/agent.part001.md':b'first','workflow/agent.part002.md':b'second'}
        refs=list(items)
        self.index=dict(session='run',documents={
            'manifest.yaml':dict(paths=refs[:1],sha256=h(b'index')),
            'agent.md':dict(paths=refs[1:],sha256=h(b'firstsecond'))},hashes={k:h(v)for k,v in items.items()})
        self.path=d/'role-index.json'
        self.path.write_bytes(json.dumps(self.index).encode())
        role=SimpleNamespace(index=lambda:copy.deepcopy(self.index),parts=items,home=str(d),client='codex',session='run')
        self.request=' 请先并行读取 workflow/manifest.yaml 和 workflow/agent.part001.md、workflow/agent.part002.md，执行其中适用的工作流。'
        self.description=' 角色文件已按原文分段。首轮并行读取全部列出的片段，按编号连续阅读，不得省略中间段。'
        self.prompt='Original.'+self.request+' Keep role data.'+self.description+' Verify before submitting.'
        self.flow=SimpleNamespace(d=d,client='codex',enabled=True,w='W01',role_docs=role,sid='run',
                                  read_paths=[str(d/key)for key in items],directive=self.prompt)
        self.record=dict(session='run',remaining_role_files=[])
        self.tail=' Immutable public task.'+self.description

    def test_drop_only_completed_startup(self):
        original=copy.deepcopy(self.record)
        text=after(self.flow,self.record,self.prompt+self.tail)
        self.assertEqual(self.record,original)
        self.assertNotIn('请先并行读取',text)
        self.assertEqual(text.count('首轮并行读取'),1)
        self.assertTrue(text.endswith(self.tail))
        self.assertIn('继续完成',text)
        self.assertIn('Keep role data.',text)
        self.assertIn('Verify before submitting.',text)
        self.assertEqual(self.flow.directive,self.prompt)

    def test_no_early_handoff(self):
        for extra in [dict(session='old'),dict(remaining_role_files=None),dict(remaining_role_files=['missing']),
                      dict(role_stage_only=True),dict(delivery_window=True),dict(receipt_only=True)]:
            self.assertEqual(after(self.flow,dict(self.record,**extra),self.prompt),self.prompt)

    def test_bad_part_and_reordered_names(self):
        self.flow.read_paths.reverse()
        self.assertEqual(after(self.flow,self.record,self.prompt),self.prompt)
        self.flow.read_paths.reverse()
        self.flow.role_docs.parts['workflow/agent.part002.md']=b'changed'
        self.assertEqual(after(self.flow,self.record,self.prompt),self.prompt)

    def test_foreign_or_disabled(self):
        for settings in [dict(client='claude'),dict(enabled=False),dict(sid='other'),dict(w='W03')]:
            flow=SimpleNamespace(**dict(vars(self.flow),**settings))
            self.assertEqual(after(flow,self.record,self.prompt),self.prompt)
        self.path.write_bytes(b'{}')
        self.assertEqual(after(self.flow,self.record,self.prompt),self.prompt)

    def test_do_not_rewrite_user_text(self):
        for value in [self.prompt+self.request,self.prompt.replace(self.description,''),self.prompt+self.description]:
            self.flow.directive=value
            self.assertEqual(after(self.flow,self.record,value+self.tail),value+self.tail)
        self.assertEqual(after(self.flow,self.record,'Different.'+self.tail),'Different.'+self.tail)


if __name__=='__main__':unittest.main()
