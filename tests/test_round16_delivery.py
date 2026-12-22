# SPDX-License-Identifier: MulanPSL-2.0
"""Check delivery claims against the current head, independent of stale events."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engines.delivery_preview import _platform_claim_conflict, evaluate_platform_state


class TestDeliveryClaims(unittest.TestCase):
    def assert_merge(self, text, value):
        for merged in (False, True):
            events = [
                dict(commit="old", kind="review", status="approved"),
                dict(commit="old", kind="merge", status="not_merged" if merged else "merged"),
                dict(commit="tip", kind="ci", status="passed"),
                dict(commit="tip", kind="review", status="approved"),
            ]
            if merged:
                events.append(dict(commit="tip", kind="merge", status="merged"))
            state = evaluate_platform_state(current_head_commit="tip", platform_events=events)
            self.assertEqual(state["stale_prior_commit_events_ignored"], 2)
            self.assertTrue(state["stale_approvals_invalidated"])
            expected = "merge" if value is not None and value != merged else None
            self.assertEqual(_platform_claim_conflict(text, state), expected, (text, merged))

    def test_current_merge_survives_other_subjects_and_modifiers(self):
        for claim in (
            "本 PR 已合入（前置 PR 也已合入）。",
            "This PR has been approved and **merged** now.",
            "This PR has been merged after the prerequisite PR.",
            "前置 PR 尚未合入（本 PR 已合入）。",
            "本 PR 已通过人工评审（前置 PR 尚未合入）并合入主线。",
            "本 PR 已合入（前置 PR 是否已合入？）。",
            "本 PR（前置 PR 已合入（另一个依赖仍在评审））已合入主线。",
            "This PR (unlike the prerequisite PR) was approved and merged last night.",
            "This change was reviewed, tested and merged without incident.",
            "This pull request was approved, then formally merged earlier this morning.",
            "This PR was approved and merged following the prerequisite PR.",
            "This PR has been merged after the previous change.",
            "本 PR 已合入（上游补丁尚未合入）。",
        ):
            with self.subTest(claim=claim):
                self.assert_merge(claim, True)

    def test_pending_status_belongs_to_its_subject(self):
        for claim in (
            "本 PR 尚未合入（前置 PR 已合入）。",
            "前置 PR 已合入（本 PR 尚未合入）。",
            "本 PR（前置 PR 已合入）仍未合入。",
            "本 PR 尚未合入（依赖项已合入）。",
            "This PR has not been merged (only the dependency has been merged).",
            "This PR (the prerequisite PR was merged) has not been merged.",
            "This PR has been approved but has not yet been merged.",
            "This PR was approved but never merged.",
            "This PR has been approved and merged=false.",
        ):
            with self.subTest(claim=claim):
                self.assert_merge(claim, False)

    def test_no_current_merge_assertion(self):
        for claim in (
            "本 PR（前置 PR 已合入）计划下周合入。",
            "本 PR 已通过人工评审（前置 PR 已合入）并将合入主线。",
            "若本 PR 已合入（前置 PR 也已合入），请更新文档。",
            "前置 PR 已合入（本 PR 合入后再发布）。",
            "本 PR 依赖的前置 PR 已合入（另一个前置 PR 也已合入）。",
            "The prerequisite PR was approved and merged earlier today.",
            "This PR has been approved (the dependency was merged).",
            "The prerequisite was approved and merged earlier today.",
            "The prerequisite PR was merged after this PR.",
            "This PR was approved after the prerequisite PR was merged.",
            "If this PR has been approved and merged now, update the ticket.",
            "If this PR was approved, tested and merged, update the changelog.",
            "This PR will be reviewed, approved and merged tomorrow.",
            "This PR has been approved and will be merged tonight.",
            "This PR was approved and merged files will be checked.",
        ):
            with self.subTest(claim=claim):
                self.assert_merge(claim, None)

    def test_post_merge_instructions_do_not_assert_completion(self):
        for text in (
            "合入目标分支后请关闭跟踪单。",
            "本 PR 合入目标分支后，跟踪单即可关闭。",
            "本 PR 已通过人工评审，合入目标分支后请同步文档。",
            "本 PR 已通过评审，并入上游分支后请关闭工单。",
            "本 PR 已通过评审，合入 OLK-6.6 后再发布。",
            "本 PR 合并到主分支后，计划重新验证。",
            "合入完成后，请通知维护者。",
            "合入目标分支后，再将状态标为已合入。",
            "本 PR 已通过评审，合入主线后，前置 PR 已合入。",
        ):
            with self.subTest(text=text):
                self.assert_merge(text, None)

    def test_post_merge_instructions_preserve_denials(self):
        for text in (
            "本 PR 尚未合入，合入目标分支后请关闭跟踪单。",
            "本 PR 尚未合入，合入目标分支后，跟踪单即可关闭。",
            "本 PR 尚未合入，请在合入目标分支后关闭跟踪单。",
            "本 PR 尚未合入，待合入完成后再关闭跟踪单。",
            "本 PR 尚未合入，合入目标分支后，请将状态改为已合入。",
        ):
            with self.subTest(text=text):
                self.assert_merge(text, False)

    def test_actual_merge_and_completed_follow_up_are_facts(self):
        for text in (
            "本 PR 已合入目标分支，请关闭跟踪单。",
            "本 PR 已通过人工评审并合入目标分支，后续请同步文档。",
            "本 PR 经审核后已合入目标分支。",
            "本 PR 合入目标分支后，跟踪单已经关闭。",
            "本 PR 合入主线后，跟踪单已关闭。",
            "本 PR 合入目标分支后才关闭了跟踪单。",
        ):
            with self.subTest(text=text):
                self.assert_merge(text, True)

    def test_structured_fields_keep_the_host_subject(self):
        for claim, value in (
            ('本 PR（前置 PR 已合入）: {"merged":true}', True),
            ('本 PR（前置 PR 已合入）: {"merge_status":"not_merged"}', False),
            ('前置 PR（本 PR 的依赖）: {"merged":true}', None),
        ):
            with self.subTest(claim=claim):
                self.assert_merge(claim, value)
