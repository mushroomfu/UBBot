# SPDX-License-Identifier: MulanPSL-2.0
"""Protect tool call, draft, session, actual receipt and output boundaries."""
from pathlib import Path
import copy,hashlib,json,runpy,sys,tempfile,unittest
where=Path(__file__).resolve().parents[1]/'evals/cannbot'
sys.path.insert(0,str(where))
import source_transport
ctx=runpy.run_path(str(where/'return_context.py'))
sys.path.pop(0)
def encode(data):
    return json.dumps(data,ensure_ascii=False,separators=(',',':')).encode()
def digest(data):return hashlib.sha256(data).hexdigest()

class Return(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name).resolve()/'codex'/'sample'/'attempt'
        self.proof=self.path/'preflight/123456789abc'
        self.proof.mkdir(parents=True)
        self.bind=dict(aid='attempt',rid='sample',session='session',start='2026-01-02',remaining=65000)
        self.proposal=dict(edits=[dict(path='demo.c',old='alpha',new='beta')],report='A test description with a valid input.')
        self.note=dict(ready=False,error='review',warnings=[dict(code='review',level='warning')],
                       review_patch='b'*64,check_id=self.proof.name,draft_sha256=digest(encode(self.proposal)))
        self.proof.joinpath('draft.txt').write_bytes(encode(self.proposal))
        self.proof.joinpath('report.json').write_bytes(encode(self.note))
        self.path.joinpath('receipt.json').write_bytes(encode(dict(client='codex',assessment='W01',execution_status='STARTED',
                                             session_id='session',attempt_id='attempt',run_id='sample')))
        self.path.joinpath('source-closed.json').write_bytes(encode(dict(session='session')))
        self.path.joinpath('wire-one.json').write_bytes(encode(dict(calls=['cid'],session='session',delivery_window=True,
                                             status=200,end='2026-01-01',controller_request='prior')))
        func=dict(name='native_delivery',arguments=encode(self.proposal).decode())
        self.packet=dict(model='deepseek-v4.1-flash',thinking=dict(type='enabled'),reasoning_effort='high',
             tools=[dict(type='function',function=dict(name='native_delivery',parameters=dict(required=['edits','report'])))],
             messages=[dict(role='system',content='One JSON receipt'),dict(role='user',content='Sample'),
                       dict(role='assistant',tool_calls=[dict(id='cid',type='function',function=func)],reasoning_content='x'*9600,content='proposal'),
                       dict(role='tool',tool_call_id='cid',content=encode(self.note).decode())])
    def final(self):
        self.packet.pop('tools')
        self.proof.joinpath('report.md').write_bytes(self.proposal['report'].encode())
        self.proof.joinpath('patches').mkdir()
        self.proof.joinpath('patches/01.patch').write_bytes(b'local test bytes')
        self.note=dict(self.note,ready=True,apply_ok=True,report_sha256=digest(self.proposal['report'].encode()),
                        ordered_sha256=[digest(b'local test bytes')])
        self.note.pop('warnings');self.note.pop('error')
        self.proof.joinpath('report.json').write_bytes(encode(self.note))
        self.packet['messages'][-1]['content']=encode(self.note).decode()
    def test_projection_only_on_verified_advisory(self):
        raw=encode(self.packet);smaller=ctx['bounded_review'](raw,self.path,self.bind)
        self.assertLess(len(smaller),len(raw))
        expected=copy.deepcopy(self.packet);expected['messages'][-2].pop('reasoning_content')
        self.assertEqual(json.loads(smaller),expected)
        self.assertEqual(self.bind['advisory_projection']['projection_sha256'],digest(smaller))
        self.assertEqual(self.bind['advisory_projection']['original_sha256'],digest(raw))
        self.assertFalse((self.path/'delivery.json').exists())
    def test_missing_or_inconsistent_bindings(self):
        for name,value in [('session','other'),('rid','other'),('aid','other'),('start','2025-12-01')]:
            b=dict(self.bind,**{name:value})
            self.assertTrue(ctx['bounded_review'](encode(self.packet),self.path,b)==encode(self.packet))
            self.assertNotIn('advisory_projection',b)
        for name,value in [('reasoning_effort','low'),('thinking',{}),('tools',[])]:
            raw=encode(dict(self.packet,**{name:value}))
            self.assertTrue(ctx['bounded_review'](raw,self.path,self.bind)==raw)
        self.path.joinpath('wire-duplicate.json').write_bytes(self.path.joinpath('wire-one.json').read_bytes())
        x=encode(self.packet);self.assertTrue(ctx['bounded_review'](x,self.path,self.bind)==x)
    def test_reject_changed_argument_answer_and_incomplete_output(self):
        for k,v in [('name','other'),('arguments','{}'),('arguments','{"x":0,"x":1}')]:
            other=copy.deepcopy(self.packet)
            other['messages'][-2]['tool_calls'][0]['function'][k]=v
            x=encode(other);self.assertTrue(ctx['bounded_review'](x,self.path,self.bind)==x)
        self.packet['messages'][-1]['content']='{}'
        x=encode(self.packet);self.assertTrue(ctx['bounded_review'](x,self.path,self.bind)==x)
    def test_json_mode_adds_no_identifier_or_content(self):
        self.final()
        shape=ctx['receipt_format'](encode(self.packet),self.path,self.bind)
        new=json.loads(shape)
        self.assertEqual(new.pop('response_format'),{'type':'json_object'})
        self.assertEqual(new,self.packet)
        self.assertEqual(self.bind['json_receipt_request']['projection_sha256'],digest(shape))
        self.assertFalse((self.path/'delivery.json').exists())
    def test_no_json_mode_for_unfinished_tampered_or_preconfigured_messages(self):
        raw=encode(self.packet)
        self.assertTrue(ctx['receipt_format'](raw,self.path,self.bind)==raw)
        self.final()
        for item in [dict(tools=[{}]),dict(model='other'),dict(reasoning_effort='low'),dict(response_format={'type':'text'})]:
            raw=encode(dict(self.packet,**item));self.assertTrue(ctx['receipt_format'](raw,self.path,self.bind)==raw)
        self.proof.joinpath('report.md').write_bytes(b'changed')
        raw=encode(self.packet);self.assertTrue(ctx['receipt_format'](raw,self.path,self.bind)==raw)
    def test_pending_and_successful_tool_returns_are_disjoint(self):
        self.final()
        raw=encode(self.packet)
        self.assertTrue(ctx['bounded_review'](raw,self.path,self.bind)==raw)
        self.assertNotIn('advisory_projection',self.bind)
        self.assertTrue(ctx['receipt_format'](raw,self.path,dict(self.bind,remaining=2048))==raw)
if __name__=='__main__':unittest.main()
