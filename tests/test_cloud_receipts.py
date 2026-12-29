# SPDX-License-Identifier: MulanPSL-2.0
"""Synthetic native transport receipts, including ambiguous origins."""
import copy
import difflib
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / 'evals/cannbot'
sys.path.insert(0, str(TOOLS))
try:
    import delivery_ack
    import delivery
    import packet_read
    import receipt_reads
finally:
    sys.path.pop(0)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def codex_pair(token, name, args, output):
    return [dict(type='function_call', call_id=token, namespace='mcp__workspace',
                 name=name, arguments=json.dumps(args)),
            dict(type='function_call_output', call_id=token,
                 output=[dict(type='input_text', text='Wall time: 0.1 seconds\nOutput:'),
                         dict(type='input_text', text=output)])]


def origin(token):
    return dict(session='s', status=200, start='01', end='02', calls=[token],
                controller_request='request1', message_ids=['m'],
                raw_gateway_response_sha256='a'*64)


class CloudReceipts(unittest.TestCase):
    def test_real_delivery_and_acknowledgement(self):
        for workflow in ('W01', 'W05'):
            with self.subTest(workflow=workflow), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                job = root / 'job'
                project = job / 'project'
                project.mkdir(parents=True)
                original = 'int value(void) { return 1; }\n'
                updated = 'int value(void) { return 2; }\n'
                (project / 'value.c').write_bytes(original.encode())
                report = 'Updated the value implementation and checked that the patch applies cleanly.'
                if workflow == 'W01':
                    draft = {'report': report, 'edits': [{'path': 'value.c', 'old': original, 'new': updated}]}
                else:
                    spec = {'original_author_signoff': 'Author Example <author@example.test>',
                            'required_subsystem_prefix': 'demo:', 'source_fork_branch': 'feature/demo',
                            'target_upstream_branch': 'upstream/main', 'required_build_configs': ['CONFIG_DEMO'],
                            'platform_events': [{'commit': 'abc1234'}]}
                    (job / 'environment.json').write_text(json.dumps({'delivery': spec}))
                    (job / 'changes').mkdir()
                    patch = 'diff --git a/value.c b/value.c\n' + ''.join(difflib.unified_diff(
                        original.splitlines(True), updated.splitlines(True), 'a/value.c', 'b/value.c'))
                    (job / 'changes' / '01.patch').write_bytes(patch.encode())
                    report += ' Author Example <author@example.test> demo: feature/demo upstream/main CONFIG_DEMO abc1234'
                    draft = {'report': report, 'order': ['01.patch']}
                key, receipt = delivery.run_tool(job, root / 'preflight', None, workflow, {'draft_json': draft})
                self.assertTrue(receipt['ready'], receipt)
                self.assertTrue(receipt['apply_ok'])
                patch_bytes = (root / 'preflight' / key / 'patches' / '01.patch').read_bytes()
                self.assertEqual(receipt['ordered_sha256'], [sha(patch_bytes)])
                for extra in (['--check'], []):
                    process = subprocess.run(['git', 'apply', *extra, '-'], input=patch_bytes,
                                             cwd=project, capture_output=True)
                    self.assertEqual(process.returncode, 0, process.stderr.decode())
                self.assertEqual((project / 'value.c').read_text(), updated)
                old = origin('t')
                last = dict(session='s', status=200, start='03', receipt_only=True, calls=[],
                            message_ids=['m2'], tools=codex_pair('t', 'native_delivery',
                            {'draft_json': draft}, json.dumps(receipt, ensure_ascii=False)))
                def bind(answer, item=receipt):
                    return delivery_ack.bind(root, job, 'codex', 's', item, [old, last], answer)
                self.assertTrue(bind(json.dumps({'check_id': key}))['verified'])
                for answer in (key, json.dumps(receipt), json.dumps({'check_id': '0' * 12}),
                               json.dumps({'check_id': key}, indent=2),
                               json.dumps({'check_id': key, 'extra': True})):
                    self.assertFalse(bind(answer)['verified'], answer)
                bad_draft = {'report': report, 'edits': []} if workflow == 'W01' else {'report': report, 'order': []}
                bad_key, bad_receipt = delivery.run_tool(job, root / 'preflight', None, workflow,
                                                         {'draft_json': bad_draft})
                self.assertFalse(bad_receipt['ready'])
                self.assertFalse(bind(json.dumps({'check_id': bad_key}), bad_receipt)['verified'])

    def test_native_read_pairs(self):
        for client in ('codex', 'agy', 'claude', 'zcode', 'kimi', 'opencode', 'dsh'):
            with self.subTest(client=client):
                path = '/job/packet.txt'
                key = {'codex':'path', 'agy':'Path', 'claude':'file_path', 'zcode':'file_path',
                       'kimi':'path', 'opencode':'filePath', 'dsh':'file_path'}[client]
                verb = {'codex':'read_file', 'agy':'read_file', 'claude':'Read', 'zcode':'Read',
                        'kimi':'Read', 'opencode':'read', 'dsh':'read'}[client]
                args = {key:path}
                if client == 'codex':
                    records = codex_pair('t', verb, args, 'content')
                elif client == 'agy':
                    records = [dict(role='model', parts=[dict(functionCall=dict(id='t', name=verb, args=args))]),
                               dict(role='model', parts=[dict(functionResponse=dict(id='t', name=verb, response={'output':'content'}))])]
                elif client == 'claude':
                    records = [dict(role='assistant', content=[dict(type='tool_use', id='t', name=verb, input=args)]),
                               dict(role='user', content=[dict(type='tool_result', tool_use_id='t', content='content')])]
                else:
                    records = [dict(role='assistant', tool_calls=[dict(id='t', type='function', function=dict(name=verb, arguments=json.dumps(args)))]),
                               dict(role='tool', tool_call_id='t', content='content')]
                self.assertEqual(len(list(receipt_reads.read_pairs(client, records))), 1)
                self.assertEqual(list(receipt_reads.read_pairs(client, records + records)), [])
                self.assertEqual(list(receipt_reads.read_pairs(client, list(reversed(records)))), [])

    def test_packet_origin_must_be_unambiguous(self):
        raw = b'first\nsecond\n'
        wire = dict(session='s', start='03', tools=codex_pair('t', 'read_file',
                    {'path': 'packet.txt'}, raw.decode()))
        old = origin('t')
        self.assertIsNotNone(packet_read.confirmed('codex', '/job', raw, sha(raw), 's', wire, [old]))
        self.assertIsNone(packet_read.confirmed('codex', '/job', raw, sha(raw), 's', wire,
                                               [dict(old, calls=['t', 't'])]))
        self.assertIsNone(packet_read.confirmed('codex', '/job', raw, sha(raw), 's', wire, [old, old]))
        altered = copy.deepcopy(wire)
        altered['tools'][1]['output'][1]['text'] = 'first\n'
        self.assertIsNone(packet_read.confirmed('codex', '/job', raw, sha(raw), 's', altered, [old]))

    def test_shared_origin_validation(self):
        raw = b'first\nsecond\n'
        packet_wire = dict(session='s', start='03', tools=codex_pair('t', 'read_file',
                           {'path': 'packet.txt'}, raw.decode()))
        source_wire = dict(session='s', start='03', tools=codex_pair('t', 'read_file',
                           {'path': 'fixture/revisions/v2/a.c'}, raw.decode()))
        old = origin('t')
        def packet(prior, incoming=packet_wire):
            return packet_read.confirmed('codex', '/job', raw, sha(raw), 's', incoming, prior)
        def source(prior, incoming=source_wire):
            return receipt_reads.source_proofs('codex', '/job', {'a.c': raw}, incoming, prior, 's')
        self.assertIsNotNone(packet([old]))
        self.assertIn('a.c', source([old]))
        for field, value in [('controller_request', ''), ('controller_request', None),
                             ('message_ids', [None]), ('message_ids', 'm'), ('message_ids', []),
                             ('start', ''), ('start', '04'), ('end', ''), ('end', '04'),
                             ('end', 2), ('calls', None), ('calls', ['t', 't']),
                             ('raw_gateway_response_sha256', None), ('session', 'other')]:
            with self.subTest(field=field, value=value):
                bad = dict(old, **{field: value})
                self.assertIsNone(packet([bad]))
                self.assertEqual(source([bad]), {})
        for field in ('controller_request', 'start', 'end', 'message_ids', 'calls'):
            with self.subTest(missing=field):
                bad = dict(old)
                del bad[field]
                self.assertIsNone(packet([bad]))
                self.assertEqual(source([bad]), {})
        self.assertIsNone(packet([old, dict(old, status=400)]))
        self.assertEqual(source([old, dict(old, status=400)]), {})
        missing_session = dict(old)
        del missing_session['session']
        self.assertIsNone(packet([old, missing_session]))
        self.assertEqual(source([old, missing_session]), {})
        for incoming in (dict(packet_wire, start=None), dict(packet_wire, start='01'),
                         dict(packet_wire, end='02'), dict(packet_wire, session='other'),
                         dict(packet_wire, controller_request='request1'), dict(packet_wire, error='failed')):
            self.assertIsNone(packet([old], incoming))
        for incoming in (dict(source_wire, start=None), dict(source_wire, start='01'),
                         dict(source_wire, end='02'), dict(source_wire, session='other'),
                         dict(source_wire, controller_request='request1'), dict(source_wire, error='failed')):
            self.assertEqual(source([old], incoming), {})
        malformed = [dict(type='function_call', call_id='t', name='read_file',
                          namespace='mcp__workspace', arguments={1: 'bad'})]
        self.assertEqual(list(receipt_reads.read_pairs('codex', malformed)), [])
        for client, record in [('agy', {'parts': 1}), ('claude', {'content': 1}),
                               ('dsh', {'tool_calls': 1})]:
            self.assertEqual(list(receipt_reads.read_pairs(client, [record])), [])
        dsh = [dict(role='assistant', tool_calls=[dict(id='t', type='function',
                    function=dict(name='read', arguments='{"file_path":"/job/packet.txt"}'))]),
               dict(role='tool', tool_call_id='t', content='x'),
               dict(role='assistant', tool_calls=[dict(id='t', function=None)])]
        self.assertEqual(list(receipt_reads.read_pairs('dsh', dsh)), [])

    def test_delivery_origin_must_be_unambiguous(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            key = 'abcdef123456'
            draft = b'{"edits":[]}'
            patch = b'patch\n'
            report_text = b'report\n'
            report = dict(check_id=key, ready=True, apply_ok=True, draft_sha256=sha(draft),
                          report_sha256=sha(report_text), ordered_sha256=[sha(patch)])
            stage = root / 'preflight' / key
            (stage / 'patches').mkdir(parents=True)
            (stage / 'report.json').write_text(json.dumps(report))
            (stage / 'draft.txt').write_bytes(draft)
            (stage / 'report.md').write_bytes(report_text)
            (stage / 'patches' / '1.patch').write_bytes(patch)
            old = origin('t')
            last = dict(session='s', status=200, start='03', receipt_only=True, calls=[],
                        message_ids=['m2'], tools=codex_pair('t', 'native_delivery',
                        {'draft_json': draft.decode()}, json.dumps(report)))
            answer = json.dumps({'check_id': key})
            def bind(records):
                return delivery_ack.bind(root, '/job', 'codex', 's', report, records, answer)
            self.assertTrue(bind([old, last])['verified'])
            for field, value in [('controller_request', ''), ('controller_request', None),
                                 ('message_ids', [None]), ('message_ids', 'm'), ('start', ''),
                                 ('start', '04'), ('end', ''), ('end', '04'), ('end', 2), ('calls', None)]:
                with self.subTest(field=field, value=value):
                    self.assertFalse(bind([dict(old, **{field: value}), last])['bound'])
            for field in ('controller_request', 'start', 'end', 'message_ids', 'calls'):
                bad = dict(old)
                del bad[field]
                self.assertFalse(bind([bad, last])['bound'])
            for target in (dict(last, receipt_only='false'), dict(last, start=None), dict(last, start='01'), dict(last, end='02'),
                           dict(last, message_ids=[None]), dict(last, controller_request='request1')):
                self.assertFalse(bind([old, target])['bound'])
            self.assertFalse(bind([dict(old, calls=['t', 't']), last])['bound'])
            self.assertFalse(bind([old, old, last])['bound'])
            self.assertFalse(bind([dict(old, session='other'), last])['bound'])
            changed = copy.deepcopy(last)
            changed['tools'][1]['output'][1]['text'] = json.dumps(dict(report, ready=False))
            self.assertFalse(bind([old, changed])['bound'])
            changed = copy.deepcopy(last)
            changed['tools'].append(dict(type='function_call_output', call_id='t', output=None))
            self.assertFalse(bind([old, changed])['bound'])
            self.assertFalse(delivery_ack.bind(root, '/job', 'codex', 's', report,
                                               [old, last], key)['verified'])
            (stage / 'patches' / '1.patch').write_bytes(b'changed\n')
            self.assertFalse(bind([old, last])['bound'])

    def test_all_native_views_require_full_content(self):
        text = 'alpha\nbeta\n'
        host = '/job/packet.txt'
        views = {
            'codex': [dict(type='input_text', text='Wall time: 0.1 seconds\nOutput:'), dict(type='input_text', text=text)],
            'agy': {'output': 'Showing lines 1-2 of 2\nalpha\nbeta'},
            'opencode': f'<path>{host}</path>\n<type>file</type>\n<content>\n1: alpha\n2: beta\n\n(End of file - total 2 lines)\n</content>',
            'dsh': f'<path>{host}</path>\n<type>file</type>\n<content>\n1: alpha\n2: beta\n\n(End of file - total 2 lines)\n</content>',
            'claude': '1\talpha\n2\tbeta\n3\t',
            'zcode': '1\talpha\n2\tbeta\n3\t',
            'kimi': '1\talpha\n2\tbeta\n<system>2 lines read from file starting from line 1. Total lines in file: 2. Requested range complete. Effective max_chars: 100. End of file reached.</system>',
        }
        for client, body in views.items():
            with self.subTest(client=client):
                self.assertTrue(packet_read.view_matches(client, text, '/job', body))
                self.assertFalse(packet_read.view_matches(client, 'alpha\nchanged\n', '/job', body))
