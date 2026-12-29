# SPDX-License-Identifier: MulanPSL-2.0
import runpy
from pathlib import Path
import unittest

here=Path(__file__).resolve()
local=here.with_name('native_edit_review.py')
module=local if local.is_file() else here.parents[1]/'skills/ub-workflow/scripts/native_edit_review.py'
review=runpy.run_path(str(module))['inspect_changes']


class NativeMembers(unittest.TestCase):
    before = "int action(void) {\n\tpacket_t out;\n\treturn 0;\n}\n"
    header = "typedef struct packet { int count; unsigned long flags; char *name; int ids[4]; } packet_t;"

    def inspect(self, added, *source, old=None):
        src=old or self.before
        dst=src.replace('return 0;', added+'\n\treturn 0;')
        paths={'main.c':src}
        checks=review(paths,{'main.c':dst},iter(source))
        self.assertEqual(paths,{'main.c':src})
        return [x['code'] for x in checks]

    def test_wrong_receiver(self):
        self.assertEqual(self.inspect('out.unknown = source.unknown;', self.header),['direct_member_absent'])
        for field in ('flags','count','name','ids'):
            self.assertFalse(self.inspect('out.'+field+' = source.value;',self.header))

    def test_unresolved_and_ambiguous(self):
        add='out.unknown = 1;'
        for sources in [[],['struct packet { int id; };'],
                        ['typedef struct packet { DATA_FIELDS; } packet_t;'],
                        ['typedef struct packet { union { int value; }; } packet_t;'],
                        ['typedef struct packet {\n#if A\n int value;\n#endif\n} packet_t;'],
                        [self.header,'typedef struct packet { int unknown; } packet_t;']]:
            self.assertFalse(self.inspect(add,*sources))
        self.assertFalse(self.inspect(add,self.header,old=self.before.replace('packet_t out;', 'packet_t *out;')))
        self.assertFalse(self.inspect(add,self.header,old=self.before.replace('packet_t out;', 'packet_t out;\n other_t out;')))
        self.assertFalse(self.inspect('/* out.unknown = 1; */',self.header))
        self.assertFalse(self.inspect('out.unknown == value;',self.header))
        self.assertFalse(self.inspect('out.unknown = 1;',self.header,old=self.before.replace('packet_t out;', 'packet_t other;')))

    def test_required_diagnostic(self):
        need='Validate the option, error message and exit status'
        def issues(dst, req=need):
            return [q['code']for q in review({'main.c':self.before},{'main.c':dst},[],requirement=req)]
        changed=self.before.replace('return 0;', 'return -1;')
        self.assertEqual(issues(changed),['return_only'])
        self.assertEqual(issues(changed,'核验参数和错误提示'),['return_only'])
        self.assertFalse(issues(changed,'Adjust exit status only'))
        self.assertFalse(issues(changed.replace('packet_t','frame_t')))
        self.assertFalse(issues(self.before.replace('return 0;',' return 0;')))
        self.assertFalse(issues(changed, ['bad']))
if __name__=='__main__':unittest.main()
