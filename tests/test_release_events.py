# SPDX-License-Identifier: MulanPSL-2.0
"""Structured platform history, independent of acceptance and release status."""
from pathlib import Path
import json
import runpy
import tempfile
import unittest

check=runpy.run_path(str(Path(__file__).resolve().parents[1]/'evals/cannbot/delivery.py'))['missing_delivery_fields']

class Events(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.rows=[dict(step=1,commit='first',ci='fail',review='pending',required_gates_present=True,merged=False),
                   dict(step=2,commit='second',ci='pass',review='approved',required_gates_present=True,merged=True)]
        spec=dict(source_fork_branch='fork/a',target_upstream_branch='main',required_subsystem_prefix='abc:',
                  original_author_signoff='A B',required_build_configs=['arm'],platform_events=self.rows)
        (self.root/'task.md').write_text('请写本地 PR 预览。',encoding='utf8')
        (self.root/'environment.json').write_text(json.dumps(dict(delivery=spec)))
        self.intro='本地 PR 预览\nfork/a -> main\nabc: test\nA B\narm\nfirst second\n'

    def table(self,rows,keys=None):
        keys=keys or list(self.rows[0])
        return '\n'.join('| '+' | '.join(seq)+' |'for seq in
             [keys,[':---:']*len(keys)]+[[str(r[k]).lower()for k in keys]for r in rows])

    def test_event_order(self):
        for keys in (list(self.rows[0]),list(reversed(self.rows[0]))):
            report=self.intro+self.table(self.rows,keys)
            self.assertEqual(check(self.root,report),[])
            self.assertIn('local PR preview',check(self.root,report.replace('PR','PROD')))
            for alt in (self.rows[:1],self.rows[::-1],self.rows+self.rows[:1]):
                self.assertTrue(check(self.root,self.intro+self.table(alt,keys)))

    def test_independent_cells(self):
        original=self.intro+self.table(self.rows)
        for key,val in dict(step=3,commit="latest",ci="pass",review="approved",
                            required_gates_present=False,merged=True).items():
            changed=self.table([dict(self.rows[0],**{key:val}),self.rows[1]])
            for report in (self.intro+changed,original+'\n\n'+changed):
                self.assertIn('platform_events[0].'+key,check(self.root,report))

    def test_ambiguous_and_unrelated(self):
        self.assertIn('platform_events.header',check(self.root,self.intro+self.table(self.rows,list(self.rows[0])+['ci'])))
        self.assertFalse(check(self.root,self.intro+'| file | status |\n| --- | --- |\n| a | fail |'))

if __name__=='__main__':unittest.main()
