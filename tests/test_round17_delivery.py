# SPDX-License-Identifier: MulanPSL-2.0
"""Preserve the preview's subject and predicate order across embedded clauses."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engines.delivery_preview import _platform_claim_conflict, _platform_claims, evaluate_platform_state


class TestDeliveryClaims(unittest.TestCase):
    def assert_merge(self, text, value):
        for merged in (False, True):
            events = [
                dict(commit="old", kind="merge", status="merged" if not merged else "not_merged"),
                dict(commit="tip", kind="review", status="approved"),
                dict(commit="tip", kind="ci", status="passed"),
            ]
            if merged:
                events.append(dict(commit="tip", kind="merge", status="merged"))
            state = evaluate_platform_state(current_head_commit="tip", platform_events=events)
            expected = "merge" if value is not None and value != merged else None
            self.assertEqual(_platform_claim_conflict(text, state), expected, (text, merged))

    def test_parentheses_stay_between_the_surrounding_predicates(self):
        for text in (
            "Step 3 (rev-302): 评审通过（本 PR 尚未合入），Step 4 (rev-302): 本 PR 已合入。",
            "Step 3 (rev-302): 评审通过（本 PR 尚未合入（前置 PR 已合入）），Step 4 (rev-302): 本 PR 已合入。",
            "Step 3 (rev-302): This PR was approved (this PR is not yet merged), "
            "Step 4 (rev-302): This PR was merged.",
        ):
            with self.subTest(text=text):
                self.assertEqual(list(_platform_claims(text)), [
                    ("review", True), ("merge", False), ("merge", True)
                ])

    def test_interrupting_subject_does_not_replace_the_outer_one(self):
        self.assert_merge("前置 PR 已获批（本 PR 尚未合入），随后合入了主线。", False)
        self.assert_merge("本 PR 已获批（前置 PR 尚未合入），随后合入了主线。", True)

    def test_main_clause_reports_completion(self):
        for text in (
            "本 PR 在前置 PR 合入后已合入主线。",
            "本 PR 已在前置 PR 合入之后由维护者合入主线。",
            "此 MR 在依赖补丁获批并合入上游分支后已经并入主干。",
            "在前置 PR 合入后，本 PR 已合入主线。",
            "本 PR 在前置 PR 合入后通过了评审并合入主线。",
            "This PR, after the prerequisite PR was merged, has been merged into main.",
            "This change has, after the prerequisite was approved, been merged.",
            "This PR was approved and, after the dependency PR was merged, merged last night.",
            "After the dependency PR was merged, this PR was also merged.",
            "This PR, following the merge of the prerequisite PR, was merged yesterday.",
            "前置 PR 在本 PR 已合入后尚未合入。",
            "The prerequisite PR was approved after this PR was merged.",
        ):
            with self.subTest(text=text):
                self.assert_merge(text, True)

    def test_main_clause_denies_completion(self):
        for text in (
            "本 PR 在前置 PR 合入后尚未合入。",
            "本 PR 在依赖 PR 已合入后尚未由维护者合并。",
            "本 PR 在前置 PR 合入后，仍未合入。",
            "This PR, after the prerequisite PR was merged, has not yet been merged.",
            "This PR has not been merged after the prerequisite PR was merged.",
            "After the dependency has been merged, this PR is still awaiting merge.",
        ):
            with self.subTest(text=text):
                self.assert_merge(text, False)

    def test_dependency_does_not_lend_a_merge_to_the_main_clause(self):
        for text in (
            "本 PR 在前置 PR 合入后将合入主线。",
            "本 PR 在前置 PR 已合入后计划合入目标分支。",
            "本 PR 在前置 PR 合入后可以合入目标分支。",
            "本 PR 在前置 PR 合入后已通过人工评审。",
            "若本 PR 在前置 PR 合入后已合入，请发布。",
            "本 PR 依赖的前置 PR 已合入。",
            "前置 PR 在本 PR 合入后将合入。",
            "This PR, after the prerequisite PR was merged, will be merged tomorrow.",
            "This PR will be merged once the prerequisite PR has been merged.",
            "This PR was approved after the prerequisite PR was merged.",
            "If this PR, after the prerequisite PR was merged, was merged, close the ticket.",
            "The prerequisite PR that this PR depends on has been merged.",
            "The prerequisite PR will be merged once this PR is merged.",
        ):
            with self.subTest(text=text):
                self.assert_merge(text, None)
