# SPDX-License-Identifier: MulanPSL-2.0
"""Hints may reflect the live session only. All tool and material gates remain authoritative."""
from types import SimpleNamespace
from pathlib import Path
import hashlib, json, tempfile, unittest, runpy, copy

api = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'evals/cannbot/native_catalog.py'))
notice, paths = api['closed_source_notice'], api['deferred_role_paths']


class Transitions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.flow = SimpleNamespace(w='W01', enabled=False, client='dsh', sid='example', d=self.base)
        self.meta = dict(controller_request='a' * 32, session='example', delivery_window=True)
        self.kw = dict(calls=6, turns=2, waiting=False, attempted=False, saved=False)
        self.path = self.base / 'source-closed.json'
        self.state = dict(request='a' * 32, session='example', reason='source_view no longer offered')
        self.path.write_text(json.dumps(self.state), encoding='utf8')

    def test_one_live_transition_both_arms(self):
        for client in ('dsh', 'kimi', 'zcode', 'codex'):
            self.flow.client = client
            for flag in (True, False):
                self.flow.enabled = flag
                meta = dict(self.meta, remaining_role_files=[]) if flag else self.meta.copy()
                before = copy.deepcopy((vars(self.flow), meta, self.kw, self.path.read_bytes()))
                result = notice(self.flow, meta, **self.kw)
                self.assertEqual(result['phase'], 'closed')
                self.assertIn('native_delivery', result['text'])
                self.assertNotIn('source_view', result['text'])
                self.assertEqual(before, (vars(self.flow), meta, self.kw, self.path.read_bytes()))
                self.assertIsNone(notice(self.flow, dict(meta, controller_request='b' * 32), **self.kw))

    def test_wrong_stage_arm_or_namespace(self):
        for key in ('attempted', 'waiting', 'saved', 'calls', 'turns'):
            for value in (True, 0, None):
                self.assertIsNone(notice(self.flow, self.meta, **dict(self.kw, **{key: value})))
        for delta in (dict(client='opencode'), dict(client='claude'), dict(client='agy'), dict(w='W04'),
                      dict(sid='unbound'), dict(enabled=True), dict(enabled=1)):
            self.assertIsNone(notice(SimpleNamespace(**dict(vars(self.flow), **delta)), self.meta, **self.kw))
        for delta in (dict(role_stage_only=True), dict(delivery_window=False), dict(receipt_only=True),
                      dict(bounded_last_window=True), dict(remaining_role_files=['one'])):
            self.assertIsNone(notice(self.flow, dict(self.meta, **delta), **self.kw))

    def test_invalid_missing_and_ambiguous_marker(self):
        for delta in (dict(session='other'), dict(request='b' * 32), dict(reason='exhausted'), dict(unknown=True)):
            self.path.write_text(json.dumps(dict(self.state, **delta)), encoding='utf8')
            self.assertIsNone(notice(self.flow, self.meta, **self.kw))
        for raw in (b'{"session":"other",' + json.dumps(self.state).encode()[1:], b'x', b' ' * 4097):
            self.path.write_bytes(raw)
            self.assertIsNone(notice(self.flow, self.meta, **self.kw))
        self.path.unlink()
        self.assertIsNone(notice(self.flow, self.meta, **self.kw))

    def test_no_reentry_after_submission_or_review(self):
        for name in ('delivery.json', 'preflight/00/report.json'):
            p = self.base / name
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_bytes(b'{}')
            self.assertIsNone(notice(self.flow, self.meta, **self.kw))
            p.unlink()


