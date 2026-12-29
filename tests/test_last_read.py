# SPDX-License-Identifier: MulanPSL-2.0
"""Input reminders must not change replies, evidence or the set of available operations."""
import copy,runpy,sys,unittest,json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
root=Path(__file__).resolve().parents[1]/'evals/cannbot'
catalog=runpy.run_path(str(root/'native_catalog.py'))
with patch.object(sys,'path',[str(root),*sys.path]):
    library=runpy.run_path(str(root/'source_focus.py'))


class LastRead(unittest.TestCase):
    def setUp(self):
        rows=[dict(call='c'+str(i),origin='a'*32,lookup=f'{i:012x}',original_sha256='1'*64,
                 payload_sha256='2'*64,before=2000,after=1600,rows=37)for i in range(12)]
        self.settings=dict(calls=12,turns=4,waiting=False,saved=False,attempted=False)
        volume=library['retrieval_volume'](rows,12,False)
        cost=library['delivery_pressure'](balance=245000,last_input=26500,calls=12,turns=4,attempted=False,closed=False)
        self.info=dict(session='same',delivery_window=False,source_projection=rows,source_deadline_advice=True,
                    last_context=26500,case_remaining=245000,remaining_role_files=[],
                    before_write_advice={k:v for k,v in cost.items()if k!='text'},
                    retrieval_size={k:v for k,v in volume.items()if k!='text'})
        self.actor=dict(w='W01',sid='same',enabled=True,client='opencode')

    def test_volume_and_cost_must_match(self):
        result=self.check()
        self.assertEqual(result['receipts'],12)
        self.assertEqual(result['rows'],444)
        self.assertIn('26500',result['text'])
        self.assertNotRegex(result['text'],r'check_id|\bTASK-|RUN-|\.patch|\.c\b|[{}]')
        self.assertFalse(self.check(opts=dict(calls=11)))
        self.assertFalse(self.check(event=dict(case_remaining=245001)))
        self.assertFalse(self.check(event=dict(last_context=26499)))
        self.assertFalse(self.check(event=dict(case_remaining=350000)))
        self.assertFalse(self.check(event=dict(source_deadline_advice=False)))

    def check(self,event=None,actor=None,opts=None):
        data=copy.deepcopy(dict(self.info,**(event or {})))
        original=copy.deepcopy(data)
        flow=SimpleNamespace(**dict(self.actor,**(actor or {})))
        with patch.object(sys,'path',[str(root),*sys.path]):
            value=catalog['final_read_notice'](flow,data,**dict(self.settings,**(opts or {})))
        self.assertEqual(data,original)
        return value

    def test_wrong_client_session_or_phase(self):
        for actor in (dict(client='unknown'),dict(sid='unrelated'),dict(w='W05'),dict(enabled=1)):
            self.assertFalse(self.check(actor=actor))
        for key in ['waiting','saved','attempted']:
            self.assertFalse(self.check(opts={key:True}))
        for event in [dict(remaining_role_files=['unread']),dict(delivery_window=True),
                      dict(receipt_only=True),dict(role_stage_only=True)]:
            self.assertFalse(self.check(event=event))

    def test_no_raw_receipts_or_doubled_windows(self):
        for key in ('retrieval_size','before_write_advice'):
            self.assertFalse(self.check(event={key:None}))
            self.assertFalse(self.check(event={key:dict(self.info[key],extra='foreign')}))
        rows=self.info['source_projection']
        for item in [dict(rows=49),dict(lookup='000000000001'),dict(call='c1'),
                     dict(after=900),dict(original_sha256='2'*64)]:
            trial=copy.deepcopy(rows)
            trial[0].update(item)
            self.assertFalse(self.check(event={'source_projection':trial}))
        self.assertFalse(self.check(event=dict(last_context=False)))
        self.assertFalse(self.check(opts=dict(turns='4')))

    def test_no_already_affordable_intervention(self):
        advice=library['delivery_pressure'](balance=306000,last_input=26500,calls=12,turns=4,attempted=False,closed=False)
        self.assertGreater(advice['margin'],0)
        self.assertFalse(self.check(event=dict(case_remaining=306000,before_write_advice={k:v for k,v in advice.items()if k!='text'})))

    def test_dsh_receipt_key_without_value(self):
        note=catalog['local_stage_note']('W01','dsh','receipt')
        self.assertIn('唯一的键名',note)
        self.assertIn('格式说明',note)
        self.assertNotRegex(note,r'[{}0-9\n\r]|check_id\s*[:=]|json_object')
        with self.assertRaises(ValueError):json.loads(note)
        for client in ('claude','opencode','codex','zcode','kimi','agy'):
            self.assertNotIn('唯一的键名',catalog['local_stage_note']('W01',client,'receipt'))


if __name__=='__main__':unittest.main()
