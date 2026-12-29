# SPDX-License-Identifier: MulanPSL-2.0
"""Different transport layouts must preserve the exact same submitted tool history."""
import copy, hashlib, json, runpy, unittest
from pathlib import Path

home=Path(__file__).resolve().parent
kit=home.parent/'evals/cannbot'
if not (kit/'native_catalog.py').is_file():
    kit=home
api=runpy.run_path(str(kit/'native_catalog.py'))
shared=runpy.run_path(str(home/'test_joined_inventory.py'))
fixture=shared['fixture']
compact=shared['compact']
spaced=shared['spaced']


def prepare(style):
    data,source,receipt,*_=fixture('opencode')
    receipt.update(start='00',attempt='private-fixture')
    actual=data['messages']
    old=copy.deepcopy(actual[-2:])
    old[0]['tool_calls'][0]['id']='older'
    old[1]['tool_call_id']='older'
    actual[2:2]=old
    for item in actual:
        if item['role']=='assistant':
            item['reasoning_content']='x'
    if style=='all':
        return spaced(data),source,receipt
    inner=[compact(item) if (item['role']=='assistant' and item['tool_calls'][0]['id']==style)
           else spaced(item) for item in actual]
    original=spaced(data).replace(spaced(actual),b'['+b','.join(inner)+b']')
    return original,source,receipt


class OpaqueFrames(unittest.TestCase):
    def test_removal_restores_original_message_values(self):
        for style in ('abc','older','all'):
            raw,src,log=prepare(style)
            saved=copy.deepcopy(src)
            output,event=api['closing_position'](raw,log,src)
            self.assertEqual(src,saved)
            self.assertEqual(event['encoding'],'chat_passthrough')
            self.assertEqual(event['updated_bytes']-event['initial_bytes'],29)
            self.assertEqual(log['position_review'],dict(checked='bound',eligible=True))
            msg=json.loads(output)
            notice=msg['messages'].pop()
            self.assertEqual(notice['role'],'system')
            msg['messages'][0]['content']+='\n'+notice['content']
            self.assertEqual(json.loads(raw),msg)
            self.assertEqual(hashlib.sha256(raw).hexdigest(),event['initial_sha256'])

    def test_only_known_assistant_layouts(self):
        body,auth,meta=prepare('abc')
        for bad in (body.replace(b'": ',b'":\t',1),body.replace(b', ',b',  ',1),body+b' ',
                    body.replace(b'"content": ',b'"content" : ',1)):
            log=copy.deepcopy(meta)
            self.assertIsNone(api['closing_position'](bad,log,auth))
            self.assertEqual(log['position_review'],dict(checked='envelope',eligible=False))

    def test_nontext_or_unbound_reasoning_is_not_invented(self):
        body,source,audit=prepare('all')
        for sentinel in (None,False,True,0,{},[]):
            data=json.loads(body)
            for msg in data['messages']:
                if msg['role']=='assistant':msg['reasoning_content']=sentinel
            self.assertIsNone(api['closing_position'](spaced(data),audit,source))
        for msg in data['messages']:
            msg.pop('reasoning_content',None)
        self.assertIsNone(api['closing_position'](spaced(data),audit,source))

    def test_never_change_headers_calls_or_source_payloads(self):
        for style in ('abc','all'):
            raw,src,entry=prepare(style)
            for x,y in ((b'public_input',b'changed_block'),(b'source_view',b'other_tool'),(b'[]',b'[1]')):
                log=copy.deepcopy(entry)
                update=raw.replace(x,y)
                self.assertNotEqual(update,raw)
                self.assertIsNone(api['closing_position'](update,log,src))
                self.assertFalse(log['position_review']['eligible'])

    def test_log_cannot_identify_a_different_attempt(self):
        raw,src,entry=prepare('all')
        for delta in (dict(session='foreign'),dict(client_request='wrong'),dict(attempt=None)):
            other=dict(entry,**delta)
            api['closing_position'](raw,other,src)
            self.assertNotIn('position_review',other)
        other=dict(entry,position_review={'checked':'already'})
        api['closing_position'](raw,other,src)
        self.assertEqual(other['position_review'],{'checked':'already'})

    def test_diagnostic_contains_no_message_material(self):
        raw,src,log=prepare('all')
        self.assertIsNone(api['closing_position'](raw.replace(b'rows',b'changed'),log,src))
        self.assertEqual(log['position_review'],dict(checked='returns',eligible=False))


if __name__=='__main__':
    unittest.main()
