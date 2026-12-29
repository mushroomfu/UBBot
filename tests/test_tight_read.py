# SPDX-License-Identifier: MulanPSL-2.0
"""A closed refusal can change transport size only under the ordinary upstream limits."""
import unittest, runpy, json, copy
from pathlib import Path
base=Path(__file__).resolve().parent
cases=runpy.run_path(str(base/'test_closed_source_return.py'))
enc=cases['enc']


class SmallDeliveryWindow(unittest.TestCase):
    def setUp(self):
        sample=self.sample=cases['ClosedRead']()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        self.body=sample.body
        self.body['messages'][-2]['reasoning_content']='X'*22000
        self.call=cases['api']['tight_read']

    def offer(self,left=4096,extra=0,**changes):
        raw=enc(self.body)
        fixed=2048+96*(len(self.body['messages'])+len(self.body['tools']))
        record=dict(self.sample.audit,remaining=len(raw)+fixed+left+extra)
        record.update(changes)
        before=copy.deepcopy(record)
        result=self.call(raw,self.sample.q,record,left)
        self.assertEqual(record,before)
        return result

    def test_original_cap_and_refused_operation(self):
        self.body['max_tokens']=12000
        lowered,proof=self.offer()
        self.assertEqual(proof['initial_max_output'],4096)
        self.assertEqual(proof['pairs'],[('one',self.sample.key)])
        self.assertEqual(proof['initial_reserve'],len(enc(self.body))+proof['framing_bytes']+4096)
        restored=json.loads(lowered)
        self.assertEqual(restored.pop('thinking'),{'type':'enabled'})
        restored['messages'][-2]['reasoning_content']=self.body['messages'][-2]['reasoning_content']
        self.assertEqual(restored,self.body)

    def test_requires_an_admitted_tight_budget(self):
        for n in (2048,8191):
            self.assertIsNotNone(self.offer(n))
        for n in (-2,0,2047,8192,16000,32768,42000,True):
            self.assertIsNone(self.offer(n))
        for name in ('terminal_compaction','closed_read_projection','json_receipt_request','advisory_projection'):
            self.assertIsNone(self.offer(**{name:{}}))
        self.assertIsNone(self.offer(extra=1))
        self.assertIsNone(self.offer(extra=-1))

    def test_retain_client_choice(self):
        for key in ('max_tokens','max_completion_tokens'):
            for value in (0,True,4096,8191,'9000'):
                self.body[key]=value
                self.assertIsNone(self.offer())
            self.body[key]=8192
            result,_=self.offer()
            self.assertEqual(json.loads(result)[key],8192)
            del self.body[key]

    def test_never_summarize_actual_reads_or_drafts(self):
        mark=self.sample
        cases['put'](mark.loc,dict(mark.view,declined=False))
        self.assertIsNone(self.offer())
        cases['put'](mark.loc,mark.view)
        (mark.q/'preflight').mkdir()
        self.assertIsNone(self.offer())
        self.assertFalse((mark.q/'delivery.json').exists())

    def test_ambiguous_metadata_and_small_gain(self):
        self.assertIsNone(self.offer(session='other'))
        self.body['messages'][-2]['reasoning_content']='x'*100
        self.assertIsNone(self.offer())
        self.body['messages'][-2]['reasoning_content']='x'*10000
        self.body['messages'][-2]['content']='Unverified note.'
        self.assertIsNone(self.offer())
        self.body['messages'][-2]['content']=''
        self.body['messages'][-1]['content']+=' unbound content'
        self.assertIsNone(self.offer())

    def test_deny_conflicting_effort_or_assignment(self):
        for label,conflict in [('reasoning_effort','low'),('thinking',{'type':'disabled'}),
                               ('model','different'),('tool_choice','required')]:
            old=copy.deepcopy(self.body)
            self.body[label]=conflict
            self.assertIsNone(self.offer())
            self.body=old
        self.assertIsNone(self.offer(remaining=350001))
        self.assertIsNone(self.offer(remaining=True))


if __name__=='__main__':unittest.main()
