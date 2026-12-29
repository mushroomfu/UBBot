# SPDX-License-Identifier: MulanPSL-2.0
import copy
import hashlib
import json
from pathlib import Path
import runpy
import tempfile
import unittest

here=Path(__file__).resolve()
local=here.with_name('citation_review.py')
if local.exists():helper=local;script=here.with_name('submission_preflight.py')
else:
    project=here.parents[1]
    helper=project/'evals/cannbot/citation_review.py'
    script=project/'skills/ub-workflow/scripts/submission_preflight.py'
excerpts=runpy.run_path(str(helper))['excerpts']


class NamedSources(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.job=Path(temp.name)
        self.raw=b'/* current */\r\nif (x == 0)\r\n\treturn -1;\r\n'
        self.sha=hashlib.sha256(self.raw).hexdigest()
        self.proof=dict(recheck_session_id='unit-session',target_version='v2-rev',read_v2_files_sha256={'a.c':self.sha})
        self.write('session_receipt.json',self.proof)
        self.write('fixture/revisions/v2/a.c',self.raw)
        self.write('fixture/existing_findings.json',dict(current_target_version='v2-rev',claims=[{'claim_id':'p'}]))
        self.obj=dict(recheck_session_id='unit-session',session_receipt=copy.deepcopy(self.proof),
            claim_verdicts={'p':dict(target_version='v2-rev',evidence_location='revisions/v2/a.c:2-3')})

    def write(self,name,data):
        p=self.job/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(data if isinstance(data,bytes)else json.dumps(data).encode())

    def view(self,case=None):
        return excerpts('W03',self.job,script,self.obj if case is None else case)

    def test_window_preserves_original(self):
        saved=copy.deepcopy(self.obj)
        self.assertEqual(self.view()[0]['rows'],[[2,'if (x == 0)'],[3,'\treturn -1;']])
        self.assertEqual(saved,self.obj)
        self.assertFalse(excerpts('W04',self.job,script,self.obj))

    def test_hash_and_witness_required(self):
        self.assertFalse(self.view(dict(self.obj,session_receipt={})))
        self.assertFalse(self.view(dict(self.obj,recheck_session_id='other')))
        self.write('fixture/revisions/v2/a.c',self.raw.replace(b'\r\n',b'\n'))
        self.assertFalse(self.view())

    def test_unknown_fields_and_paths(self):
        for location in ('revisions/v1/a.c:1','revisions/v2/a.c:0','revisions/v2/a.c:1-26',
                         'revisions/v2/a.c:1-4','revisions/v2/a.c:2-1','revisions/v2/../../a.c:1'):
            case=copy.deepcopy(self.obj)
            case['claim_verdicts']['p']['evidence_location']=location
            self.assertFalse(self.view(case))
        x=dict(self.obj,claim_verdicts={'other':self.obj['claim_verdicts']['p']})
        self.assertFalse(self.view(x))
        self.write('a.c',self.raw)
        self.obj['session_receipt']['read_v2_files_sha256']['../../../a.c']=self.sha
        self.obj['claim_verdicts']['p']['evidence_location']='revisions/v2/../../../a.c:1'
        self.write('session_receipt.json',self.obj['session_receipt'])
        self.assertFalse(self.view())

    def test_changed_hunk_is_scoped_and_bound(self):
        self.write('fixture/patches/p.patch',b'--- a/path.c\n+++ b/path.c\n@@ -2,1 +2,1 @@\n-\treturn 1;\n+\treturn 2;\n@@ -9,1 +9,1 @@\n-call();\n+log();\n')
        self.write('fixture/review_context.json',{'patches':[dict(patch_id='one',revision='rev1',
            changed_files=['path.c'],patch_file='patches/p.patch')]})
        item=dict(patch_id='one',source_version='rev1',file='path.c',line_start=2,line_end=2,code_anchor='return 2;')
        def hunks(**kwargs):
            return excerpts('W02',self.job,script,dict(findings=[dict(item,**kwargs)]))
        self.assertEqual(hunks()[0]['rows'],[['old',2,'\treturn 1;'],['new',2,'\treturn 2;']])
        self.assertEqual(hunks(code_anchor='return 1;'),hunks())
        for x in [dict(code_anchor='log();'),dict(file='wrong.c'),dict(source_version='rev2'),
                  dict(line_end=30),dict(patch_id='unknown'),dict(line_start=True)]:
            self.assertFalse(hunks(**x))

if __name__=='__main__':unittest.main()
