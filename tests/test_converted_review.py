# SPDX-License-Identifier: MulanPSL-2.0
"""Protocol tests only. Nothing here is a grade, answer or authorization."""
from pathlib import Path
import runpy, sys, tempfile, copy, unittest, hashlib, json
root=Path(__file__).resolve().parents[1]/'evals/cannbot'
api=runpy.run_path(str(root/'return_context.py'))
digest=lambda data:hashlib.sha256(data).hexdigest()
encode=lambda v:json.dumps(v,separators=(',',':'),ensure_ascii=False).encode()


def save(file,value):
    file.parent.mkdir(parents=True,exist_ok=True)
    file.write_bytes(encode(value))
    return digest(file.read_bytes())


class Forwarding(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0,str(root))
        self.addCleanup(sys.path.pop,0)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.batch=Path(tmp.name).resolve()
        self.policy=dict(scope='W01',provider='cannbot',high=True,thinking=True,allowed_fallback=False,
                         requested='cannbot/deepseek-v4.1-flash')
        self.pin()

    def pin(self):
        k='revisions/base/identity-authorization.json'
        value=save(self.batch/k,self.policy)
        save(self.batch/'registration.json',dict(frozen={k:value}))

    def fixture(self,client='codex'):
        path=self.batch/'results'/client/'run'/'attempt'
        self.folder=path
        self.audit=dict(remaining=17000,session='s',rid='run',aid='attempt',start='02')
        save(path/'receipt.json',dict(client=client,assessment='W01',session_id='s',execution_status='STARTED',
                                       attempt_id='attempt',run_id='run'))
        save(path/'source-closed.json',dict(session='s'))
        key='9c05af8a57d0'
        draft=dict(edits=[dict(fixture=True)],report='fixture')
        file=path/'preflight'/key
        note=dict(check_id=key,ready=False,review_patch='a'*64,draft_sha256=save(file/'draft.txt',draft),
                  error='fixture check',warnings=[dict(code='fixture',level='warning')])
        save(file/'report.json',note)
        if client=='claude':
            op='native_delivery'
            save(path/'tool-map'/(key+'.json'),dict(name=op,arguments=draft,host_file='task/lab/review-'+key+'.json'))
            marker='1\t';url='/v1/messages';reason='thinking_tokens'
        else:
            op='mcp__workspace__native_delivery'
            marker='Wall time: 0.0901 seconds\nOutput:';url='/v1/responses';reason='reasoning_tokens'
        self.wire=dict(session='s',controller_request='prev',path=url,model='cannbot/deepseek-v4.1-flash',
                       models=['cannbot/deepseek-v4.1-flash'],sent_effort='high',delivery_window=True,
                       status=200,missing_usage_frame=False,end='01',calls=['local'],draft_checks=[key],
                       response_tokens=[129,160],usage_raw=dict(input_tokens=129,output_tokens=160,
                       output_tokens_details={reason:110}))
        save(path/'wire-prev.json',self.wire)
        self.payload=dict(model='deepseek-v4.1-flash',reasoning_effort='high',stream=True,
            tools=[dict(type='function',function=dict(name=op,parameters=dict(required=['edits','report'])))],
            messages=[dict(role='user',content='fixture only'),dict(role='assistant',content=None,
                reasoning_content='x'*2048,tool_calls=[dict(type='function',id='local',
                function=dict(name=op,arguments=encode(draft).decode()))]),
                dict(role='tool',tool_call_id='local',content=marker+encode(note).decode())])

    def verify(self,expected):
        request=copy.deepcopy(self.payload)
        before=encode(request)
        audit=copy.deepcopy(self.audit)
        result=api['bounded_review'](before,self.folder,audit)
        self.assertEqual(self.payload,request)
        if expected:
            spec=audit['advisory_projection']
            self.assertEqual(spec['explicit_thinking_restored'],'thinking' not in request)
            self.assertEqual(spec['original_sha256'],digest(before))
            self.assertEqual(spec['projection_sha256'],digest(result))
            self.assertLess(len(result),len(before))
            request['thinking']={'type':'enabled'}
            request['messages'][-2].pop('reasoning_content')
            self.assertEqual(json.loads(result),request)
        else:
            self.assertEqual(result,before)
            self.assertNotIn('advisory_projection',audit)

    def test_confirmed_native_protocols(self):
        for client in ('claude','codex'):
            self.fixture(client)
            self.verify(True)
            self.payload['thinking']={'type':'enabled'}
            self.verify(True)

    def test_adjacent_header_and_no_arbitrary_prefix(self):
        self.fixture()
        original=self.payload['messages'][-1]['content']
        self.payload['messages'][-1]['content']=original.replace('Output:', 'Output:\n')
        self.verify(True)
        for label in ('Output:note', 'Output:  ', 'Output:\n\n', 'Other:'):
            self.payload['messages'][-1]['content']=original.replace('Output:',label)
            self.verify(False)

    def test_no_policy_inference(self):
        self.fixture()
        saved=copy.deepcopy(self.policy)
        for key,v in [('scope','W02'),('provider','other'),('high',False),('thinking',False),
                      ('allowed_fallback',True),('requested','other')]:
            self.policy=dict(saved,**{key:v});self.pin();self.verify(False)
        self.policy=saved;self.pin()
        save(self.batch/'registration.json',dict(frozen={}))
        self.verify(False)

    def test_no_missing_evidence_or_wrong_protocol(self):
        for client in ('codex','claude'):
            self.fixture(client)
            for key,v in [('sent_effort','medium'),('status',400),('missing_usage_frame',True),
                    ('models',['unconfirmed']),('calls',['local','dup']),('response_tokens',[1,2]),
                    ('path','/unrelated'),('delivery_window',False),('session','other')]:
                save(self.folder/'wire-prev.json',dict(self.wire,**{key:v}));self.verify(False)
            detail=self.wire['usage_raw']['output_tokens_details']
            for value in [0,-4,True,200,None]:
                detail[next(iter(detail))]=value
                save(self.folder/'wire-prev.json',self.wire);self.verify(False)

    def test_do_not_override_low_effort_or_conflicting_options(self):
        for key,v in [('thinking',{'type':'disabled'}),('thinking',None),('reasoning_effort','low'),
                      ('reasoning',{'effort':'low'}),('enable_thinking',False),('thinking_budget',0)]:
            self.fixture();self.payload[key]=v;self.verify(False)

    def test_reject_empty_mismatched_or_unprofitable(self):
        self.fixture();self.payload['messages'][-1]['tool_call_id']='different';self.verify(False)
        self.fixture();self.payload['messages'][-2]['tool_calls'][0]['function']['arguments']='{}';self.verify(False)
        self.fixture();self.payload['messages'][-2]['reasoning_content']=' ';self.verify(False)
        self.fixture();self.audit['remaining']=100;self.verify(False)
        self.fixture();save(self.folder/'delivery.json',{});self.verify(False)


if __name__=='__main__':
    unittest.main()
