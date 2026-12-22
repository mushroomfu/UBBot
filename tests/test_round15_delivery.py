# SPDX-License-Identifier: MulanPSL-2.0
"""A delivery statement must agree with the current head, including merge polarity."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engines.delivery_preview import _platform_claim_conflict, evaluate_platform_state


def state(merged, review="approved"):
    events = [dict(commit="old", kind="merge", status="merged"),
              dict(commit="tip", kind="ci", status="passed"),
              dict(commit="tip", kind="review", status=review)]
    if merged:
        events.append(dict(commit="tip", kind="merge", status="merged"))
    return evaluate_platform_state(current_head_commit="tip", platform_events=events)


class TestDeliveryClaims(unittest.TestCase):
    def assert_merge(self, claim, value):
        for merged in (False, True):
            expected = "merge" if value is not None and merged != value else None
            self.assertEqual(_platform_claim_conflict(claim, state(merged)), expected)

    def test_approval_is_independent_of_merge_tense(self):
        waiting = state(False, "awaiting_review")
        for text in ("本 PR 已通过评审并将合入。", "This PR was approved and will be merged."):
            self.assertEqual(_platform_claim_conflict(text, waiting), "review", text)
        self.assertIsNone(_platform_claim_conflict("若本 PR 通过评审并合入，请通知。", waiting))

    def test_completed_merge_requires_current_evidence(self):
        for claim in (
            "**PR status**: **merged**",
            "__Merge_state__ ＝ `MERGED`",
            "[Pull request state](#details)：*merged*",
            "PR status — “merged”",
            "该 MR 的合入状态为已合入。",
            "This PR has been approved and **merged** to OLK-6.6.",
            "This change was approved, then officially merged.",
            "The patch was reviewed, approved & merged into main.",
            "本 PR 已经通过人工评审，合入了主线。",
            "此 MR 获得了批准，随后由维护者并入稳定分支。",
            "这组补丁通过了代码评审、正式合入主线。",
            "维护者已经将本次变更合入主干。",
            "前置 PR 已获批，本 PR 也合入主线了。",
            "The prerequisite PR was merged, and so was this PR.",
            "前置 PR 已合入，本 PR 也是。",
            "本 PR 和前置 PR 均已通过评审并合入。",
            "This PR and the prerequisite PR have been approved and merged.",
            "本 PR 已合入，将在下周发布。",
        ):
            with self.subTest(claim=claim):
                self.assert_merge(claim, True)

    def test_open_status_does_not_invent_a_merge(self):
        for claim in (
            "**PR state:** __not_merged__",
            "`merge-status`: not yet merged",
            "本 PR 依赖的前置 PR 已合入，本 PR 尚未合入。",
            "本次变更所依赖的补丁已经获批并合入，而该 MR 仍等待合入。",
            "本 PR 已通过评审并未合入。",
            "The prerequisite PR was merged, but this PR hasn't been merged.",
            "This PR was approved and has **not** yet been merged.",
        ):
            with self.subTest(claim=claim):
                self.assert_merge(claim, False)

    def test_no_merge_assertion(self):
        for claim in (
            "本 PR 已通过人工评审并将合入主线。",
            "本 PR 已通过评审并会合入目标分支。",
            "本 PR 待人工评审通过并合入主线。",
            "此 MR 已获批，随后将由维护者合入目标分支。",
            "本 PR 已经通过评审，合入主线后再发布。",
            "如果本次变更已通过评审并合入，请关闭跟踪单。",
            "前置 PR 已合入，本 PR 计划下周合入。",
            "本 PR 依赖的前置 PR 已获批，随后合入了主线。",
            "本 PR 依赖的补丁已合入，本 PR 已通过审批。",
            "The change that this PR depends on was approved and merged.",
            "This PR has been approved, and its dependency has been merged.",
            "After this PR has been merged, publish the release notes.",
            "This PR is approved and will be **merged** to main.",
            "This PR will be reviewed, approved and merged.",
            "Once this PR is approved and merged, publish the release notes.",
            "If **PR status** is **merged**, close the ticket.",
            "Has this PR been merged into OLK-6.6?",
            "本 PR 已合并了两个队列。",
        ):
            with self.subTest(claim=claim):
                self.assert_merge(claim, None)
