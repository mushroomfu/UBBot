# SPDX-License-Identifier: MulanPSL-2.0
from pathlib import Path
import copy
import runpy
import unittest

module=Path(__file__).resolve()
path=module.with_name('contrast_review.py')
if not path.is_file():path=module.parents[1]/'evals/cannbot/contrast_review.py'
analysis=runpy.run_path(str(path))


class ComparePairs(unittest.TestCase):
    def compare(self,left,right):
        fields=analysis['FIELDS']
        draft=dict(zip(fields,('Run the same operation on dev=d0.',left,right)))
        original=copy.deepcopy(draft)
        output=analysis['comparison'](draft)
        self.assertEqual(draft,original)
        for k,a,b in output.get('values',[]):
            self.assertIn(k,left)
            self.assertIn(k,right)
            self.assertIn(a,left)
            self.assertIn(b,right)
        return output
    def test_equal_and_distinct(self):
        x=self.compare('rc=0, io_time=40ms', 'rc=0, io_time=90ms')
        self.assertEqual(x['values'],[['rc','0','0'],['io_time','40ms','90ms']])
        self.assertFalse(x['review'])
        self.assertTrue(self.compare('link_state=up', 'link_state=UP')['review'])
        self.assertFalse(self.compare('rc=0', 'rc=0')['review'])
        self.assertTrue(self.compare('rc=0, io_time=40ms', 'rc=0, io_time=90s')['review'])
        self.assertFalse(self.compare('rc=0, count=0x10', 'rc=0, count=0x20')['review'])
    def test_shared_setup_is_not_the_outcome(self):
        for suffix,opposite in [('link on unit A is UP','link on unit A remains DOWN'),
                                ('total elapsed 13.5s','total elapsed 63.5s'),
                                ('延时降至 5 毫秒','延时保持 33 毫秒')]:
            result=self.compare('try_count=1, '+suffix,'try_count=1, '+opposite)
            self.assertEqual(result['values'][0],['try_count','1','1'])
            self.assertFalse(result['review'])
    def test_subject_and_negation(self):
        self.assertEqual(self.compare('not io_ok=true','io_ok=false'),{})
        self.assertEqual(self.compare('Errors==22','Errors=94'),{})
        self.assertEqual(self.compare('queue_time=3.00.1','queue_time=2s'),{})
        self.assertTrue(self.compare('io_flag=0','rx_flag=1')['review'])
        self.assertTrue(self.compare('dev=d0, retries=0','dev=d1, retries=1')['review'])
    def test_no_guessing(self):
        self.assertEqual(self.compare('wait=10ms and wait=11ms','wait=10ms and wait=14ms'),{})
        self.assertEqual(self.compare('...','...'),{})
        self.assertEqual(self.compare('depth=0','depth=1'+'x'*401),{})
        self.assertEqual(analysis['comparison']({}),{})
        self.assertEqual(analysis['comparison'](None),{})

if __name__=='__main__':unittest.main()
