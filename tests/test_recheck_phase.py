# SPDX-License-Identifier: MulanPSL-2.0
"""Only allow W03 draft transition after exact file and receipt proof."""
import copy,hashlib,json,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
TOOLS=Path(__file__).resolve().parents[1]/'evals/cannbot'
sys.path.insert(0,str(TOOLS))
try:
    from recheck_phase import finish_recheck_reads
    import packet_read,receipt_reads
finally:
    sys.path.pop(0)
class DraftHandoff(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        d=Path(tmp.name);job=d/'task';src=d/'original'
        self.flow=SimpleNamespace(client='dsh',sid='current',w='W03',job=job,src=src,d=d)
        key='fixture/revisions/v2/unit.c'
        self.files={'task.md':'check source','environment.json':'{}','fixture/existing_findings.json':json.dumps(
            dict(prior_author_session_id='previous',current_target_version='v2')),
            'fixture/revisions/v1/unit.c':'int n = 1;',key:'int n = 2;'}
        self.receipt=dict(recheck_session_id='current',bound_opaque_id='task',excluded_author_session_id='previous',
            target_version='v2',v2_tree_sha256='a'*64,read_v2_files_sha256={'unit.c':hashlib.sha256(self.files[key].encode()).hexdigest()},
            session_challenge='challenge',runner_binding_sha256='b'*64)
        self.files['session_receipt.json']=json.dumps(self.receipt)
        for name in ('witness.json','delivered-receipt.json'):(d/name).write_bytes(self.files['session_receipt.json'].encode())
        entries=[];ids=[]
        for k,(name,s)in enumerate(self.files.items()):
            for root in (job,src):
                if root==src and name=='session_receipt.json':continue
                f=root/name;f.parent.mkdir(exist_ok=True,parents=True);f.write_bytes(s.encode())
            key='read-'+str(k);ids.append(key)
            call=dict(id=key,type='function',function=dict(name='read',arguments=json.dumps(dict(file_path=name))))
            val='<path>'+job.as_posix()+'/'+name+'</path>\n<type>file</type>\n<content>\n1: '+s+'\n\n(End of file - total 1 lines)\n</content>'
            entries.extend([dict(role='assistant',tool_calls=[call]),dict(role='tool',content=val,tool_call_id=key)])
        for i,group in enumerate((ids[:-1],ids[-1:])):
            wire=dict(session='current',status=200,end='2026-11-10T10:00:0'+str(i)+'Z',controller_request='test-'+str(i),
                      message_ids=['r'+str(i)],calls=group,raw_gateway_response_sha256='b'*64)
            (d/('wire-'+str(i)+'.json')).write_text(json.dumps(wire),encoding='utf8')
        self.rec=dict(session='current',remaining_role_files=[],start='2026-11-10T10:00:02Z',tools=entries,
                      pending_choice='required',draft_required_after_receipt=True)
        tools=[dict(type='function',function=dict(name='read')),dict(type='function',function=dict(name='ubbot_preflight',parameters=dict(required=['draft_json'])))]
        self.req=dict(messages=copy.deepcopy(entries),tools=tools,tool_choice='required')
    def test_transition(self):
        before=copy.deepcopy(self.req)
        finish_recheck_reads(self.flow,self.req,'/v1/chat/completions',self.rec)
        self.assertEqual(self.req,dict(before,tools=before['tools'][1:]))
        self.assertEqual(set(self.rec['recheck_reads_complete']),set(self.files))
        self.assertEqual(self.rec['tools'],before['messages'])
    def test_unverified(self):
        for bad in [dict(session='other'),dict(remaining_role_files=['a']),dict(draft_reviewed='prior'),
                      dict(public_contract_retry=True),dict(start='2026-11-10T10:00:00Z')]:
            req=copy.deepcopy(self.req);rec=dict(self.rec,**bad)
            finish_recheck_reads(self.flow,req,'/v1/chat/completions',rec);self.assertEqual(req,self.req)
        for key in ('task.md','environment.json','session_receipt.json','fixture/revisions/v1/unit.c','fixture/revisions/v2/unit.c'):
            f=self.flow.job/key;s=f.read_bytes();f.write_bytes(s+b'X')
            req=copy.deepcopy(self.req)
            finish_recheck_reads(self.flow,req,'/v1/chat/completions',self.rec)
            self.assertEqual(req,self.req);f.write_bytes(s)
    def test_partial_and_supplement(self):
        for m in range(len(self.rec['tools'])):
            rec=copy.deepcopy(self.rec);del rec['tools'][m]
            req=copy.deepcopy(self.req);req['messages']=copy.deepcopy(rec['tools'])
            old=copy.deepcopy(req)
            finish_recheck_reads(self.flow,req,'/v1/chat/completions',rec)
            self.assertEqual(req,old)
        req=copy.deepcopy(self.req);req['tool_choice']='auto';before=copy.deepcopy(req)
        finish_recheck_reads(self.flow,req,'/v1/chat/completions',self.rec)
        self.assertEqual(req,before)
        f=self.flow.d/'preflight/a/report.json';f.parent.mkdir(parents=True);f.write_text('{}')
        req=copy.deepcopy(self.req);finish_recheck_reads(self.flow,req,'/v1/chat/completions',self.rec)
        self.assertEqual(req,self.req)
if __name__=='__main__':unittest.main()
