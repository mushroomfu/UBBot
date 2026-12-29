# SPDX-License-Identifier: MulanPSL-2.0
"""Validate optional JSON framing only following a verified terminal reduction."""
from pathlib import Path
import copy,hashlib,json,runpy,tempfile,unittest

ROOT=Path(__file__).resolve().parents[1]/'evals/cannbot'
api=runpy.run_path(str(ROOT/'return_context.py'))
encode=lambda v:json.dumps(v,separators=(',',':'),ensure_ascii=False).encode()
digest=lambda v:hashlib.sha256(v).hexdigest()


class CompactedReceipt(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name).resolve()
        area=self.area=root/'results/codex/group/trial'
        stage=self.stage=area/'preflight/abcd01234567'
        (stage/'patches').mkdir(parents=True)
        self.ledger=dict(aid=area.name,rid=area.parent.name,session='sample',remaining=68000,start='2026-03-03')
        self.draft=dict(edits=[dict(path='name.c',old='a',new='b')],report='sample')
        (stage/'patches/01.patch').write_bytes(b'fixture')
        (stage/'report.md').write_bytes(b'sample')
        (stage/'draft.txt').write_bytes(encode(self.draft))
        self.receipt=dict(check_id=stage.name,draft_sha256=digest(encode(self.draft)),ready=True,apply_ok=True,
            ordered_sha256=[digest(b'fixture')],report_sha256=digest(b'sample'),note='Fixture result only.')
        (stage/'report.json').write_bytes(encode(self.receipt))
        self.route=root/'revisions/base/identity-authorization.json'
        self.route.parent.mkdir(parents=True)
        model='cannbot/deepseek-v4.1-flash'
        self.route.write_bytes(encode(dict(provider='cannbot',scope='W01',requested=model,high=True,thinking=True,allowed_fallback=False)))
        (root/'registration.json').write_bytes(encode(dict(frozen={self.route.relative_to(root).as_posix():digest(self.route.read_bytes())})))
        (area/'receipt.json').write_bytes(encode(dict(assessment='W01',client='codex',execution_status='STARTED',
            session_id='sample',attempt_id=area.name,run_id=area.parent.name)))
        self.wire=area/'wire-1.json'
        self.prior=dict(session='sample',controller_request='local-id',end='2026-03-02',calls=['call-0'],status=200,
            missing_usage_frame=False,path='/v1/responses',model=model,models=[model],sent_effort='high',response_tokens=[900,100],
            usage_raw=dict(input_tokens=900,output_tokens=100,output_tokens_details=dict(reasoning_tokens=50)))
        self.wire.write_bytes(encode(self.prior))
        fn=dict(name='mcp__workspace__native_delivery',arguments=encode(self.draft).decode())
        self.packet=dict(model='deepseek-v4.1-flash',reasoning_effort='high',messages=[
            dict(role='system',content='Respond as JSON.'),dict(role='user',content='Fixture.'),
            dict(role='assistant',reasoning_content='X'*72000,tool_calls=[dict(type='function',id='call-0',function=fn)]),
            dict(role='tool',tool_call_id='call-0',content='Wall time: 0.1 seconds\nOutput:'+encode(self.receipt).decode())])

    def project(self,packet=None,**fields):
        record=dict(self.ledger,**fields)
        before=encode(self.packet if packet is None else packet)
        self.assertGreater(len(before),record['remaining'])
        self.assertEqual(api['receipt_format'](before,self.area,record),before)
        self.assertNotIn('json_receipt_request',record)
        result=api['bounded'](before,self.area,record)
        return record,json.loads(result)

    def test_no_supplied_response_or_message_edits(self):
        ref=copy.deepcopy(self.packet)
        record,p=self.project()
        fmt=record['json_receipt_request'];reduced=record['terminal_compaction']
        self.assertEqual(reduced['projection_sha256'],fmt['original_sha256'])
        self.assertEqual(fmt['projection_sha256'],digest(encode(p)))
        self.assertEqual(fmt['prior_request'],self.prior['controller_request'])
        self.assertEqual(p.pop('response_format'),dict(type='json_object'))
        ref['messages'][-2].pop('reasoning_content')
        self.assertEqual(ref,p)
        self.assertEqual(digest(encode(p)),reduced['projection_sha256'])

    def test_no_extra_budget_or_smaller_reply(self):
        record,p=self.project()
        exact=len(encode(p))+2048+96*len(p['messages'])+32768
        self.assertIn('json_receipt_request',self.project(remaining=exact)[0])
        small,plain=self.project(remaining=exact-1)
        self.assertNotIn('response_format',plain)
        self.assertNotIn('json_receipt_request',small)
        self.assertIn('terminal_compaction',small)

    def test_not_on_other_protocols_or_failed_readings(self):
        for change in (dict(path='/v1/messages'),dict(sent_effort='low'),dict(missing_usage_frame=True),
                       dict(response_tokens=[900,101]),dict(calls=['call-0','call-1']),dict(receipt_only=True),
                       dict(session='different'),dict(status=500),dict(end='2026-03-04')):
            self.wire.write_bytes(encode(dict(self.prior,**change)))
            self.assertNotIn('json_receipt_request',self.project()[0])

    def test_no_uncommitted_or_edited_ticket(self):
        for name in ('draft.txt','report.md','patches/01.patch'):
            file=self.stage/name
            raw=file.read_bytes();file.write_bytes(raw+b'x')
            record,p=self.project()
            self.assertNotIn('json_receipt_request',record)
            self.assertIn('reasoning_content',p['messages'][-2])
            file.write_bytes(raw)
        self.route.write_bytes(self.route.read_bytes()+b'\n')
        self.assertNotIn('json_receipt_request',self.project()[0])

    def test_foreign_parameters_and_reply_corruption(self):
        for name,change in [('name','other'),('arguments','{}')]:
            packet=copy.deepcopy(self.packet)
            packet['messages'][-2]['tool_calls'][0]['function'][name]=change
            self.assertNotIn('json_receipt_request',self.project(packet)[0])
        self.packet['messages'][-1]['content']=encode(dict(self.receipt,note='changed')).decode()
        self.assertNotIn('json_receipt_request',self.project()[0])

    def test_user_preferences_are_preserved(self):
        for setting in [dict(model='different'),dict(thinking=dict(type='disabled')),dict(reasoning_effort='medium'),
                        dict(response_format=dict(type='text')),dict(tool_choice='none')]:
            record,result=self.project(dict(self.packet,**setting))
            self.assertNotIn('json_receipt_request',record)
            for key,value in setting.items():
                self.assertEqual(value,result[key])


if __name__=='__main__':unittest.main()
