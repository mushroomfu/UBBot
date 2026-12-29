# SPDX-License-Identifier: MulanPSL-2.0
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import runpy
import unittest

constrain = runpy.run_path(str(Path(__file__).parents[1]/'evals/cannbot/context_tools.py'))['constrain']


class DeliveryWindow(unittest.TestCase):
    def setUp(self):
        self.flow = SimpleNamespace(w='W01', client='agy', d=Path(__file__).parent)
        self.packet = dict(
            contents=[{'role':'model','parts':[{'functionCall':{'name':'read_file','id':'c1'}}]},
                      {'parts':[{'functionResponse':{'name':'read_file','id':'c1','response':{'output':'real text'}}}]}],
            systemInstruction={'parts':[{'text':'original'}]},
            tools=[{'functionDeclarations':[dict(name='native_delivery', parameters={'type':'object'})]}])
        self.rec = dict(delivery_window=True, pending_choice='ANY')

    def send(self, packet, rec):
        constrain(self.flow, packet, '/v1beta/models/fixture:streamGenerateContent', None, rec, 64000)

    def test_terminal_declarations(self):
        for decl, system in [('functionDeclarations','systemInstruction'), ('function_declarations','system_instruction')]:
            packet = deepcopy(self.packet)
            packet['tools'][0][decl] = packet['tools'][0].pop('functionDeclarations')
            packet[system] = packet.pop('systemInstruction')
            rec = deepcopy(self.rec)
            prior = deepcopy(packet)
            self.send(packet,rec)
            self.send(packet,rec)
            self.assertEqual(rec['earlier_pending_choice'],'ANY')
            self.assertNotIn('pending_choice',rec)
            self.assertEqual(rec['delivery_choice'],'unset')
            self.assertEqual(rec['delivery_declarations'],['native_delivery'])
            self.assertTrue(rec['delivery_inventory_shown'])
            self.assertIn('native_delivery',packet[system]['parts'].pop()['text'])
            self.assertEqual(packet, prior)

    def test_unverified_or_nonexclusive_tools(self):
        cases = [dict(tools=[]), dict(toolConfig={'functionCallingConfig':{'mode':'ANY'}}),
                 dict(tool_config={}),dict(systemInstruction=None), dict(system_instruction={}),
                 dict(tools=[{'functionDeclarations':[{'name':'source_view'},{'name':'native_delivery'}]}]),
                 dict(tools=[{'functionDeclarations':[{'name':'native_delivery'}],'other':{}}]),
                 dict(tools=[{'function_declarations':None}]),dict(tools=[None])]
        for change in cases:
            packet = dict(deepcopy(self.packet), **change)
            expected = deepcopy(packet)
            rec = deepcopy(self.rec)
            self.send(packet,rec)
            self.assertNotIn('delivery_inventory_shown',rec)
            self.assertEqual(packet,expected)
            if any(k in packet for k in ('toolConfig','tool_config')):
                self.assertEqual(rec['pending_choice'],'ANY')

    def test_other_phases_unchanged(self):
        for client,work,closed in [('agy','W01',False),('codex','W01',True),('agy','W05',True),('agy','W04',True)]:
            self.flow.client,self.flow.w = client,work
            packet = deepcopy(self.packet)
            rec = {'delivery_window':closed}
            self.send(packet,rec)
            self.assertNotIn('delivery_declarations',rec)
            self.assertEqual(packet,self.packet)

if __name__=='__main__':
    unittest.main()
