# SPDX-License-Identifier: MulanPSL-2.0
from copy import deepcopy
import hashlib
from pathlib import Path
import unittest,runpy
from types import SimpleNamespace
api=runpy.run_path(str(Path(__file__).parents[1]/'evals/cannbot/context_tools.py'))
show=api['show_native_phase']
def packet(client, names):
    hist=[dict(role='user',content='private working data')]
    fns=[dict(name=n)for n in names]
    if client=='claude':
        return '/v1/messages',dict(messages=hist,system=[dict(type='text',text='phase')],tools=fns)
    if client=='codex':
        return '/v1/responses',dict(input=hist,instructions='phase',tools=[dict(name='mcp__workspace',tools=fns)])
    if client=='agy':
        return '/v1/models/test:streamGenerateContent',dict(contents=hist,systemInstruction=dict(parts=[dict(text='phase')]),tools=[dict(functionDeclarations=fns)])
    return '/v1/chat/completions',dict(messages=[dict(role='system',content='phase'),*hist],
                                    tools=[dict(type='function',function=t) for t in fns])

class PhaseInventory(unittest.TestCase):
    clients=('dsh','opencode','kimi','zcode','claude','codex','agy')
    def test_verified_stages(self):
        for client in self.clients:
            for closed in [False,True]:
                for enabled in [True,False]:
                    with self.subTest(client=client,closed=closed,enabled=enabled):
                        ops=['native_delivery']+([] if closed else ['source_view'])
                        flow=SimpleNamespace(w='W01',client=client,enabled=enabled,d=Path(__file__).parent)
                        path,p=packet(client,ops)
                        old=deepcopy(p);p0,k=api['_system_slot'](old,path)
                        rec=dict(delivery_window=closed)
                        if enabled:rec['remaining_role_files']=[]
                        api['constrain'](flow,p,path,None,rec,200000)
                        self.assertEqual(rec['native_phase']['tools'], sorted(ops))
                        p1,field=api['_system_slot'](p,path)
                        self.assertEqual(field,k)
                        if client=='agy' and closed:
                            self.assertIn('native_delivery',p1[k])
                            self.assertEqual(p['systemInstruction']['parts'][:-1],old['systemInstruction']['parts'])
                        else:
                            self.assertTrue(p1[k].startswith(p0[k]))
                        self.assertEqual('source_view' in p1[k],not closed)
                        memo=deepcopy(p)
                        show(flow,p,path,rec)
                        self.assertEqual(p,memo)
                        if client=='agy' and closed:p['systemInstruction']['parts'].pop()
                        else:p1[k]=p0[k]
                        self.assertEqual(p,old)
    def test_ambiguous_or_inactive(self):
        for client in self.clients:
            flow=SimpleNamespace(w='W01',enabled=True)
            for ops,meta in [
                ([],{}),(['native_delivery'],dict(delivery_window=False)),
                (['native_delivery','source_view'],dict(delivery_window=True)),
                (['source_view','native_delivery','native_delivery'],{}),
                (['native_delivery','source_view'],dict(receipt_only=True)),
                (['native_delivery','source_view'],dict(remaining_role_files=['workflow/a.md'])),
                (['native_delivery','source_view'],dict(remaining_role_files=None)),
                (['native_delivery','source_view'],dict(delivery_window=None))]:
                path,p=packet(client,ops)
                old=deepcopy(p);rec=dict(delivery_window=False,remaining_role_files=[]);rec.update(meta)
                before=deepcopy(rec);show(flow,p,path,rec)
                self.assertEqual(rec,before);self.assertEqual(p,old)
    def test_namespace_and_roles(self):
        flow=SimpleNamespace(w='W01',enabled=True)
        rec=dict(delivery_window=True,remaining_role_files=[])
        path,p=packet('codex',['native_delivery']);p['tools'][0]['name']='alternate'
        show(flow,p,path,rec)
        self.assertNotIn('native_phase',rec)
        path,p=packet('opencode',['native_delivery'])
        p['messages']=p['messages'][1:]
        show(flow,p,path,rec)
        self.assertNotIn('native_phase',rec)
        path,p=packet('claude',['native_delivery'])
        for w in ('W02','W03','W04','W05'):
            show(SimpleNamespace(w=w),p,path,rec)
            self.assertNotIn('native_phase',rec)

if __name__=='__main__':unittest.main()
