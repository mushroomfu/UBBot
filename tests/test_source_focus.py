# SPDX-License-Identifier: MulanPSL-2.0
from pathlib import Path
from tempfile import TemporaryDirectory
import runpy
import unittest
import sys

def load():
    path=Path(__file__).resolve()
    where=path.parent if (path.parent/'source_focus.py').exists() else path.parents[1]/'evals/cannbot'
    sys.path.insert(0,str(where))
    try:return runpy.run_path(str(where/'source_focus.py'))
    finally:sys.path.pop(0)

focus=load()


class PublicSourceFocus(unittest.TestCase):
    def test_join_exact_source_labels(self):
        store={'src/a.c':[' case ABC_TYPE_NORTH:', ' case ABC_TYPE_SOUTH:'],
               'include/a.h':['#define ABC_TYPE_NORTH 1','#define ABC_TYPE_WEST 3','#define ABC_TYPE_SOUTH 2'],
               'include/b.h':['#define ABC_TYPE_NORTH 1','#define ABC_TYPE_NORTH_DUP 1'],
               'help.md':['#define ABC_TYPE_NORTH 1','#define ABC_TYPE_SOUTH 2']}
        windows=focus['_symbol_windows']
        self.assertEqual(list(windows(store,{'src/a.c':{0,1}})),[('include/a.h',0,3)])
        self.assertEqual(list(windows(store,{'src/a.c':{0}})),[])
        store['include/a.h'][1:2]=['']*100
        self.assertEqual(list(windows(store,{'src/a.c':{0,1}})),[])

    def test_raw_limited_views(self):
        with TemporaryDirectory() as d:
            cache=Path(d)
            project=cache/'project'
            project.mkdir()
            code=['static void log_at(long *t) {','\tuse(gmtime(t));','}']
            (project/'sample.c').write_text('\n'.join(code)+'\n',encoding='utf8')
            (project/'guide.pod').write_text('Query port link historical status.\nSample invocation.\n',encoding='utf8')
            (cache/'hidden.c').write_text('secret_gmtime()',encoding='utf8')
            (project/'sample.h').write_text('#if CONFIG_DEVICE_BOOT_MODE\n#define MODE 32\n#endif\n',encoding='utf8')
            result=focus['source_excerpt'](cache,'**时间**',{'requirement':'时区、端口历史、命令说明','required_configs':['device_boot_mode']},'Demo',2048)
            self.assertIn('2 \tuse(gmtime(t));',result)
            self.assertIn('1 Query port link historical status.',result)
            self.assertIn('1 #if CONFIG_DEVICE_BOOT_MODE',result)
            self.assertNotIn('secret',result)
            self.assertLessEqual(len(result.encode()),2048)
            self.assertLessEqual(len(focus['source_excerpt'](cache,'',{},'demo',48).encode()),48)

if __name__=='__main__':unittest.main()
