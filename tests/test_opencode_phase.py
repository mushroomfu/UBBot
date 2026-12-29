# SPDX-License-Identifier: MulanPSL-2.0
"""Independent role, digest, attachment and withdrawal evidence for OpenCode navigation."""
import copy,hashlib,json,runpy,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[1]/'evals/cannbot'
api=runpy.run_path(str(ROOT/'native_catalog.py'))
note=api['opencode_phase']
parse=api['_numbered_runs']
heading='Public text search, with original line numbers and explicit gaps. File coverage is partial.'
VIEW='\n'.join([heading,'FILE first.c',*[str(i)+' row '+str(i)for i in range(2,66)],'...',
                *[str(i)+' row '+str(i)for i in range(90,102)],'FILE second.c',
                *[str(i)+' separate namespace'for i in range(1,41)]])+'\n'
digest=lambda v:hashlib.sha256(v.encode()).hexdigest()


class Phase(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.full='## public topic\nFixture\n## source-map.txt\n'+VIEW
        self.flow=dict(w='W01',client='opencode',enabled=False,sid='current',d=self.root,inline=self.full)
        self.state=dict(session='current',controller_request='transition',delivery_window=False)
        self.index=dict(excerpt=digest(VIEW),sha256=digest(self.full))
        (self.root/'source-map.txt').write_bytes(VIEW.encode())
        (self.root/'packet.json').write_text(json.dumps(self.index),encoding='utf8')
        self.ctrl=self.root/'source-closed.json'
        self.stop=dict(session='current',reason='source_view no longer offered',request='transition')

    def trial(self,flow=None,env=None,**kw):
        f=SimpleNamespace(**dict(self.flow,**(flow or {})))
        e=dict(self.state,**(env or {}))
        before=copy.deepcopy((vars(f),e))
        opts=dict(calls=0,turns=0,attempted=False,waiting=False,checked=False)
        res=note(f,e,**dict(opts,**kw))
        self.assertEqual((vars(f),e),before)
        if res:
            self.assertNotRegex(res['text'],r'check_id|RUN-|TASK-|\.c\b|separate|row |\.patch|[{}]')
        return res

    def test_file_scoped_intervals(self):
        expected=dict(files=2,ranges=[[1,2,65],[2,1,40]],lines=116)
        self.assertEqual(parse(VIEW),expected)
        reply=self.trial()
        self.assertEqual(reply['overview'],expected)
        self.assertIn('source_view',reply['text'])
        self.assertIn('2–65',reply['text'])
        self.assertIn('1–40',reply['text'])
        self.assertEqual(reply['source'],digest(VIEW))

    def test_pending_or_repeated(self):
        self.assertFalse(self.trial(flow=dict(enabled=True),turns=1))
        for state in [dict(role_stage_only=True),dict(remaining_role_files=['x']),dict(receipt_only=True),
                      dict(session='other'),dict(delivery_window=True)]:
            self.assertFalse(self.trial(env=state))
        for opts in [dict(turns=1),dict(calls=1),dict(attempted=True),dict(checked=True),
                     dict(waiting=True),dict(calls=False),dict(turns=None)]:
            self.assertFalse(self.trial(**opts))
        for opt in [dict(w='other'),dict(client='dsh'),dict(enabled=0),dict(sid='')]:
            self.assertFalse(self.trial(flow=opt))

    def test_after_verified_roles(self):
        result=self.trial(flow=dict(enabled=True),env=dict(remaining_role_files=[]),turns=1)
        self.assertIn('工作流',result['text'])
        self.assertFalse(self.trial(flow=dict(enabled=True),env=dict(remaining_role_files=[])))

    def test_no_misleading_boundaries(self):
        for text in [VIEW.replace('...',''),VIEW.replace('2 row 2','0 row 2'),
                     VIEW.replace('second.c','../no'),VIEW.replace('second.c','first.c'),
                     VIEW.replace('FILE second.c','...'),VIEW+'\n...',VIEW+'x'*13000,
                     VIEW.replace('4 row 4','3 row 4'),VIEW.replace('5 row 5','8 row 5')]:
            self.assertFalse(parse(text))
        self.assertFalse(parse(VIEW.split('FILE second.c')[0]))

    def test_packet_binding(self):
        self.assertFalse(self.trial(flow=dict(inline=self.full+'x')))
        for key in self.index:
            (self.root/'packet.json').write_text(json.dumps(dict(self.index,**{key:'1'*64})),encoding='utf8')
            self.assertFalse(self.trial())
        (self.root/'packet.json').write_text(json.dumps(self.index),encoding='utf8')
        (self.root/'source-map.txt').write_bytes(VIEW.replace('row 2','other').encode())
        self.assertFalse(self.trial())

    def test_confirmed_withdrawal_only(self):
        opts=dict(env=dict(delivery_window=True),turns=2,calls=5)
        self.assertFalse(self.trial(**opts))
        for changes in [dict(request='foreign'),dict(reason='unknown'),dict(session='another')]:
            self.ctrl.write_text(json.dumps(dict(self.stop,**changes)),encoding='utf8')
            self.assertFalse(self.trial(**opts))
        self.ctrl.write_text(json.dumps(self.stop),encoding='utf8')
        phase=self.trial(**opts)
        self.assertEqual(phase['phase'],'handoff')
        self.assertEqual(phase['calls'],5)
        self.assertFalse(self.trial(**dict(opts,attempted=True)))
        self.assertFalse(self.trial(**dict(opts,calls=0)))
        self.assertNotIn('source_view',phase['text'])


if __name__=='__main__':unittest.main()
