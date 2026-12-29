# SPDX-License-Identifier: MulanPSL-2.0
"""Use only line numbers already present. No source text, filenames or answers in the reminder."""
from pathlib import Path
from types import SimpleNamespace
import hashlib,json,runpy,unittest,tempfile,copy
ops=runpy.run_path(str(Path(__file__).resolve().parents[1]/'evals/cannbot/native_catalog.py'))
header='Public text search, with original line numbers and explicit gaps.\nFILE lib/entry.c\n'
whole=header+'\n'.join([f'{i} private_function'for i in range(5,53)]+['...']+[f'{i} OTHER_SYMBOL' for i in range(61,109)])
layout=ops['source_sections']
prompt=ops['focus_first_read']


class Guide(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name).resolve()
        digest=lambda value:hashlib.sha256(value.encode()).hexdigest()
        body='## task.md\ntest\n## source-map.txt\n'+whole
        (root/'source-map.txt').write_bytes(whole.encode())
        (root/'packet.json').write_bytes(json.dumps(dict(sha256=digest(body),excerpt=digest(whole))).encode())
        self.flow=SimpleNamespace(w='W01',client='agy',d=root,sid='s',enabled=True,inline=body)
        self.record=dict(session='s',remaining_role_files=[])
        self.position=dict(calls=0,turns=1,attempted=False,closed=False)

    def test_contiguous_numbering_only(self):
        self.assertEqual(layout(whole),dict(lines=96,spans=[[5,52],[61,108]]))
        for text in (None,whole[10:],whole+'\n...',whole.replace('61 OTHER','52 OTHER'),
                     whole.replace('35 private','36 private'),whole.replace('...\n',''),
                     whole.replace('...\n','FILE lib/other.c\n'), whole.replace('entry.c','../secret'),
                     whole.replace('FILE lib','FILE /lib'),whole.replace('61 OTHER_SYMBOL\n',''),
                     whole+'A'*12000):
            self.assertIsNone(layout(text))

    def test_no_source_identifiers_or_writes(self):
        original=(self.flow.inline,copy.deepcopy(self.record))
        msg=prompt(self.flow,self.record,**self.position)
        self.assertIn('5–52',msg['text'])
        self.assertIn('61–108',msg['text'])
        self.assertNotRegex(msg['text'],r'entry|private_function|OTHER_SYMBOL|check_id|native_delivery')
        self.assertEqual((self.flow.inline,self.record),original)
        self.assertEqual(len(list(self.flow.d.iterdir())),2)

    def test_do_not_guide_other_phases(self):
        for extra in (dict(turns=2),dict(calls=1),dict(closed=True),dict(attempted=True),dict(calls=False)):
            self.assertFalse(prompt(self.flow,self.record,**dict(self.position,**extra)))
        for extra in (dict(session='foreign'),dict(remaining_role_files=['part']),dict(role_stage_only=True),
                      dict(receipt_only=True),dict(delivery_window=True)):
            self.assertFalse(prompt(self.flow,dict(self.record,**extra),**self.position))

    def test_control_keeps_real_file_check(self):
        self.flow.enabled=False
        self.assertFalse(prompt(self.flow,self.record,**self.position))
        msg=prompt(self.flow,{'session':'s'},**dict(self.position,turns=0))
        self.assertIn('主动按路径',msg['text'])

    def test_material_must_match_the_frozen_packet(self):
        self.flow.client='other'
        self.assertFalse(prompt(self.flow,self.record,**self.position))
        self.flow.client='agy'
        self.flow.inline='unexpected'+self.flow.inline
        self.assertFalse(prompt(self.flow,self.record,**self.position))
        self.flow.inline=self.flow.inline.removeprefix('unexpected')
        (self.flow.d/'source-map.txt').write_bytes(whole.replace('entry.c','other.c').encode())
        self.assertFalse(prompt(self.flow,self.record,**self.position))


if __name__=='__main__':unittest.main()
