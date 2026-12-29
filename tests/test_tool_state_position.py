# SPDX-License-Identifier: MulanPSL-2.0
"""Inventory placement on a verified first transition must preserve real history."""
import copy
import hashlib
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from types import SimpleNamespace


kit = Path(__file__).resolve().parents[1] / 'evals/cannbot'
if not (kit / 'native_catalog.py').is_file():
    kit = Path(__file__).resolve().parent
api = runpy.run_path(str(kit / 'native_catalog.py'))
context = runpy.run_path(str(kit / 'context_tools.py'))


def enc(x):
    return json.dumps(x, ensure_ascii=False, separators=(',', ':')).encode()


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


class EndOfRead(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve() / 'results/dsh/job/attempt'
        root.mkdir(parents=True)
        (root / 'lookups').mkdir()
        self.folder = root
        self.session = 'local'
        self.request = '1' * 32
        self.origin = '2' * 32
        self.marker = dict(request=self.request, reason='source_view no longer offered', session=self.session)
        (root / 'source-closed.json').write_bytes(enc(self.marker))
        self.flow = SimpleNamespace(client='dsh', w='W01', enabled=True, sid=self.session, d=root)
        self.ctx = dict(aid='attempt', rid='job', session=self.session, where=root)
        self.proof = dict(aid='attempt', rid='job', session=self.session, client_request=self.request)
        self.lookups = []
        self.payloads = {}
        self.keys = ['3'*12, '4'*12]
        for token, key in zip(('call_a', 'call_b'), self.keys):
            data = enc(dict(rows=[key], calls_so_far=2)).decode()
            self.payloads[token] = data
            item = dict(response={'rows':[key]}, view_sha256=digest(data))
            (root / 'lookups' / (key+'.json')).write_bytes(enc(item))
            self.lookups.append(dict(origin=self.origin, call=token, payload_sha256=digest(data), lookup=key))
        self.prior = dict(controller_request=self.origin, session=self.session, end='01', status=200, sent_effort='high',
                          missing_usage_frame=False, delivery_window=False, native_phase={'stage':'source'},
                          models=['cannbot/deepseek-v4.1-flash'], raw_gateway_response_sha256='5'*64, calls=list(self.payloads))
        (root / 'wire-1.json').write_bytes(enc(self.prior))
        self.meta = dict(delivery_window=True, controller_request=self.request, session=self.session, start='02',
                         source_projection=self.lookups, remaining_role_files=[], sent_effort='high',
                         model='cannbot/deepseek-v4.1-flash')
        messages = [dict(role='system',content='Initial instructions'),dict(role='user',content='Local fixture')]
        tools = [dict(id=token,type='function',function=dict(name='source_view',arguments='{}')) for token in self.payloads]
        messages.append(dict(role='assistant',content=None,tool_calls=tools))
        messages.extend(dict(role='tool',tool_call_id=token,content=payload) for token,payload in self.payloads.items())
        self.body = dict(model='deepseek-v4.1-flash',reasoning_effort='high',thinking=dict(type='enabled'),
                         tools=[dict(type='function',function=dict(name='native_delivery',parameters=dict(required=['edits','report'])))],
                         messages=messages)
        context['show_native_phase'](self.flow,self.body,'/v1/chat/completions',self.meta)
        sys.path.insert(0,str(kit))
        self.addCleanup(sys.path.pop,0)
        self.auth = self.bind()
        self.assertIsNotNone(self.auth)

    def bind(self, **changes):
        return api['closing_origin'](self.flow, self.ctx, dict(self.meta, **changes))

    def check(self, packet=None, proof=None, auth=None):
        return api['closing_position'](enc(packet or self.body), proof or self.proof, auth or self.auth)

    def test_local_note_only_after_a_verified_pair(self):
        original = copy.deepcopy(self.body)
        result, entry = self.check()
        obj = json.loads(result)
        notice = obj['messages'].pop()
        self.assertEqual(notice['role'], 'system')
        self.assertEqual(digest(notice['content']),entry['notice'])
        self.assertEqual(obj['messages'][0]['content'],'Initial instructions')
        obj['messages'][0]['content'] += '\n' + notice['content']
        self.assertEqual(obj,original)
        self.assertEqual(self.body,original)
        self.assertEqual(entry['count'],2)
        self.assertEqual(len(result)-len(enc(original))+96,125)
        self.assertIsNone(self.check(packet=json.loads(result)))
        self.assertIsNone(self.check(proof=dict(self.proof,closing_position=entry)))

    def test_original_user_content_and_peer_calls_stay_intact(self):
        messages=self.body['messages']
        messages[1]['content']+=' 当前可调用的工具只有 native_delivery。'
        messages[2]['reasoning_content']='fixture'
        messages[-1],messages[-2]=messages[-2],messages[-1]
        result,_=self.check()
        self.assertEqual(json.loads(result)['messages'][1:-1],messages[1:])

    def test_marker_must_bind_first_closing_request(self):
        p=self.folder/'source-closed.json'
        for changes in (dict(session='elsewhere'),dict(request=self.origin),dict(reason='manual')):
            p.write_bytes(enc(dict(self.marker,**changes)))
            self.assertIsNone(self.bind())
        p.write_bytes(b'{"request":"other",'+enc(self.marker)[1:])
        self.assertIsNone(self.bind())
        p.unlink()
        self.assertIsNone(self.bind())

    def test_wrong_record_or_caller(self):
        for changes in (dict(controller_request=self.origin),dict(session='other'),dict(sent_effort='medium'),
                        dict(model='other'),dict(remaining_role_files=['remaining']),dict(remaining_role_files=None),
                        dict(bounded_last_window=True),dict(receipt_only=True),dict(role_stage_only=True),
                        dict(delivery_window=False),dict(native_phase={}),dict(source_projection=self.lookups[1:])):
            self.assertIsNone(self.bind(**changes))
        for flag in ('W02','W03','W04','W05'):
            self.flow.w=flag
            self.assertIsNone(self.bind())
        self.flow.w='W01'
        for label in ('session','aid','rid','client_request'):
            self.assertIsNone(self.check(proof=dict(self.proof,**{label:'other'})))

    def test_prior_operation_must_be_real_and_unique(self):
        p=self.folder/'wire-1.json'
        for changes in (dict(end='03'),dict(status=400),dict(error='refusal'),dict(sent_effort='low'),dict(calls=['call_a']*2),
                        dict(native_phase={'stage':'delivery'}),dict(missing_usage_frame=True),dict(delivery_window=True),
                        dict(draft_checks=['prior']),dict(remaining_role_files=['pending'],role_stage_only=True),
                        dict(controller_request=self.request),dict(models=['other']),dict(raw_gateway_response_sha256='bad')):
            p.write_bytes(enc(dict(self.prior,**changes)))
            self.assertIsNone(self.bind())
        p.write_bytes(enc(self.prior))
        (self.folder/'wire-0.json').write_bytes(enc(dict(self.prior,end='00')))
        self.assertIsNone(self.bind())

    def test_stop_on_denied_mismatched_or_missing_receipt(self):
        p=self.folder/'lookups'/(self.keys[1]+'.json')
        old=json.loads(p.read_bytes())
        for changes in (dict(declined=True),dict(response={'error':'declined'}),dict(view_sha256='0'*64)):
            p.write_bytes(enc(dict(old,**changes)))
            self.assertIsNone(self.bind())
        p.unlink()
        self.assertIsNone(self.bind())

    def test_drafts_and_terminal_receipts_are_excluded(self):
        (self.folder/'preflight').mkdir()
        self.assertIsNone(self.bind())
        (self.folder/'preflight').rmdir()
        (self.folder/'delivery.json').write_bytes(b'{}')
        self.assertIsNone(self.bind())

    def test_mismatched_echo_or_partial_result(self):
        for field,value in [('role','user'),('tool_call_id','unknown'),('content','other'),('tool_calls',[{}])]:
            packet=copy.deepcopy(self.body)
            packet['messages'][-1][field]=value
            self.assertIsNone(self.check(packet))
        for mutation in ('prior','argument','missing','duplicate','newer'):
            packet=copy.deepcopy(self.body);msgs=packet['messages']
            if mutation=='prior':msgs[0]['content']='other'
            if mutation=='argument':msgs[2]['tool_calls'][0]['function']['name']='other'
            if mutation=='missing':msgs.pop()
            if mutation=='duplicate':msgs.insert(2,copy.deepcopy(msgs[-1]))
            if mutation=='newer':msgs.append(dict(role='user',content='new request'))
            self.assertIsNone(self.check(packet))

    def test_no_inferred_access_or_choice(self):
        for changes in (dict(thinking={'type':'disabled'}),dict(reasoning_effort='low'),dict(model='other'),
                        dict(tool_choice='required'),dict(tools=[]),dict(tools=self.body['tools']*2)):
            self.assertIsNone(self.check(packet=dict(self.body,**changes)))
        packet=copy.deepcopy(self.body)
        del packet['thinking']
        self.assertIsNone(self.check(packet))
        packet=copy.deepcopy(self.body)
        packet['tools'][0]['function']['parameters']['required']=['edits']
        self.assertIsNone(self.check(packet))
        self.assertIsNone(api['closing_position'](b'{"model":"x",'+enc(self.body)[1:],self.proof,self.auth))

    def test_round_trip_escaped_input_preserves_exact_bytes(self):
        text=' <visible> & name "quoted" \u2028 tag \u2029 \\u003c '
        self.body['messages'][1]['content']=text
        raw=enc(self.body)
        html=api['_escape_transport'](raw)
        self.assertNotEqual(raw,html)
        self.assertEqual(json.loads(raw),json.loads(html))
        self.assertIn(b'\\u003cvisible\\u003e \\u0026 name',html)
        self.assertIn(b'\\u2028 tag \\u2029',html)
        for original,mode in ((raw,'compact'),(html,'html_safe')):
            result,proof=api['closing_position'](original,self.proof,self.auth)
            self.assertEqual(proof['encoding'],mode)
            self.assertEqual(len(result),len(original)+29)
            self.assertEqual(json.loads(result)['messages'][1]['content'],text)
            self.assertEqual(proof['initial_sha256'],hashlib.sha256(original).hexdigest())
            self.assertEqual(proof['updated_sha256'],hashlib.sha256(result).hexdigest())

    def test_noncanonical_or_partial_transport_never_reencoded(self):
        self.body['messages'][1]['content']='<test> & now'
        data=enc(self.body)
        for sample in (data.replace(b'<',b'\\u003c'),data.replace(b'test',b'\\u0074est'),
                       data.replace(b'":',b'" :',1),data+b'\n',data.replace(b'"model":',b'"model":"bad","model":',1)):
            self.assertIsNone(api['closing_position'](sample,self.proof,self.auth))


if __name__=='__main__':
    unittest.main()
