# SPDX-License-Identifier: MulanPSL-2.0
"""Round 11. Local delivery evidence must match the reviewed input and current PR."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engines import delivery_preview as delivery


class TestDeliveryPreview(unittest.TestCase):
    def test_original_author_and_chain_are_preserved_on_every_child(self):
        author = "王一 <one@example.org>"
        second = "Integrating Dev <two@example.org>"
        third = "Release Dev <three@example.org>"

        def patch(sender, *signers):
            return ("From: " + sender + "\nSubject: [PATCH] update\n\nChange.\n\n"
                    + "".join(f"Signed-off-by: {s}\n" for s in signers)
                    + "---\n file | 1 +\ndiff --git a/file b/file\n")

        original = delivery.reviewed_attribution(patch(author, author, second))
        encoded = "=?utf-8?b?546L5LiA?= <one@example.org>"
        series = [{"patch_id": "a", "patch_text": patch(encoded, author, third, second)},
                  {"patch_id": "b", "patch_text": patch(author, author, second)}]
        self.assertEqual(original["author"], author)
        self.assertEqual(delivery.split_attribution_errors(original, series), [])
        for other in [patch(third, author, second), patch(author, second, author),
                      patch(author, author) + f"Signed-off-by: {second}\n",
                      patch(author, author, second).replace("Change.", "From: " + third + "\n\nChange.")]:
            series[1]["patch_text"] = other
            self.assertEqual(len(delivery.split_attribution_errors(original, series)), 1)

    def test_series_contract(self):
        first = {"patch_id": "a", "patch_text": "p"}
        last = {"patch_id": "b", "depends_on": ["a"], "patch_text": "q"}
        self.assertFalse(delivery.validate_delivery_series([first, last], True))
        for items in ([], [None], [first, first], [dict(first, patch_id=" ")],
                      [dict(first, patch_text="")], [first, dict(last, depends_on="a")],
                      [first, dict(last, depends_on=["b"])], [last, first],
                      [first, dict(last, depends_on=["a", "a"])]):
            self.assertTrue(delivery.validate_delivery_series(items, False))
        for value in ("false", "yes", 1, 0, None):
            self.assertTrue(delivery.validate_delivery_series([first, last], value))

    def test_live_review_distinct_from_old_events(self):
        def state(*prior):
            return delivery.evaluate_platform_state(
                current_head_commit="head",
                platform_events=[dict(commit="base", kind=k, status=v) for k, v in prior]
                + [dict(commit="head", kind="ci", status="passed")])

        prior = ("review", "approved")
        self.assertTrue(state(prior)["stale_approvals_invalidated"])
        for event in (("ci", "passed"), ("review", "changes_requested")):
            self.assertFalse(state(event)["stale_approvals_invalidated"])
        revoked = state(prior, ("review", "changes_requested"))
        self.assertFalse(revoked["stale_approvals_invalidated"])
        self.assertEqual(revoked["stale_prior_commit_events_ignored"], 2)
        self.assertEqual(revoked["overall_state"], "awaiting_review")

    def test_verified_merge_state_and_neutral_purpose(self):
        for claim, merged in (("This PR was merged by a maintainer.", True), ("本 PR 已合入", True),
                              ("This PR was merged after the checks passed.", True),
                              ("This PR is still awaiting merge.", False), ("该补丁尚未合入", False)):
            self.assertTrue(delivery._merge_claim_conflict(claim, not merged))
            self.assertFalse(delivery._merge_claim_conflict(claim, merged))
        for purpose in ("Merge two counters in one pass.", "Do this once the PR is merged.",
                        "本次合并两个配置。", "请勿将本 PR 标为已合入。"):
            self.assertFalse(delivery._merge_claim_conflict(purpose, False))

    def test_replay_uses_only_the_requested_commit_and_preserves_source(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / "项目 with spaces"
            repo.mkdir()

            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", str(repo), "-c", "user.name=Local",
                     "-c", "user.email=local@example.org", *args])

            git("init", "-q")
            file = repo / "data"
            file.write_bytes(b"start\n")
            git("add", "data")
            git("commit", "-qm", "start")
            base = git("rev-parse", "HEAD").decode().strip()
            file.write_bytes(b"end\n")
            git("add", "data")
            patch = git("diff", "--cached").decode()
            target = git("write-tree").decode().strip()
            file.write_bytes(b"local work\n")
            (repo / "notes-local.txt").write_bytes(b"notes\n")
            before = git("status", "--porcelain")
            result = delivery.replay_series_in_isolated_repo(repo, base, [patch])
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["final_tree"], target)
            self.assertEqual(git("status", "--porcelain"), before)
            self.assertEqual(file.read_bytes(), b"local work\n")
            self.assertEqual((repo / "notes-local.txt").read_bytes(), b"notes\n")
