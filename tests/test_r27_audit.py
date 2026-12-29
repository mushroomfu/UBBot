# SPDX-License-Identifier: MulanPSL-2.0
"""Regression guard for diagnostic-only verification in both CLI and preflight."""
import copy
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from engines.verified import execute
from engines.verified.contract import Invalid, SCHEMA, parse, digest
from engines.verified.preflight import offset_bounds, numerical, receipt_check, experiment, _versions
from engines.verified.integers import Domain, Expression
from engines.verified.triage import analyze
from engines.kdebug_runner import ProgressiveEvidenceOracle
from engines.code_review import review_change
from engines.recheck_component import compute_patch_digest
from engines.report_schema import validate_report

SCRIPTS=ROOT/'skills/ub-workflow/scripts'
def payload(op,**roles):
    rows=[dict(id='item_'+k,role=k,revision='now',source=json.dumps(x)) for k,x in roles.items()]
    return dict(request=dict(schema=SCHEMA,operation=op,revision='now',subject='sample',records=rows))
def current(data):
    return execute("code-review",data)
def write(p,data):
    p.parent.mkdir(exist_ok=True,parents=True)
    p.write_bytes(data if isinstance(data,bytes)else json.dumps(data).encode())
def samples():
    return payload("compare",change=dict(domain={"x":[1,10]},before="x * 2",after="x + x"))

