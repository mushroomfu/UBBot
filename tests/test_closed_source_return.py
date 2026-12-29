# SPDX-License-Identifier: MulanPSL-2.0
"""Transport-only recovery checks after observed read refusals. No result is promoted."""
import unittest, json, runpy, copy, hashlib, sys, tempfile
from pathlib import Path
root=Path(__file__).resolve().parents[1]/'evals/cannbot'
api=runpy.run_path(str(root/'return_context.py'))
enc=lambda x:json.dumps(x,ensure_ascii=False,separators=(',',':')).encode()


def put(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(enc(value))
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ClosedRead(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0,str(root))
        self.addCleanup(sys.path.pop,0)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.b=Path(tmp.name).resolve()
        self.q=self.b/'results/claude/run/attempt'
        permit=dict(scope='W01',provider='cannbot',high=True,thinking=True,allowed_fallback=False,
                    requested='cannbot/deepseek-v4.1-flash')
        key='revisions/base/identity-authorization.json'
        put(self.b/'registration.json',dict(frozen={key:put(self.b/key,permit)}))
        put(self.q/'receipt.json',dict(session_id='current',client='claude',assessment='W01',execution_status='STARTED',
                                       attempt_id='attempt',run_id='run'))
        self.gate=dict(session='current',request='closed',reason='source_view no longer offered')
        put(self.q/'source-closed.json',self.gate)
        self.audit=dict(aid='attempt',rid='run',session='current',remaining=9000,start='03')
        self.key='a1b2c3d4e5f6'
        req={'path':'some/file.c','start':1,'count':2}
        self.note={'error':'source_view is closed for this delivery. No source was read. Rely only on previously verified evidence. Do not guess edits.'}
        self.view=dict(request=req,response=self.note,view_sha256=hashlib.sha256(enc(self.note)).hexdigest(),declined=True)
        self.loc=self.q/'lookups'/(self.key+'.json')
        put(self.loc,self.view)
        put(self.q/'tool-map'/(self.key+'.json'),dict(name='source_view',host_file='job/lab/review-'+self.key+'.json',arguments=req))
        self.wire=dict(session='current',controller_request='closed',path='/v1/messages',
                       model=permit['requested'],models=[permit['requested']],sent_effort='high',
                       status=200,delivery_window=True,end='02',missing_usage_frame=False,
                       tool_names=['native_delivery'],calls=['one'],source_lookups=[self.key],
                       response_tokens=[312,621],usage_raw=dict(input_tokens=312,output_tokens=621,
                       output_tokens_details={'thinking_tokens':490}))
        put(self.q/'wire-prev.json',self.wire)
        self.body=dict(model='deepseek-v4.1-flash',reasoning_effort='high',
            tools=[dict(type='function',function=dict(name='native_delivery',parameters=dict(required=['edits','report'])))],
            messages=[dict(role='user',content='Test only.'),dict(role='assistant',content='',
            reasoning_content='x'*1024,tool_calls=[dict(type='function',id='one',
            function=dict(name='source_view',arguments=enc(req).decode()))]),
            dict(role='tool',tool_call_id='one',content='1\t'+enc(self.note).decode())])

    def measure(self, ok, changes=None):
        original=copy.deepcopy(self.body)
        if changes:original.update(changes)
        record=copy.deepcopy(self.audit)
        raw=enc(original)
        new=api['bounded_review'](raw,self.q,record)
        if ok:
            self.assertLess(len(new),len(raw))
            proof=record['closed_read_projection']
            self.assertEqual(proof['prior_request'],'closed')
            self.assertEqual(proof['pairs'],[('one',self.key)])
            self.assertEqual(hashlib.sha256(new).hexdigest(),proof['projection_sha256'])
            self.assertNotIn('advisory_projection',record)
            self.assertEqual(proof['omitted_metadata_bytes'],1024)
            original['messages'][-2].pop('reasoning_content')
            original['thinking']={'type':'enabled'}
            self.assertEqual(json.loads(new),original)
        else:
            self.assertEqual(raw,new)
            self.assertEqual(self.audit,record)

    def test_bound_failure_keeps_all_visible_text(self):
        self.measure(True)
        self.measure(True,dict(thinking={'type':'enabled'}))

    def test_phase_or_draft_prevents_recovery(self):
        for delta in (dict(session='other'),dict(request='stale'),dict(reason='different')):
            put(self.q/'source-closed.json',dict(self.gate,**delta))
            self.measure(False)
        put(self.q/'source-closed.json',self.gate)
        (self.q/'preflight').mkdir()
        self.measure(False)

    def test_real_source_or_unrelated_call_is_not_eligible(self):
        for delta in (dict(declined=False),dict(response={'rows':['one']}),dict(request={}),dict(view_sha256='0'*64)):
            put(self.loc,dict(self.view,**delta))
            self.measure(False)
        put(self.loc,self.view)
        self.body['messages'][-2]['tool_calls'][0]['function']['name']='native_delivery'
        self.measure(False)

    def test_never_broaden_thinking_or_route(self):
        for change in (dict(reasoning_effort='low'),dict(model='fallback'),dict(thinking={'type':'disabled'}),
                       dict(tool_choice='none'),dict(enable_thinking=False),dict(tools=[])):
            self.measure(False,change)
        put(self.b/'registration.json',dict(frozen={}))
        self.measure(False)

    def test_turn_must_be_unique_and_settled(self):
        for delta in (dict(status=503),dict(calls=['one','one']),dict(source_lookups=[]),dict(receipt_only=True),
                      dict(models=['other']),dict(sent_effort='medium'),dict(missing_usage_frame=True),dict(end='04')):
            put(self.q/'wire-prev.json',dict(self.wire,**delta))
            self.measure(False)
        put(self.q/'wire-prev.json',self.wire)
        put(self.q/'wire-later.json',dict(self.wire,controller_request='later',calls=['other'],end='02.5'))
        self.measure(False)

    def test_no_rewriting_extra_text_or_output(self):
        self.body['messages'][-2]['content']='Already written.'
        self.measure(False)
        self.body['messages'][-2]['content']=''
        self.body['messages'][-1]['content']+=' unrelated'
        self.measure(False)


if __name__=='__main__':unittest.main()
