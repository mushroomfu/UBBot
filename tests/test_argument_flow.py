# SPDX-License-Identifier: MulanPSL-2.0
"""Generic C call-site review. No release-specific functions, paths, or expected values."""
import copy
import pathlib
import runpy
import sys
import unittest

root=pathlib.Path(__file__).resolve().parents[1]
api=runpy.run_path(str(root/'skills/ub-workflow/scripts/native_edit_review.py'))
review=api['missing_call_context']

class InputFlow(unittest.TestCase):
    def setUp(self):
        self.old={'lib.c':'void advance(void) {\n\tbus_send(transport, current_value());\n}\n'}
        self.new={'lib.c':'void advance(void) {\n\tbus_send(transport, event->saved);\n}\n'}
    def test_omitted_callee_requests_review_without_answer(self):
        data=copy.deepcopy((self.old,self.new))
        result=review(self.old,self.new,'Caller advance consumes a saved reading.')
        self.assertEqual((self.old,self.new),data)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['level'],'warning')
        self.assertEqual(result[0]['code'],'input_flow_unexplained')
        self.assertNotIn('bus_send',result[0]['message'])
        self.assertNotIn('saved',result[0]['message'])
        self.assertNotIn('current_value',result[0]['message'])
    def test_only_exact_name_prevents_missing_name_warning(self):
        for note in ('The call uses bus_sender.', 'aux_bus_send changed.', '上游调用 BUS_SEND。'):
            self.assertTrue(review(self.old,self.new,note))
        for note in ('传给bus_send的实际参数改为缓存值。','advance passes a saved reading to bus_send().'):
            self.assertFalse(review(self.old,self.new,note))
    def test_unchanged_reordered_and_unrelated_lines(self):
        source='    bus_send(a, item);\n    bus_send(b, other);\n'
        replaced=['    bus_send(b, other);\n    bus_send(a, item);\n','    bus_send(a,item); // revised\n    bus_send(b,other);\n',
                  source+'    bus_send(c, extra);\n','    other_send(a, item);\n    bus_send(b, other);\n']
        for new in replaced:self.assertFalse(review({'a.c':source},{'a.c':new},'review'))
        self.assertFalse(review({'a.md':source},{'a.md':source.replace('item','other')},'review'))
        self.assertFalse(review(self.old,self.new,None))
    def test_do_not_guess_a_call(self):
        for line in ('/* bus_send(ctx, item); */','log_text("item");','CHECK_VALID(ctx, item);','if (item);',
                     'int bus_send(ctx, item);','return (item);','bus_send(ctx, item;',
                     'x = bus_send(ctx, item);','// bus_send(ctx, item);','bus_send(ctx,\n item);'):
            self.assertFalse(review({'a.c':line},{'a.c':line.replace('item','value')},'review'),line)
    def test_ambiguous_many_to_many(self):
        a={'a.c':'transport(dev, arg1);\ntransport(dev, arg2);'}
        b={'a.c':'transport(dev, next1);\ntransport(dev, next2);'}
        self.assertFalse(review(a,b,'review'))
    def test_existing_advice_retained(self):
        before={'x.c':'send_state(dev, 0);'}
        after={'x.c':'send_state(dev, STATE_READY);'}
        fn=api['inspect_changes'];original=fn(before,after,['enum { STATE_READY };'])
        self.assertEqual([x['code'] for x in original],['status_contract'])
        extra=fn(before,after,['enum { STATE_READY };'],report='Updated status.')
        self.assertEqual(extra[:-1],original)
        self.assertEqual(extra[-1]['code'],'input_flow_unexplained')
        self.assertEqual(fn(before,after,['enum { STATE_READY };'],report='Updated send_state with the status.'),original)
    def test_real_delivery_does_not_complete_missing_report_context(self):
        import tempfile,json
        invoke=runpy.run_path(str(root/'evals/cannbot/delivery.py'))['run_tool']
        script=root/'skills/ub-workflow/scripts/submission_preflight.py'
        with tempfile.TemporaryDirectory()as temp:
            job=pathlib.Path(temp)/'job';logs=job.parent/'local'
            (job/'project').mkdir(parents=True)
            f=job/'project/lib.c';raw=self.old['lib.c'].encode()
            f.write_bytes(raw)
            proposal=dict(edits=[dict(path='lib.c',old='current_value()',new='event->saved')],
                          report='Changed advance to use the saved argument. Validate an event before and after a second input. The test was not executed.')
            original=copy.deepcopy(proposal)
            first,warning=invoke(job,logs,script,'W01',proposal)
            self.assertFalse(warning['ready'])
            self.assertEqual(warning['warnings'][0]['code'],'input_flow_unexplained')
            self.assertEqual(json.loads((logs/first/'draft.txt').read_bytes()),original)
            self.assertFalse((logs/first/'report.md').exists())
            self.assertEqual(proposal,original)
            fixed=dict(proposal,report=proposal['report']+' The bus_send call now receives the stored reading.')
            second,published=invoke(job,logs,script,'W01',fixed)
            self.assertTrue(published['ready'],published.get('error'))
            self.assertEqual((logs/second/'report.md').read_bytes(),fixed['report'].encode())
            self.assertEqual(f.read_bytes(),raw)
            self.assertFalse(warning['ready'])
            self.assertEqual(json.loads((logs/first/'draft.txt').read_bytes()),original)
if __name__=='__main__':unittest.main()
