# SPDX-License-Identifier: MulanPSL-2.0
"""The snapshot entry must never become a fallback from a full project."""
import re, unittest
from pathlib import Path

root = Path(__file__).resolve().parents[1]
leader = (root / 'agents/ub-leader.md').read_text(encoding='utf8')
docs = root / 'skills/ub-workflow'
stages = (docs / 'leader-stages.md').read_text(encoding='utf8')


class ProjectScope(unittest.TestCase):
    def test_route_before_project_work(self):
        entry = leader.split('## 完整工程入口\n', 1)[1].split('## 测试/验证状态语义', 1)[0]
        for constraint in ('除事先明确限定为单人只读快照提案的任务外', '启动任何工程工作前',
                           '必须先完整读取并遵守 `skills/ub-workflow/leader-stages.md`',
                           '缺失该文件时停止完整工程流程', '不得因缺少文件、人员、工具、权限或额度而自行切换流程'):
            self.assertIn(constraint, entry)
        for section in ('职责范围', '执行时加载'):
            self.assertIn(section, entry)
            self.assertEqual(stages.count('## ' + section + '\n'), 1)
            self.assertLess(stages.index('## ' + section), stages.index('## 输入契约'))
            self.assertNotIn('## ' + section + '\n', leader)

    def test_dispatch_and_prohibited_actions_remain_binding(self):
        duties = stages.split('## 职责范围\n')[1].split('## 执行时加载')[0]
        for name in ('ub-design', 'ub-develop', 'ub-ut', 'ub-review', 'ub-verify'):
            self.assertIn('dispatch ' + name, duties.split('### 不负责')[1])
        self.assertIn('resume ub-develop', duties)
        limits = leader.split('## 核心禁止行为')[1].split('执行报告必须')[0]
        self.assertEqual([int(i) for i in re.findall(r'^(\d+)\. ', limits, re.M)], list(range(1, 24)))
        self.assertIn('不得调用 skill 工具加载"执行时加载"清单', limits)
        self.assertIn('skills/ub-workflow/leader-stages.md', limits)
        self.assertNotIn('见上方表格', limits)

    def test_runtime_protocol_inventory(self):
        inventory = stages.split('## 执行时加载\n', 1)[1].split('## 输入契约')[0]
        files = re.findall(r'^\| `skills/ub-workflow/([a-z-]+\.md)` \|', inventory, re.M)
        expected = ['routing', 'workflow-gates', 'dispatch-protocol', 'change-workspace',
                    'closeout-protocol', 'closeout-checklist', 'archive-protocol', 'knowledge-promotion', 'explore-protocol']
        self.assertEqual(files, [name + '.md' for name in expected])
        for name in files:
            self.assertTrue((docs / name).is_file(), name)

    def test_snapshot_keeps_common_obligations(self):
        for constraint in ('禁止用占位内容测试写入', '不代表只读快照不可查', '## 字段透传边界',
                           '## 测试/验证状态语义', '不得事后给旧报告补签',
                           '不能反复发送相同无效参数', 'Keep proposed tests separate from actual results.'):
            self.assertIn(constraint, leader)
        self.assertNotIn('## 测试/验证状态语义', stages)
        self.assertNotIn('## 核心禁止行为', stages)


if __name__ == '__main__':
    unittest.main()