class ShortRole(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name).resolve()
        digest = lambda value: hashlib.sha256(value).hexdigest()
        self.index = folder / 'role-index.json'
        self.names = ['workflow/manifest.yaml', 'workflow/agent.part001.md', 'workflow/agent.part002.md']
        parts = dict(zip(self.names, [b'one', b'two', b'three']))
        docs = {}
        for name, members in (('manifest.yaml', self.names[:1]), ('agent.md', self.names[1:])):
            data = b''.join(parts[key] for key in members)
            docs[name] = dict(paths=members, sha256=digest(data), size=len(data))
        self.data = dict(session='here', documents=docs, hashes={key: digest(raw) for key, raw in parts.items()})
        self.index.write_text(json.dumps(self.data), encoding='utf8')
        role = SimpleNamespace(parts=parts, index=lambda: self.data, session='here', home=str(folder), client='codex')
        self.flow = SimpleNamespace(role_docs=role, read_paths=[str(folder / name) for name in self.names],
                                    client='codex', w='W01', enabled=True, sid='here', d=folder)
        self.m = dict(session='here', deferred_public_input=True, role_stage_only=True, delivery_window=False,
                      remaining_role_files=self.names.copy())
        self.opts = dict(waiting=True, saved=False, attempted=False)
        guide = api['role_continuity'](self.flow, self.m, **self.opts)
        self.m['role_continuity'] = dict(phase='reading', sha256=digest(guide['text'].encode()))
        self.s = ('当前仅完成工作流文件读取。请立即在一个工具轮次读取 workflow/manifest.yaml 和 workflow/agent.md。'
                  '禁止读取工程路径或执行命令。读取后会提供完整题面和工程摘录。不需要说明。 ' + guide['text'])

    def test_only_real_still_pending_paths(self):
        for i in range(3):
            self.m['remaining_role_files'] = self.names[i:]
            before = copy.deepcopy((self.data, self.m, self.flow.role_docs.parts))
            action = paths(self.flow, self.m, self.s, **self.opts)
            self.assertEqual(action['count'], 3 - i)
            self.assertNotIn('workflow/agent.md', action['text'])
            for key in self.names:
                self.assertEqual(action['text'].count(key), int(key in self.names[i:]))
            self.assertEqual(before, (self.data, self.m, self.flow.role_docs.parts))
            self.assertEqual(list(self.flow.d.iterdir()), [self.index])

    def test_only_declared_prompt_and_roles(self):
        for delta in (dict(deferred_public_input=False), dict(role_stage_only=False), dict(role_continuity={}),
                      dict(session='away'), dict(receipt_only=True), dict(delivery_window=True)):
            self.assertIsNone(paths(self.flow, dict(self.m, **delta), self.s, **self.opts))
        for altered in (self.s + '\n', 'other' + self.s, self.s + '<public_input>'):
            self.assertIsNone(paths(self.flow, self.m, altered, **self.opts))
        for label in ('waiting', 'attempted', 'saved'):
            self.assertIsNone(paths(self.flow, self.m, self.s, **dict(self.opts, **{label: not self.opts[label]})))
        for pending in ([], ['../outside'], self.names[::-1], self.names + self.names[:1], ['workflow/agent.md']):
            self.assertIsNone(paths(self.flow, dict(self.m, remaining_role_files=pending), self.s, **self.opts))

    def test_changed_bytes_wrong_session_and_foreign_paths(self):
        self.flow.role_docs.session = 'other'
        self.assertIsNone(paths(self.flow, self.m, self.s, **self.opts))
        self.flow.role_docs.session = 'here'
        self.flow.read_paths.reverse()
        self.assertIsNone(paths(self.flow, self.m, self.s, **self.opts))
        self.flow.read_paths.reverse()
        self.flow.role_docs.parts[self.names[2]] += b'extra'
        self.assertIsNone(paths(self.flow, self.m, self.s, **self.opts))

    def test_never_use_missing_or_conflicting_index(self):
        self.index.write_bytes(b'{"session":"x",' + json.dumps(self.data).encode()[1:])
        self.assertIsNone(paths(self.flow, self.m, self.s, **self.opts))
        self.index.write_bytes(b'{}')
        self.assertIsNone(paths(self.flow, self.m, self.s, **self.opts))
        self.index.unlink()
        self.assertIsNone(paths(self.flow, self.m, self.s, **self.opts))


if __name__ == '__main__':
    unittest.main()
