# SPDX-License-Identifier: MulanPSL-2.0
"""Validate the isolated transport hint. No answer is constructed or scored."""
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from copy import deepcopy
import unittest
import sys
import json
import hashlib
import runpy
root = Path(__file__).resolve().parents[1]/'evals/cannbot'
api = runpy.run_path(str(root/'context_tools.py'))
catalog = runpy.run_path(str(root/'native_catalog.py'))['catalog']
digest = lambda data: hashlib.sha256(data).hexdigest()


def save(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    raw = json.dumps(value,ensure_ascii=False).encode()
    path.write_bytes(raw)
    return digest(raw)


class ChatReceipt(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0,str(root))
        self.addCleanup(sys.path.pop,0)
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p=Path(tmp.name).resolve()/'zcode'/'run'/'attempt'
        self.path=p
        self.flow=SimpleNamespace(w='W01',sid='control',d=p,client='zcode')
        self.endpoint='/v1/chat/completions'
        key='12345acf789d'
        draft={'report':'fixture only','edits':[{'fixture':True}]}
        self.folder=folder=p/'preflight'/key
        filename='fixtures/lab/review-'+key+'.json'
        ticket=dict(check_id=key,ready=True,apply_ok=True,draft_sha256=save(folder/'draft.txt',draft),
                    report_sha256=save(folder/'report.md','local report'),
                    ordered_sha256=[save(folder/'patches/01.patch','local file')])
        save(folder/'report.json',ticket)
        save(p/'receipt.json',dict(client='zcode',assessment='W01',session_id='control',execution_status='STARTED',
            attempt_id='attempt',run_id='run'))
        save(p/'tool-map'/(key+'.json'),dict(name='native_delivery',arguments=draft,host_file=filename))
        self.cert=ticket
        self.previous=dict(calls=['source-id'],status=200,session='control',end='01',controller_request='earlier',draft_checks=[key])
        save(p/'wire-prev.json',self.previous)
        self.raw=dict(role='assistant',content=None,tool_calls=[
            dict(id='source-id',type='function',function=dict(name='Read',arguments=json.dumps(dict(file_path=filename))))])
        self.result=dict(role='tool',tool_call_id='source-id',content='1\t'+json.dumps(ticket))
        self.record=dict(session='control',receipt_only=True,case_remaining=50000,start='02',tools=deepcopy([self.raw,self.result]))
        self.before=dict(model='cannbot/deepseek-v4.1-flash',reasoning_effort='high',thinking={'type':'enabled'},
            messages=[dict(role='system',content='Require JSON format.'),dict(role='user',content='Fixture'),self.raw,self.result])

    def verify(self, expected, packet=None):
        msg=deepcopy(self.before if packet is None else packet)
        meta=deepcopy(self.record)
        ref=deepcopy(msg)
        if self.flow.w=='W01':
            api['restore'](ref,self.path)
        if self.flow.w=='W01' and meta.get('receipt_only'):
            api['short_ack'](ref,self.endpoint,self.path,deepcopy(meta))
        api['constrain'](self.flow,msg,self.endpoint,{},meta,meta['case_remaining'])
        self.assertEqual(bool(meta.get('bound_chat_receipt')),expected)
        self.assertEqual(msg,dict(ref,response_format=dict(type='json_object')) if expected else ref)
        if expected:
            self.assertTrue(catalog(json.dumps(msg).encode())['json_object'])
            self.assertEqual(meta['bound_chat_receipt']['messages'],
                digest(json.dumps(ref['messages'],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()))
            self.assertEqual(set(msg['response_format']),{'type'})
            self.assertFalse((self.path/'answer.txt').exists())

    def test_success_and_plain_notices_preserve_messages(self):
        self.verify(True)
        self.before['messages'].append(dict(role='user',content=[dict(type='text',text='Plain notice')]))
        self.verify(True)

    def test_followup_calls_are_not_ignored(self):
        self.before['messages'].append(dict(role='tool',tool_call_id='different',content='extra'))
        self.verify(False)
        self.before['messages'][-1]=dict(role='assistant',content='More work')
        self.verify(False)

    def test_do_not_overwrite_other_constraints(self):
        for key,z in [('tools',[]), ('functions',[]), ('response_format',{'type':'text'}), ('tool_choice','none'),
                      ('model','different'),('reasoning_effort','medium'),('thinking',{})]:
            with self.subTest(key=key):
                self.verify(False,dict(self.before,**{key:z}))
        self.record['case_remaining']=1500
        self.verify(False)

    def test_wrong_session_client_or_phase(self):
        for field,value in [('client','kimi'),('w','W04'),('sid','old')]:
            prior=getattr(self.flow,field)
            setattr(self.flow,field,value)
            self.verify(False)
            setattr(self.flow,field,prior)
        self.record['receipt_only']=False
        self.verify(False)

    def test_mismatched_return_or_file_blocks(self):
        for data in [dict(self.cert,ready=1),dict(self.cert,ready=False),dict(self.cert,check_id='12345acf7890')]:
            self.result['content']='1\t'+json.dumps(data)
            self.record['tools'][-1]=deepcopy(self.result)
            self.verify(False)
        self.result['content']='1\t'+json.dumps(self.cert)
        self.record['tools'][-1]=deepcopy(self.result)
        (self.folder/'report.md').write_bytes(b'not verified')
        self.verify(False)

    def test_no_rebinding_or_ambiguous_wire(self):
        for override in [dict(end='03'),dict(status=503),dict(session='old'),dict(error='unavailable'),
                         dict(calls=['source-id','second']),dict(draft_checks=[])]:
            save(self.path/'wire-prev.json',dict(self.previous,**override))
            self.verify(False)
        save(self.path/'wire-prev.json',self.previous)
        save(self.path/'wire-dup.json',self.previous)
        self.verify(False)

    def test_missing_structure_and_foreign_operations(self):
        data=self.before['messages'][0]
        data['content']='No fixed format.'
        self.verify(False)
        data['content']='Return JSON.'
        self.record['tools'][0]['tool_calls'][0]['function']['name']='unrelated'
        self.verify(False)

    def test_tampered_binding_and_corrupt_json_are_rejected(self):
        link=next((self.path/'tool-map').glob('*.json'))
        old=json.loads(link.read_bytes())
        save(link,dict(old,arguments=dict(forged=True)))
        self.verify(False)
        link.write_bytes(b'{"bad":')
        with self.assertRaises(ValueError):
            api['restore'](deepcopy(self.before),self.path)
        # Validation also fails independently of the restore step.
        before=deepcopy(self.before)
        meta=deepcopy(self.record)
        api['verified_chat_receipt'](self.flow,before,self.endpoint,meta)
        self.assertNotIn('bound_chat_receipt',meta)
        self.assertEqual(before,self.before)


if __name__=='__main__':
    unittest.main()
