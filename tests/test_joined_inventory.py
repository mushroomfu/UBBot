# SPDX-License-Identifier: MulanPSL-2.0
"""The relay can compact individual messages or join system blocks. Never reinterpret other roles."""
import hashlib
import json
import runpy
import unittest
from pathlib import Path
from copy import deepcopy

kit = Path(__file__).resolve().parents[1] / 'evals/cannbot'
if not (kit / 'native_catalog.py').exists():
    kit = Path(__file__).resolve().parent
api = runpy.run_path(str(kit / 'native_catalog.py'))
shift = api['closing_position']
compact = lambda x: json.dumps(x,ensure_ascii=False,separators=(',',':')).encode()
spaced = lambda x: json.dumps(x,ensure_ascii=False).encode()
sha = lambda x: hashlib.sha256(x.encode()).hexdigest()


def fixture(client):
    ns = 'mcp__workspace__' if client=='codex' else ''
    note = '当前可调用的工具只有 native_delivery。早先的读取操作已经结束。材料足够时一次提交完整 edits 和 report。缺少关键材料时如实说明。'
    if client=='codex':
        note += ' 使用 mcp__workspace 中的原工具名。'
    prefix = '本题为一次隔离的本地交付。禁止执行命令、联网、委派和访问其他目录。'
    prefix += '\n<public_input>\nliteral characters & punctuation\n</public_input>\n'
    prior = 'Local system prefix' if client=='claude' else ''
    tail = '\n\nAdjacent developer block' if client=='codex' else ''
    content = prefix+'\n'+note
    phase = dict(before=sha(prefix),after=sha(content),note_bytes=len(note.encode()),stage='delivery',tools=['native_delivery'])
    authority = dict(aid='attempt',rid='run',session='session',request='a'*32,origin='b'*32,
                     client=client,payloads={'abc':sha('{"rows":[]}')},phase=phase)
    entry = dict(aid='attempt',rid='run',session='session',client_request='a'*32)
    op = dict(id='abc',type='function',function=dict(name=ns+'source_view',arguments='{"path":"unit"}'))
    packet = dict(model='deepseek-v4.1-flash',stream=True,reasoning_effort='high',thinking=dict(type='enabled'),
                  messages=[dict(role='system',content=prior+content+tail),dict(role='user',content='Original text'),
                            dict(role='assistant',tool_calls=[op]),dict(role='tool',tool_call_id='abc',content='{"rows":[]}')],
                  tools=[dict(type='function',function=dict(name=ns+'native_delivery',parameters=dict(required=['edits','report'])))])
    return packet,authority,entry,note,prior,prefix,tail


def direct(packet):
    # Independent construction from the transport's observed lexical forms.
    messages=packet['messages']
    items=[(compact(x)if x['role']=='assistant' else spaced(x)) for x in messages]
    body=spaced(packet)
    return body.replace(spaced(messages),b'['+b','.join(items)+b']',1)


class JoinedInventory(unittest.TestCase):
    def roundtrip(self, client, encode):
        packet,auth,entry,note,prior,head,tail=fixture(client)
        original=encode(packet)
        raw,info=shift(original,entry,auth)
        self.assertEqual(info['initial_bytes']+29,len(raw))
        self.assertEqual(info['notice'],sha(note))
        self.assertEqual(info['before'],sha(head+'\n'+note))
        self.assertEqual(info['prefix'],sha(head))
        self.assertEqual(info['left'],len(prior))
        self.assertEqual(info['right'],len(tail))
        data=json.loads(raw)
        self.assertEqual(data['messages'].pop(),dict(role='system',content=note))
        text=data['messages'][0]['content']
        self.assertEqual(text,prior+head+tail)
        self.assertEqual(info['reduced'],sha(text))
        self.assertEqual(info['joined'],sha(packet['messages'][0]['content']))
        data['messages'][0]['content']=prior+head+'\n'+note+tail
        self.assertEqual(data,packet)
        self.assertEqual(encode(data),original)
        return info

    def test_chat_lexical_forms_on_four_clients(self):
        for client in ('dsh','kimi','opencode','zcode'):
            self.assertEqual(self.roundtrip(client,direct)['encoding'],'chat_passthrough')
            self.assertEqual(self.roundtrip(client,compact)['encoding'],'compact')

    def test_prefix_before_local_block_is_not_rewritten(self):
        self.roundtrip('claude',compact)
        self.roundtrip('claude',lambda x:api['_escape_transport'](compact(x)))

    def test_adjacent_developer_contents_stay_in_place(self):
        self.roundtrip('codex',compact)
        self.roundtrip('codex',lambda x:api['_escape_transport'](compact(x)))

    def test_prefix_or_suffix_on_another_client_is_rejected(self):
        for client in ('dsh','opencode','zcode','kimi'):
            packet,grant,entry,*_=fixture(client)
            for suffix in (True,False):
                clone=deepcopy(packet)
                text=clone['messages'][0]['content']
                clone['messages'][0]['content']=text+'\n\nextra'if suffix else 'extra'+text
                self.assertIsNone(shift(direct(clone),entry,grant))

    def test_no_unbound_duplicate_or_changed_actor_block(self):
        for client in ('codex','claude'):
            packet,grant,entry,note,prior,head,tail=fixture(client)
            for original in (prior+head+note+tail,prior+head+'\n'+note+note+tail,prior+head+'X\n'+note+tail,
                             prior+head+'\n'+note+'a',head+prior+head+'\n'+note+tail):
                clone=deepcopy(packet)
                clone['messages'][0]['content']=original
                self.assertIsNone(shift(compact(clone),entry,grant))
            for role in ('assistant','developer','user'):
                other=deepcopy(packet)
                other['messages'][0]['role']=role
                self.assertIsNone(shift(compact(other),entry,grant))

    def test_only_observed_outer_framing(self):
        packet,grant,entry,*_=fixture('dsh')
        body=direct(packet)
        for sample in (body+b'\n',b' '+body,body.replace(b'": ',b'":',1),
                       body.replace(b'Original',b'\\u004friginal'),spaced(packet)):
            self.assertIsNone(shift(sample,entry,grant))
        packet,grant,entry,*_=fixture('codex')
        self.assertIsNone(shift(direct(packet),entry,grant))

    def test_no_changed_payload_or_tool_access(self):
        for client in ('claude','codex','dsh'):
            packet,grant,entry,*_=fixture(client)
            for variant in ('role','id','response','access','hash','timing','choice'):
                candidate=deepcopy(packet)
                check=deepcopy(grant)
                if variant=='role':candidate['messages'][-1]['role']='user'
                if variant=='id':candidate['messages'][-1]['tool_call_id']='other'
                if variant=='response':candidate['messages'][-1]['content']='{}'
                if variant=='access':candidate['tools'].append(dict(type='function',function=dict(name='read_file')))
                if variant=='hash':check['phase']['before']='0'*64
                if variant=='timing':check['request']='9'*32
                if variant=='choice':candidate['tool_choice']='required'
                self.assertIsNone(shift(compact(candidate),entry,check))


if __name__=='__main__':
    unittest.main()
