# SPDX-License-Identifier: MulanPSL-2.0
"""Adversarial checks for public, indexed configuration declarations. No benchmark answers."""
import hashlib,subprocess,json,unittest,sys,runpy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
module=Path(__file__).resolve().parents[1]/'evals/cannbot/source_view.py'
m=runpy.run_path(str(module))
extract=m['config_excerpts']
load=m['config_sources']

class ConfigPublic(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache=Path(tmp.name)/'cache';self.cache.mkdir()
        self.repo=Path(tmp.name)/'repo';self.repo.mkdir()
        self.files={'project/drivers/bus/Kconfig':'config CARD_RATE\n\tint "Rate"\n\trange 1 20\n\tdefault 4\n\thelp\n\t  Port clock\nconfig CARD_RATE_ENABLE\n\tbool\n',
            'project/include/linux/kconfig.h':'/*\n * Evaluate an option.\n */\n#define OPT_MODE(x) RAW_OPT(x)\n#define RAW_OPT(v) (!!(v))\n',
            'project/samples/Kconfig':'config CARD_RATE\n\tint "do not include unindexed"\n'}
        def git(*args):
            return subprocess.check_output(['git','-C',str(self.repo),'-c','core.autocrlf=false','-c','commit.gpgSign=false','-c','core.hooksPath=/dev/null',*args],stderr=subprocess.PIPE)
        git('init','-q')
        for name,raw in self.files.items():
            p=self.repo/name[8:];p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw.encode())
        git('add','.')
        git('-c','user.email=example@example.local','-c','user.name=Sample','commit','-qm','snapshot')
        oid=git('rev-parse','HEAD').decode().strip()
        self.origin=dict(parent=oid,repo=str(self.repo))
        self.index={k:hashlib.sha256(v.encode()).hexdigest()for k,v in self.files.items()if 'samples/' not in k}
        self.write()
        self.intro='FILE src/demo.h\n8 #if OPT_MODE(CONFIG_CARD_RATE)\n9 x\n10 #endif\n'
    def write(self):
        for k,v in [('index',self.index),('origin',self.origin)]:
            (self.cache/(k+'.json')).write_text(json.dumps(v),encoding='utf8')
    def test_exact_origin_and_line_numbers(self):
        (self.repo/'drivers/bus/Kconfig').write_bytes(b'config CARD_RATE\n\tchanged\n')
        result,proof=extract(self.cache,self.intro,1600)
        self.assertTrue(result.startswith(self.intro))
        self.assertIn('1 config CARD_RATE\n2 \tint "Rate"\n',result)
        self.assertIn('4 #define OPT_MODE(x) RAW_OPT(x)',result)
        self.assertIn('5 #define RAW_OPT(v)',result)
        self.assertNotIn('changed',result)
        self.assertNotIn('unindexed',result)
        self.assertNotIn('CARD_RATE_ENABLE',result)
        self.assertEqual(set(proof),{'drivers/bus/Kconfig','include/linux/kconfig.h'})
        self.assertEqual(proof['drivers/bus/Kconfig']['lines'],[1,2,3,4])
        for f,v in proof.items():self.assertEqual(v['sha256'],self.index['project/'+f])
    def test_small_cap_and_no_directive(self):
        self.assertEqual(extract(self.cache,self.intro,len(self.intro.encode())),(self.intro,{}))
        for text in ['','FILE demo.c\n1 // #if OPT_MODE(CONFIG_CARD_RATE)\n','FILE demo.c\n1 value=CONFIG_CARD_RATE;\n']:
            with patch('subprocess.check_output',side_effect=AssertionError('unneeded batch')):
                self.assertEqual(extract(self.cache,text,1200),(text,{}))
    def test_index_mismatch_is_not_a_hint(self):
        self.index['project/drivers/bus/Kconfig']='c'*64
        self.write()
        with self.assertRaisesRegex(ValueError,'snapshot mismatch'):extract(self.cache,self.intro,1200)
    def test_out_of_tree_and_unindexed_requests(self):
        valid='project/drivers/bus/Kconfig'
        for paths in [['project/../Kconfig'],['project/name\nfile/Kconfig'],['project/samples/Kconfig'],[valid,valid],['project/a.c'],[]]:
            with self.assertRaises(ValueError):load(self.cache,paths,self.index)
        self.origin['parent']='HEAD';self.write()
        with self.assertRaises(ValueError):load(self.cache,[valid],self.index)
    def test_reject_malformed_and_trailing_metadata(self):
        name='project/drivers/bus/Kconfig';data=self.files[name].encode()
        original=b'a'*40+b' blob '+str(len(data)).encode()+b'\n'+data+b'\n'
        for body in [original+b'extra',original[:-1],original.replace(b' blob ',b' tree '),b'missing\n']:
            with patch('subprocess.check_output',return_value=body):
                with self.assertRaises(ValueError):load(self.cache,[name],self.index)
    def test_literal_stanza_and_branch_boundaries(self):
        desired={'CARD_RATE'};macros={'OPT_MODE'}
        contents={'demo/Kconfig':['config CARD_RATEX',' bool','config CARD_RATE',' int','config OTHER',' int']}
        self.assertEqual(list(m['_config_ranges'](contents,macros,desired)),[('demo/Kconfig',2,4)])
        self.assertEqual(list(m['_config_ranges'](contents,macros,{'CAR'})),[])
if __name__=='__main__':unittest.main()