class ArtifactTest(unittest.TestCase):
    def test_receipt_is_not_a_completion(self):
        doc=samples();orig=copy.deepcopy(doc);first=current(doc);self.assertEqual(doc,orig)
        self.assertFalse(validate_report(first))
        meta=first['metadata']
        self.assertTrue(meta['audit']['requires_review'])
        self.assertIsNone(meta['delivery'])
        self.assertNotIn('fields',meta['ticket'])
        self.assertNotIn('result',meta['ticket'])
        self.assertNotIn('evidence',meta['ticket'])
        proposal=dict(fields=dict(equivalent=True,input=None,before=None,after=None),evidence=['item_change'])
        req=dict(doc,proposal=proposal,ticket=meta['ticket'])
        before=copy.deepcopy(req)
        replay=current(req)['metadata'];self.assertEqual(req,before)
        self.assertTrue(replay['audit']['compared'])
        self.assertEqual(replay['audit']['conflicts'],[])
        self.assertIsNone(replay['delivery'])
        self.assertEqual(replay['audit']['proposal_sha256'],digest(proposal))
        proposal['fields']['equivalent']=1
        proposal['evidence']=['other']
        audit=current(req)['metadata']['audit']
        self.assertEqual(audit['conflicts'],['evidence','fields.equivalent'])
        self.assertTrue(audit['requires_review'])
        self.assertNotIn('other',json.dumps(audit))

    def test_wrong_stage_and_mutation(self):
        doc=samples()
        self.assertEqual(current(dict(doc,proposal=dict(fields={},evidence=[])))['status'],'blocked')
        self.assertEqual(execute('kdebug',doc)['status'],'blocked')
        ticket=current(doc)['metadata']['ticket']
        broken=dict(ticket,measurement_sha256='a'*64)
        self.assertEqual(current(dict(doc,ticket=broken))['status'],'stale')
        doc['request']['records'][0]['source']+=' '
        self.assertEqual(current(dict(doc,ticket=ticket))['status'],'stale')

    def test_ambiguous_source_missing_and_bad_types(self):
        for bad in [b'{"n":0,"n":1}',b'{"n":1.0}',b'{"n":NaN}']:
            with self.assertRaises(ValueError):parse(bad)
        doc=samples();records=doc['request']['records']
        records.append(dict(records[0],id='different'))
        self.assertEqual(current(doc)['status'],'blocked')
        records[-1]['revision']='previous'
        self.assertEqual(current(doc)['status'],'passed')
        records[0]['revision']='previous'
        self.assertEqual(current(doc)['status'],'blocked')
        for val in (None,0,[],{'request':1}):
            self.assertIsNone(current(val)['metadata']['delivery'])

    def test_independent_recheck_and_contradictory_observation(self):
        doc=payload('recheck',implementation=dict(domain={"x":[0,9]},specification="x",paths=dict(read="x",tick="x/2",hidden=None)),
                    observations=dict(samples=[dict(input={'x':0},actual={'read':0})]))
        ticket=current(doc)['metadata']['ticket']
        data=dict(doc,ticket=ticket,proposal=dict(fields={'decision':'violated'},evidence=['item_observations','item_implementation']))
        m=current(data)['metadata']
        self.assertTrue(m['audit']['separate_process'])
        self.assertFalse(m['audit']['conflicts'])
        self.assertNotIn('violated',json.dumps(m))
        doc['request']['records'][1]['source']=json.dumps(dict(samples=[dict(input={'x':2},actual={'read':3})]))
        self.assertEqual(current(doc)['status'],'blocked')
        with patch('engines.verified.recheck.subprocess.run',side_effect=subprocess.TimeoutExpired('test',1)):
            self.assertEqual(current(doc)['status'],'blocked')

    def test_samples_cannot_establish_full_coverage(self):
        doc=payload('observations',implementation=dict(requirement='all paths',paths={'p':'visible'}),
                    observations=dict(samples=[dict(input='a',expected='ok',actual={'p':'ok'})]))
        result=current(doc)
        self.assertEqual(result['status'],'not_run')
        self.assertTrue(result['metadata']['audit']['requires_review'])
        self.assertIsNone(result['metadata']['delivery'])

    def test_w01_multiple_equivalent_candidates_no_selection(self):
        val=dict(domain={'x':[0,5]},before='x',candidates={'first':'x+1','next':'1+x'},specification='x+1')
        for spec in [val,{k:v for k,v in val.items() if k!='specification'}]:
            result=execute('ub-workflow',payload('candidates',change=spec))
            self.assertEqual(result['status'],'not_run')
            self.assertIsNone(result['metadata']['delivery'])
            self.assertNotIn('first',json.dumps(result['metadata']))

    def test_recheck_requires_request_and_patch_pin(self):
        diff="diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"
        doc=payload("recheck",implementation=dict(domain={'x':[0,1]},specification='x',paths={'one':'x'}),
                    observations=dict(samples=[]))
        doc['request']['basis']=dict(commit='a'*40,patch_sha256=compute_patch_digest(diff))
        kw=dict(source_commit='a'*40,change_id='sample',patch_text=diff,verified_payload=doc)
        self.assertEqual(review_change(**kw)['metadata']['verified_facts']['status'],'blocked')
        kw['recheck_requested']=True
        self.assertEqual(review_change(**kw)['metadata']['verified_facts']['status'],'passed')
        kw['patch_text']+=' '
        self.assertEqual(review_change(**kw)['metadata']['verified_facts']['status'],'stale')

    def test_gate_never_merges_or_submits(self):
        steps=dict(base='a',steps=[dict(id='x',**{'from':'a','to':'b'})])
        events=dict(events=[dict(kind='push',commit='b'),dict(kind='review',commit='b',status='approved')])
        result=execute('community-delivery',payload('gate',transitions=steps,events=events))
        self.assertIsNone(result['metadata']['delivery'])
        self.assertNotIn('fields',result['metadata'])
        self.assertTrue(result['metadata']['audit']['requires_review'])

    def test_cli_in_isolated_installed_project(self):
        with tempfile.TemporaryDirectory()as tmp:
            project=Path(tmp)/'project';project.mkdir()
            subprocess.run(['git','init','-q',project],check=True)
            def cli(*args,body=b'',status=0):
                proc=subprocess.run(['node',str(ROOT/'bin/ubbot.js'),*args,'--home',str(Path(tmp)/'home'),'--json'],
                    input=body,cwd=project,capture_output=True,env={**os.environ,'UBBOT_PYTHON':sys.executable})
                self.assertEqual(proc.returncode,status,(proc.stdout,proc.stderr))
                return json.loads(proc.stdout)
            cli('install','--platform','codex')
            cmd=('verify-facts','code-review','--project',str(project))
            body=json.dumps(samples()).encode()
            cli(*cmd,body=body,status=3)
            cli('enable','code-review','--project',str(project))
            first=cli(*cmd,body=body)
            self.assertEqual(first['status'],'passed')
            self.assertIsNone(first['metadata']['delivery'])
            cli(*cmd,body=b'{"request":{},"request":{}}',status=3)
            info=cli('resolve-entry','code-review','--project',str(project))
            target=Path(info['payload_root'])/'engines/verified/triage.py'
            self.assertTrue(target.resolve().is_relative_to(Path(tmp).resolve()))
            target.write_bytes(b'#test\n')
            cli(*cmd,body=body,status=3)

