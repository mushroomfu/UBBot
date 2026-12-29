# SPDX-License-Identifier: MulanPSL-2.0
"""No prefilled reply, no tool synthesis and no change to unrelated workflows."""
from pathlib import Path
import inspect,runpy,unittest,hashlib,json
from types import SimpleNamespace
from tempfile import TemporaryDirectory
root=Path(__file__).resolve().parents[1]/'evals/cannbot'
api=runpy.run_path(str(root/'native_catalog.py'))
note=api['local_stage_note']
class Note(unittest.TestCase):
    def test_interlocks_still_block_early_operations(self):
        for name in ('dsh','opencode','agy','claude'):
            flow=SimpleNamespace(w='W01',client=name,enabled=True,sid='current')
            pre=dict(session='current',remaining_role_files=['agent.md'],role_stage_only=True)
            self.assertTrue(api['needs_roles'](flow,pre))
            note('W01',name,'inspect')
            self.assertTrue(api['needs_roles'](flow,pre))
            self.assertTrue(api['needs_roles'](flow,dict(pre,session='previous',remaining_role_files=[],role_stage_only=False)))
            self.assertFalse(api['needs_roles'](flow,dict(pre,remaining_role_files=[],role_stage_only=False)))
    def test_no_actual_identifier_or_tool_arguments(self):
        self.assertEqual(list(inspect.signature(note).parameters),['workflow','client','stage'])
        for name in ('dsh','opencode','agy','claude','codex','kimi','zcode'):
            n=note('W01',name,'receipt')
            self.assertIn('check_id',n)
            self.assertNotRegex(n,r'\{|\}|[a-f0-9]{12}|check_id\s*[:=]')
            self.assertNotIn('check_id',note('W01',name,'report'))
            self.assertNotIn('check_id',note('W01',name,'inspect'))
            with self.assertRaises(ValueError):json.loads(n)
    def test_scope_and_unknown_stage(self):
        for flow in ['W02','W03','W04','W05','unknown',None]:
            for phase in ('inspect','receipt','report'):
                self.assertFalse(note(flow,'codex',phase))
        self.assertFalse(note('W01','unknown','receipt'))
        self.assertFalse(note('W01','agy','pending'))
        self.assertFalse(note('W01','codex','unconfirmed'))
    def test_role_packet_integrity_still_required(self):
        with TemporaryDirectory()as tmp:
            task='Test only';env='{}';tail='Synthetic text'
            initial='## task.md\n'+task+'\n## environment.json\n'+env+'\n## source-map.txt\n'+tail
            digest=lambda text:hashlib.sha256(text.encode()).hexdigest()
            base=Path(tmp);missing=['workflow/agent.md']
            flow=SimpleNamespace(w='W01',sid='test',client='codex',d=base,inline=initial,enabled=True)
            rec=dict(session='test',role_stage_only=True,remaining_role_files=missing)
            (base/'packet.json').write_bytes(json.dumps(dict(files={'task.md':digest(task),'environment.json':digest(env)},excerpt=digest(tail),sha256=digest(initial))).encode())
            (base/'inlined-packet.json').write_bytes(json.dumps(dict(bytes=len(initial.encode()),sha256=digest(initial))).encode())
            self.assertNotIn(tail,api['role_packet'](flow,rec,missing,False))
            self.assertEqual(api['role_packet'](flow,dict(rec,session='other'),missing,False),initial)
            (base/'inlined-packet.json').write_bytes(b'{}')
            self.assertEqual(api['role_packet'](flow,rec,missing,False),initial)
if __name__=='__main__':unittest.main()
