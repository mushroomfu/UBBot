# SPDX-License-Identifier: MulanPSL-2.0
"""Check the translated Gemini inventory line and byte-for-byte message preservation."""
from pathlib import Path
import hashlib, json, unittest, copy, runpy, sys, tempfile
from types import SimpleNamespace

here=Path(__file__).resolve().parent
kit=here.parent/'evals/cannbot'
if not (kit/'native_catalog.py').is_file():
    kit=here
api=runpy.run_path(str(kit/'native_catalog.py'))
tools=runpy.run_path(str(kit/'context_tools.py'))
digest=lambda s:hashlib.sha256(s.encode()).hexdigest()
encode=lambda obj:json.dumps(obj,ensure_ascii=False,separators=(',',':')).encode()


class Inventory(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.path='/v1beta/models/cannbot/deepseek-v4.1-flash:streamGenerateContent'
        root=Path(t.name).resolve()/'results/agy/run/attempt'
        root.mkdir(parents=True)
        self.flow=SimpleNamespace(w='W01',client='agy',enabled=False,sid='local',d=root)
        self.key='5'*12
        self.ctx=dict(session='local',where=root,aid='attempt',rid='run')
        self.host=str(root/'lab'/('review-'+self.key+'.json'))
        self.meta=dict(session='local',sent_effort='high',delivery_window=True,controller_request='a'*32,
                       path=self.path,start='03',source_projection=[dict(origin='b'*32,lookup=self.key,
                       payload_sha256=digest('{"rows":[]}'),call='turn')])
        self.bill=dict(session='local',aid='attempt',rid='run',client_request='a'*32)
        self.previous=dict(path=self.path,session='local',end='02',controller_request='b'*32,
                           raw_gateway_response_sha256='9'*64,status=200,delivery_window=False,calls=['turn'],
                           models=['cannbot/deepseek-v4.1-flash'],sent_effort='high',native_phase={'stage':'source'},
                           source_lookups=[self.key],missing_usage_frame=False)
        (root/'wire-1.json').write_bytes(encode(self.previous))
        (root/'source-closed.json').write_bytes(encode(dict(session='local',request='a'*32,reason='source_view no longer offered')))
        for name in ('lookups','tool-map'):
            (root/name).mkdir()
        (root/'lookups'/(self.key+'.json')).write_bytes(encode(dict(response=dict(rows=[]),request=dict(path='local'),view_sha256=digest('{"rows":[]}'))))
        (root/'tool-map'/(self.key+'.json')).write_bytes(encode(dict(arguments=dict(path='local'),name='source_view',host_file=self.host)))
        self.wrapper=dict(systemInstruction=dict(parts=[dict(text='Bound workspace')]),
                          tools=[dict(functionDeclarations=[dict(name='native_delivery')])])
        tools['_record_delivery_tools'](self.flow,self.wrapper,self.path,self.meta)
        tools['show_native_phase'](self.flow,self.wrapper,self.path,self.meta)
        system='\n\n'.join(item['text']for item in self.wrapper['systemInstruction']['parts'])
        self.note=self.wrapper['systemInstruction']['parts'][-1]['text']
        self.assertEqual(api['_INVENTORY'],self.note)
        self.body=dict(model='deepseek-v4.1-flash',reasoning_effort='high',
                       tools=[dict(type='function',function=dict(name='native_delivery',parameters=dict(required=['edits','report'])))],
                       messages=[dict(role='system',content=system),dict(role='user',content='Read workspace'),
                         dict(role='assistant',content=None,tool_calls=[dict(id='turn',type='function',function=dict(
                              name='read_file',arguments=encode(dict(Path=self.host)).decode()))]),
                         dict(role='tool',tool_call_id='turn',content='{"rows":[]}')])
        sys.path.insert(0,str(kit))
        self.addCleanup(sys.path.pop,0)
        self.auth=self.check()
        self.assertTrue(self.auth)

    def check(self,**changes):
        return api['closing_origin'](self.flow,self.ctx,dict(self.meta,**changes))

    def test_move_only_existing_note(self):
        changed,proof=api['closing_position'](encode(self.body),self.bill,self.auth)
        data=json.loads(changed)
        self.assertEqual(proof['notice'],digest(self.note))
        self.assertEqual(len(changed)-len(encode(self.body)),29)
        entry=data['messages'].pop()
        self.assertEqual(entry,dict(role='system',content=self.note))
        data['messages'][0]['content']+='\n'+entry['content']
        self.assertEqual(data,self.body)

    def test_prohibit_forged_provider_or_inventory(self):
        for delta in (dict(path=self.path+'x'),dict(model='unlisted'),dict(delivery_declarations=[]),
                      dict(delivery_inventory_shown=False),dict(delivery_declarations=['read_file','native_delivery']),
                      dict(sent_effort='medium'),dict(native_phase=dict(self.meta['native_phase'],before='f'*64)),
                      dict(native_phase=dict(self.meta['native_phase'],note_bytes=1))):
            self.assertIsNone(self.check(**delta))

    def test_prior_binding_requires_same_file_tool_and_key(self):
        p=self.flow.d/'tool-map'/(self.key+'.json')
        data=json.loads(p.read_bytes())
        for vals in (dict(host_file='missing'),dict(arguments=dict(other=True)),dict(name='other')):
            p.write_bytes(encode(dict(data,**vals)))
            self.assertIsNone(self.check())
        p.write_bytes(encode(data))
        for vals in (dict(path='other'),dict(source_lookups=['6'*12]),dict(delivery_window=True)):
            (self.flow.d/'wire-1.json').write_bytes(encode(dict(self.previous,**vals)))
            self.assertIsNone(self.check())

    def test_foreign_argument_or_action_does_not_shift(self):
        for delta in (dict(name='other'),dict(arguments='{}'),dict(arguments=encode(dict(Path='wrong')).decode()),
                      dict(arguments=encode(dict(Path=self.host,offset=4)).decode())):
            example=copy.deepcopy(self.body)
            example['messages'][-2]['tool_calls'][0]['function'].update(delta)
            self.assertIsNone(api['closing_position'](encode(example),self.bill,self.auth))

    def test_only_unique_existing_system_role(self):
        for value in ('user', 'developer','assistant'):
            example=copy.deepcopy(self.body)
            example['messages'][0]['role']=value
            self.assertIsNone(api['closing_position'](encode(example),self.bill,self.auth))
        for value in ('none','x\n'+self.note,self.note+'\n\n'+self.note):
            example=copy.deepcopy(self.body)
            example['messages'][0]['content']=value
            self.assertIsNone(api['closing_position'](encode(example),self.bill,self.auth))


if __name__=='__main__':
    unittest.main()
