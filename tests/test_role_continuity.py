# SPDX-License-Identifier: MulanPSL-2.0
"""Role acknowledgements cannot stand in for engineering actions or advance a gate."""
from pathlib import Path
import runpy,unittest,hashlib,copy
from types import SimpleNamespace
api=runpy.run_path(str(Path(__file__).resolve().parents[1]/'evals/cannbot/native_catalog.py'))
check=api['role_continuity']
flow=SimpleNamespace(w='W01',client='codex',enabled=True,sid='current',read_paths=['first','second','third'])
first=dict(role_stage_only=True,remaining_role_files=flow.read_paths,session='current',delivery_window=False)
action=api['source_step']('W01','codex',True,False,False,False,False,False)
handoff=dict(parts=3,before='a'*64,after='b'*64)
step=dict(lookups=0,sha256=hashlib.sha256(action.encode()).hexdigest())
ready=dict(session='current',remaining_role_files=[],delivery_window=False,split_handoff=handoff,source_step=step)


class Continuity(unittest.TestCase):
    def test_preparation_is_read_only_and_scoped(self):
        old=copy.deepcopy((first,vars(flow)))
        msg=check(flow,first,waiting=True,attempted=False,saved=False)
        self.assertEqual(msg['phase'],'reading')
        self.assertIn('核验通过后',msg['text'])
        self.assertNotIn('source_view',msg['text'])
        self.assertEqual(old,(first,vars(flow)))
        self.assertFalse(check(flow,first,waiting=False,attempted=False,saved=False))

    def test_author_must_continue_after_all_real_receipts(self):
        before=copy.deepcopy(ready)
        msg=check(flow,ready,waiting=False,attempted=False,saved=False)
        self.assertEqual(msg['phase'],'ready')
        self.assertIn('source_view',msg['text'])
        self.assertNotRegex(msg['text'],r'TASK-|RUN-|[0-9]|[{}]|check_id|\.patch|\.c\b')
        self.assertEqual(ready,before)

    def test_no_foreign_session_or_control_group(self):
        for setting in (dict(enabled=False),dict(enabled=1),dict(sid='wrong'),dict(client='agy'),
                       dict(w='W05'),dict(client='claude'),dict(client='dsh'),dict(client='opencode')):
            other=SimpleNamespace(**dict(vars(flow),**setting))
            for item,pending in ((first,True),(ready,False)):
                self.assertFalse(check(other,item,waiting=pending,attempted=False,saved=False))

    def test_unknown_or_mixed_roles(self):
        for setting in (dict(role_stage_only=False),dict(remaining_role_files=[]),dict(remaining_role_files=[None]),
                        dict(source_step=step),dict(split_handoff=handoff)):
            self.assertFalse(check(flow,dict(first,**setting),waiting=True,attempted=False,saved=False))
        for setting in (dict(remaining_role_files=['unread']),dict(remaining_role_files=False),
                        dict(role_stage_only=True),dict(split_handoff=None),dict(source_step={})):
            self.assertFalse(check(flow,dict(ready,**setting),waiting=False,attempted=False,saved=False))

    def test_no_false_transition_or_forged_hash(self):
        for setting in (dict(parts=True),dict(parts=2),dict(parts=200),dict(after='a'*64),
                        dict(before='other'),dict(unexpected=1)):
            item=dict(ready,split_handoff=dict(handoff,**setting))
            self.assertFalse(check(flow,item,waiting=False,attempted=False,saved=False))
        for change in (dict(lookups=1),dict(lookups=False),dict(sha256='0'*64)):
            item=dict(ready,source_step=dict(step,**change))
            self.assertFalse(check(flow,item,waiting=False,attempted=False,saved=False))

    def test_not_on_draft_close_or_ack(self):
        for obj,pending in ((first,True),(ready,False)):
            for setting in (dict(delivery_window=True),dict(receipt_only=True),dict(delivery_window=None)):
                self.assertFalse(check(flow,dict(obj,**setting),waiting=pending,attempted=False,saved=False))
            for flag in (None,True,0):
                self.assertFalse(check(flow,obj,waiting=pending,attempted=flag,saved=False))
                self.assertFalse(check(flow,obj,waiting=pending,attempted=False,saved=flag))


if __name__=='__main__':unittest.main()