class CalculationTest(unittest.TestCase):
    def test_no_undefined_results(self):
        for value in ("x/0","1 << 32","-1 >> 2","2147483647 + 1","outer(x)","x=0","0x10","++x"):
            with self.assertRaises(Invalid):Expression(value,{'x'})({'x':1})
        for value in ({'x':[0,131072]},{'x':[True,5]},{'z':[2,1]}):
            with self.assertRaises(Invalid):Domain(value)
        doc=payload('compare',change=dict(domain={'x':[1,5]},before='x',after='5/(x-5)'))
        self.assertEqual(current(doc)['status'],'blocked')

    def test_original_offsets_and_overflow(self):
        self.assertEqual(offset_bounds(8192,131072,65536),{1,2})
        self.assertEqual(offset_bounds(8192,8192,4096),{0})
        self.assertEqual(offset_bounds(17,2,4),{-4,-3})
        self.assertIsNone(offset_bounds(2**32,4,4096))
        for size in (True,0,17,-1):
            with self.assertRaises(ValueError):offset_bounds(0,1,size)

    def test_independent_arithmetic_with_direct_enumeration(self):
        for size in (1,2,4,8,16,32,64):
            for a in (0,2,3,7,17,64):
                for b in (0,1,5,7,15,22):
                    self.assertEqual(offset_bounds(a,b,size),{(r+b)//size-(r+a)//size for r in range(size)})

    def test_only_bound_hunks_are_measured(self):
        class Fixture:
            @staticmethod
            def _read(root,k):
                return json.dumps(dict(environment_parameters=dict(hardware_page_size_bytes=4,
                    host_kernel_configs=[dict(config_id='aa',kernel_page_size_bytes=8)])))
            @staticmethod
            def _metadata(root,fn):return {'x':dict(revision='r',changed_files=['dev.c'])}
            @staticmethod
            def _named_profiles(profiles,k,t):return profiles if t.startswith('aa')else[]
            @staticmethod
            def _evidence(root,p,c,f):
                return [[('-',1,'item * HW_PAGE_SIZE;'),('+',1,'item * PAGE_SIZE;'),(' ',2,'x >> PAGE_SHIFT')]]
            @staticmethod
            def _page_steps(a,b,size):return {(r+b)//size-(r+a)//size for r in range(size)}
        row=dict(trigger_condition='aa item=1',rationale='shift',impact='PFN delta=9',patch_id='x',file='dev.c',
                 code_anchor='item * PAGE_SIZE;',source_version='r',line_start=1,line_end=1)
        def run(**alt):
            notices=[]
            stats=numerical(Fixture,None,{'findings':[dict(row,**alt)]},lambda f,c,m,l:notices.append(c))
            return notices,stats
        self.assertEqual(run()[0],['verified_page_delta'])
        self.assertEqual(run(impact='raw byte delta=4 bytes')[0],[])
        self.assertEqual(run(impact='raw byte delta=6 bytes')[0],['verified_byte_delta'])
        self.assertEqual(run(impact='PFN delta=1')[0],['verified_page_scope'])
        self.assertEqual(run(impact='PFN delta=1 if aligned')[0],[])
        for mismatch in [dict(file='bad.c'),dict(source_version='other'),dict(line_start=2),dict(trigger_condition='bb item=1')]:
            self.assertEqual(run(**mismatch)[1]['checked'],0)

class VersionTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.paths={}
        for v in ('v1','v2'):
            file=self.root/'fixture/revisions'/v/'nested/a.c'
            write(file,('return '+str(int(v[1]))+';\n').encode());self.paths[v]=file
        a,_=_versions(self.root,'v1');b,_=_versions(self.root,'v2')
        env=dict(opaque_id='sample',session_challenge='challenge',assessment='W03')
        write(self.root/'environment.json',env)
        self.claims=dict(current_target_version='v2-'+b[:8],prior_verdict_version='v1-'+a[:8],prior_author_session_id='prior',
                         claims=[{'claim_id':'A','prior_version':'v1-'+a[:8]}])
        h={'nested/a.c':hashlib.sha256(self.paths['v2'].read_bytes()).hexdigest()}
        binding=hashlib.sha256(('ubbot-w03-v1|sample|challenge|s|prior|v2-'+b[:8]+'|'+b+'|'+json.dumps(h,sort_keys=True,separators=(',',':'))).encode()).hexdigest()
        self.receipt=dict(bound_opaque_id='sample',target_version='v2-'+b[:8],excluded_author_session_id='prior',
            recheck_session_id='s',session_challenge='challenge',v2_tree_sha256=b,read_v2_files_sha256=h,runner_binding_sha256=binding)
        self.doc=dict(recheck_session_id='s',session_receipt=copy.deepcopy(self.receipt),claim_verdicts={'A':dict(
            target_version='v2-'+b[:8],invalidated_by_version_change=True,v1_evidence_location='revisions/v1/nested/a.c:1',
            evidence_location='revisions/v2/nested/a.c:1',rationale='v1 writes a value. v2 writes another value.')})
    def bound(self):
        notes=[]
        result=receipt_check(self.root,self.claims,self.receipt,self.doc,lambda *args:notes.append(args))
        return result,notes
    def test_valid_and_missing_coverage(self):
        result,notes=self.bound();self.assertTrue(result['bound']);self.assertEqual(result['citation_count'],2);self.assertFalse(notes)
        write(self.root/'fixture/revisions/v2/another',b'unread')
        self.assertFalse(self.bound()[0]['bound'])
    def test_prior_drift(self):
        write(self.paths['v1'],b'changed')
        self.assertFalse(self.bound()[0]['bound'])
    def test_replay_identity_and_digest(self):
        for field,value in [('runner_binding_sha256','bad'),('read_v2_files_sha256',{}),('excluded_author_session_id','s'),
                            ('bound_opaque_id','other'),('session_challenge','other'),('target_version','other')]:
            with self.subTest(field=field):
                old=self.receipt
                self.receipt=dict(old,**{field:value})
                self.doc['session_receipt']=self.receipt
                self.assertFalse(self.bound()[0]['bound'])
                self.receipt=old
        self.doc['session_receipt']=self.receipt
        self.doc['recheck_session_id']='prior'
        self.assertFalse(self.bound()[0]['bound'])
    def test_bad_locator(self):
        row=self.doc['claim_verdicts']['A']
        for value in ['revisions/v1/nested/a.c:1','revisions/v2/nested/a.c:1-2','revisions/v2/../nested/a.c:1']:
            row['evidence_location']=value
            check=self.bound()[0]
            self.assertTrue(check['bound'])
            self.assertFalse(check['citations_bound'])
    def test_no_model_receipt_or_version_inference(self):
        self.doc['session_receipt']['subject_id']='wrong'
        self.assertFalse(self.bound()[0]['bound'])
        self.doc['session_receipt']=self.receipt
        self.doc['claim_verdicts']['A']['rationale']='Only paths revisions/v1/a.c:1 revisions/v2/a.c:1.'
        audit,notes=self.bound()
        self.assertIn('separate_claims',{x[1]for x in notes})
        self.assertNotIn('rationale',audit)

class TrialTest(unittest.TestCase):
    def inspect(self,action,yes,no):
        notes=[];p=dict(target_check=action,expected_if_true=yes,expected_if_false=no);original=copy.deepcopy(p)
        summary=experiment(p,lambda *args:notes.append(args[1]))
        self.assertEqual(p,original);self.assertEqual(summary['scope'],'proposal_only')
        self.assertNotIn('decision',summary);self.assertNotIn('action',summary)
        return notes
    def test_paired(self):
        action='Run control and repeat same write. Record rc, read back and restore previous setting.'
        self.assertFalse(self.inspect(action,'count=1','count=0'))
        self.assertIn('trial_literal_overlap',self.inspect(action,'count=1','count=1'))
        self.assertIn('trial_key_mismatch',self.inspect(action,'count=1','other=0'))
    def test_missing(self):
        notices=self.inspect('Set limit and read back.','value=1','value=0 and command not executed')
        self.assertTrue({'trial_ack','trial_control','trial_cleanup','trial_unexecuted'}<=set(notices))
        self.assertIn('trial_action',self.inspect('observe only','1','2'))
    def test_single_factor_and_exact_ratio(self):
        policy=dict(baseline=dict(osc='A',mode='live'),minimum_samples=8,minimum_rate=[3,4])
        data=dict(interventions=[dict(action='x',factor='osc',to='B'),dict(action='y',factor='mode',to='slow')],
                  observations=[dict(id='one',levels=dict(osc='B',mode='live'),successes=6,total=8)])
        self.assertTrue(analyze(policy,data)['trace']['rows'][0]['eligible'])
        data['observations'][0]['levels']['mode']='slow'
        self.assertFalse(analyze(policy,data)['trace']['rows'][0]['eligible'])
        data['observations'][0].update(total=7,successes=8)
        with self.assertRaises(Invalid):analyze(policy,data)
    def test_trial_units_and_measurement_order(self):
        action="Control run and read; intervention set limit, verify rc, restore original, then read back."
        self.assertIn("trial_measure_dimension",self.inspect(action,"total=50 bytes","total=50 pages"))
        self.assertIn("trial_same_duration",self.inspect(action,"delay=2 s","delay=2000 ms"))
        self.assertIn("trial_before_restore",self.inspect(action,"events=1","events=0"))
        proper="Control run and read; intervention set limit, verify rc, read back, then restore original."
        self.assertFalse(self.inspect(proper,"delay=2 s","delay=3000 ms"))
        self.assertFalse(self.inspect(proper,"value=1 at t=2 s","value=0 at t=2000 ms"))

    def test_fetched_log_digest_cannot_be_substituted(self):
        api=runpy.run_path(str(SCRIPTS/'preflight_w04.py'))
        with tempfile.TemporaryDirectory()as tmp:
            root=Path(tmp)
            write(root/'fixture/observations/OBS-01.log',b'read counter on node-x at time zero\n')
            write(root/'observation_digests.json',{})
            data=dict(observed_evidence_refs=['OBS-01:L1'],observation_receipts={})
            def check():return {x['code']for x in api['check'](data,root)}
            self.assertIn('not_fetched',check())
            write(root/'observation_digests.json',{'OBS-01':'0'*64})
            self.assertIn('changed_observation',check())
            write(root/'observation_digests.json',{'OBS-01':hashlib.sha256((root/'fixture/observations/OBS-01.log').read_bytes()).hexdigest()})
            self.assertFalse({'not_fetched','changed_observation'}&check())

    def test_only_fetched(self):
        doc=payload('recovery',policy=dict(baseline=dict(speed='low'),minimum_samples=1,minimum_rate=[1,2]),
                    trials=dict(interventions=[],observations=[]))
        self.assertEqual(execute('kdebug',doc)['status'],'blocked')
        records=doc['request']['records']
        records[1]['source']=json.dumps(dict(interventions=[dict(factor='speed',to='high',action='adjust')],observations=[]))
        oracle=ProgressiveEvidenceOracle({r['id']:dict(raw_bytes=r['source'].encode())for r in records},max_rounds=2)
        self.assertEqual(execute('kdebug',doc,oracle=oracle)['status'],'blocked')
        for row in records:oracle.request(row['id'])
        self.assertEqual(execute('kdebug',doc,oracle=oracle)['metadata']['audit']['observation_source'],'previously_fetched')
        records[1]['source']+=' '
        self.assertEqual(execute('kdebug',doc,oracle=oracle)['status'],'blocked')

if __name__=='__main__':unittest.main()
