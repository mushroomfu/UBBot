# SPDX-License-Identifier: MulanPSL-2.0
"""The Claude and OpenCode reminders preserve role and selection boundaries."""
import json,unittest,runpy,copy
from types import SimpleNamespace
from pathlib import Path

kit=runpy.run_path(str(Path(__file__).with_name('test_opencode_phase.py')))
lib=kit['api']


class ClaudeNavigation(unittest.TestCase):
    def setUp(self):
        self.case=kit['Phase']()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.subject=SimpleNamespace(**dict(self.case.flow,client='claude'))
        self.meta=copy.deepcopy(self.case.state)
        self.opts=dict(calls=0,turns=0,attempted=False,waiting=False,checked=False)

    def test_only_the_shared_entry_accepts_claude(self):
        self.assertIsNone(lib['opencode_phase'](self.subject,self.meta,**self.opts))
        report=lib['source_phase'](self.subject,self.meta,**self.opts)
        self.assertEqual(report,self.case.trial())
        self.assertIn('source_view',report['text'])
        self.assertEqual(self.meta,self.case.state)

    def test_must_come_after_actual_roles(self):
        self.subject.enabled=True
        self.opts['turns']=1
        self.assertIsNone(lib['source_phase'](self.subject,self.meta,**self.opts))
        self.meta['remaining_role_files']=[]
        self.assertTrue(lib['source_phase'](self.subject,self.meta,**self.opts))
        for key in ('waiting','attempted','checked'):
            self.assertFalse(lib['source_phase'](self.subject,self.meta,**dict(self.opts,**{key:True})))
        self.assertFalse(lib['source_phase'](self.subject,self.meta,**dict(self.opts,calls=1)))

    def test_requires_a_real_first_transition(self):
        opts=dict(self.opts,calls=12,turns=3)
        record=dict(self.meta,delivery_window=True)
        self.assertFalse(lib['source_phase'](self.subject,record,**opts))
        self.case.ctrl.write_text(json.dumps(self.case.stop),encoding='utf8')
        step=lib['source_phase'](self.subject,record,**opts)
        self.assertEqual(step['phase'],'handoff')
        self.assertNotIn('source_view',step['text'])
        for delta in [dict(controller_request='later'),dict(session='foreign'),dict(remaining_role_files=['unread'])]:
            self.assertFalse(lib['source_phase'](self.subject,dict(record,**delta),**opts))

    def test_excludes_other_workflows_and_clients(self):
        for client in ('dsh','codex','zcode','agy','kimi'):
            self.assertFalse(lib['source_phase'](SimpleNamespace(**dict(vars(self.subject),client=client)),self.meta,**self.opts))
        self.subject.w='W05'
        self.assertFalse(lib['source_phase'](self.subject,self.meta,**self.opts))


if __name__=='__main__':unittest.main()
