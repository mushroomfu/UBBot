# SPDX-License-Identifier: MulanPSL-2.0
"""Current-PR statements and delivery evidence across verification retries."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engines.delivery_preview import _platform_claim_conflict, evaluate_platform_state
from engines.execution_context import ExecutionContext
from evals.linkage_runner import run_end_to_end_linkage


class TestPlatformStatements(unittest.TestCase):
    @staticmethod
    def state(ci="passed", review="approved", merge="merged"):
        return evaluate_platform_state(
            current_head_commit="tip",
            platform_events=[dict(commit="tip", kind=kind, status=status)
                             for kind, status in (("ci", ci), ("review", review), ("merge", merge))],
        )

    def test_each_coordinated_status_is_checked(self):
        for statement in (
            "此 MR 已经通过 CI 检查、获得两位维护者的批准并于上周五合并。",
            "当前变更已通过 CI 和人工评审，并由项目负责人并入主线。",
            "本 PR 与前置的三个 PR 均通过了 CI、代码评审并在当日合入。",
            "本 PR 的 CI 测试已于今日通过，评审已通过，已在 2026-05-07 合入。",
            "CI checks have passed and this pull request has been approved and merged yesterday.",
            "This PR has since been approved and has been merged. CI passed.",
        ):
            with self.subTest(statement=statement):
                self.assertIsNone(_platform_claim_conflict(statement, self.state()))
                for field, state in (("CI", self.state(ci="failed")),
                                     ("review", self.state(review="changes_requested")),
                                     ("merge", self.state(merge="not_merged"))):
                    self.assertEqual(_platform_claim_conflict(statement, state), field)

    def test_other_subjects_and_pending_actions(self):
        waiting = self.state("failed", "awaiting_review", "not_merged")
        for prefix in ("前置的 3 个 PR 均已通过评审并合入，", "相关的两份补丁已由负责人合并，",
                       "The prerequisite PRs were approved and merged, but "):
            with self.subTest(prefix=prefix):
                self.assertIsNone(_platform_claim_conflict(prefix + "该 MR 尚未获批。", waiting))
                for statement, field in (("此 MR 的 CI 检查已通过。", "CI"),
                                         ("本次变更已获代码所有者批准。", "review"),
                                         ("当前 PR 也已于昨天上午合入。", "merge")):
                    self.assertEqual(_platform_claim_conflict(prefix + statement, waiting), field)
        for neutral in ("此 MR 将于今日合入。", "请于今天合入此变更。", "待 CI 检查通过后再申请批准。",
                        "本次变更合并了两个队列。", "前置 PR 与关联 PR 均已获批并已合入。",
                        "If CI passed and this PR was approved, please merge it.",
                        "This PR will be approved and merged tomorrow."):
            self.assertIsNone(_platform_claim_conflict(neutral, waiting), neutral)
        pending = "此 MR 已由负责人批准但尚未合入。"
        self.assertIsNone(_platform_claim_conflict(pending, self.state(merge="not_merged")))
        self.assertEqual(_platform_claim_conflict(pending, self.state()), "merge")
        completed = "此变更已完成代码评审并合入。"
        self.assertEqual(_platform_claim_conflict(completed, waiting), "merge")
        self.assertIsNone(_platform_claim_conflict(completed, self.state(review="awaiting_review")))


class TestDeliveryRevalidation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        repo = root / "queue"
        repo.mkdir()

        def git(*args):
            return subprocess.check_output(
                ["git", "-C", str(repo), "-c", "user.name=Kim", "-c", "user.email=kim@example.org",
                 "-c", "core.autocrlf=false", *args]).decode()

        git("init", "-q")
        # The linkage runner anchors its default W03 finding at driver.c:1.
        source = repo / "driver.c"
        source.write_bytes(b"int depth(void) { return 2; }\n")
        # The explicit command and automatic discovery must cover the same test.
        (repo / "test_depth.py").write_bytes(
            b"import os, unittest\nfrom pathlib import Path\n"
            b"class Depth(unittest.TestCase):\n"
            b"    def test_depth(self):\n"
            b"        expected = os.environ['EXPECTED_QUEUE_DEPTH']\n"
            b"        self.assertIn('return ' + expected + ';', Path('driver.c').read_text())\n")
        git("add", ".")
        git("commit", "-qm", "Base")
        base = git("rev-parse", "HEAD").strip()
        source.write_bytes(b"int depth(void) { return 8; }\n")
        git("commit", "-qam", "fix(queue): select depth\n\nUse eight slots.\n\nSigned-off-by: Kim <kim@example.org>")
        mail = git("format-patch", "--stdout", "-1")
        self.item = dict(patch_id="queue", patch_text=mail)
        self.ctx = ExecutionContext(root / "state" / "driver", "depth")
        self.command = [sys.executable, "-B", "-m", "unittest", "test_depth"]
        self.options = dict(
            state_root=root / "state", project_name="driver", change_id="depth",
            base_repo_dir=repo, base_commit=base, patch_text=mail, series_for_delivery=[self.item],
            source_repo="kim/kernel", source_branch="queue-depth", upstream_repo="openeuler/kernel",
            target_branch="OLK-6.6", pr_title="Adjust depth", pr_purpose="Use eight slots.",
            initial_symptom={"module": "queue"}, requested_artifacts=["trace"],
            oracle_materials={"trace": {"simulated": True, "root_cause_signal": "queue depth"}},
            recheck_requested=False, ut_command=self.command,
        )

    def submit(self, expected, **changes):
        before = os.environ.get("EXPECTED_QUEUE_DEPTH")
        try:
            os.environ["EXPECTED_QUEUE_DEPTH"] = expected
            result = run_end_to_end_linkage(**{**self.options, **changes})
        finally:
            if before is None:
                del os.environ["EXPECTED_QUEUE_DEPTH"]
            else:
                os.environ["EXPECTED_QUEUE_DEPTH"] = before
        return result, self.ctx.load()

    def test_failed_revalidation_and_new_inputs(self):
        success, first = self.submit("8")
        self.assertTrue(success["ok"], success)
        original = self.ctx.receipts_dir / "W05_delivery.attempt-1.json"
        saved = original.read_bytes()
        verbose = self.command + ["-v"]
        for attempt, changes in (
            (2, {}), (2, {}),  # same command, new failure, then identical rejection
            (3, dict(ut_command=verbose)),
            (4, dict(ut_command=self.command, series_for_delivery=[dict(self.item, patch_id="new")])),
        ):
            with self.subTest(attempt=attempt):
                result, ctx = self.submit("9", **changes)
                self.assertEqual(result["overall_status"], "blocked_w01_verification_failed")
                self.assertEqual(result["stages"]["W01"]["ut_status"], "failed")
                ut = ctx["stages"]["W01_dev"]["receipt"]["ut_verification"]["receipt"]
                self.assertIn("AssertionError", ut["stderr_tail"])
                self.assertFalse(result["W05_executed"])
                self.assertIn("W05_delivery", result["invalidated_stages"])
                self.assertEqual(ctx["attempt"], attempt)
                self.assertEqual(ctx["input_digest"] == first["input_digest"], attempt == 2)
                self.assertEqual(ctx["stage_input_digests"] == first["stage_input_digests"], attempt != 4)
                old = ctx["stages"]["W05_delivery"]
                self.assertEqual((old["status"], old["previous_status"], old["attempt"]), ("stale", "passed", 1))
                self.assertFalse((self.ctx.receipts_dir / f"W05_delivery.attempt-{attempt}.json").exists())
        restored, latest = self.submit("8")
        self.assertTrue(restored["ok"], restored)
        self.assertEqual(latest["stages"]["W05_delivery"]["attempt"], 5)
        self.assertEqual(latest["input_digest"], first["input_digest"])
        self.assertEqual(original.read_bytes(), saved)

    def test_failed_independent_recheck_revokes_prior_delivery(self):
        success, first = self.submit("8", recheck_requested=True)
        self.assertTrue(success["ok"], success)
        verdicts = first["stages"]["W03_recheck"]["receipt"]["verdicts"]
        incomplete = {item["finding_id"]: {} for item in verdicts}
        result, current = self.submit("8", recheck_requested=True, recheck_materials=incomplete)
        self.assertEqual(result["overall_status"], "blocked_w03_recheck_failed")
        self.assertFalse(result["W05_executed"])
        self.assertEqual(result["invalidated_stages"], ["W05_delivery"])
        self.assertEqual(current["stages"]["W03_recheck"]["status"], "failed")
        self.assertEqual(current["stages"]["W05_delivery"]["status"], "stale")
        self.assertEqual(current["attempt"], 2)

    def test_repeated_delivery_mismatch_keeps_one_attempt(self):
        different = dict(self.item, patch_text=self.item["patch_text"].replace("return 8;", "return 5;"))
        for _ in range(2):
            result, ctx = self.submit("8", series_for_delivery=[different])
            self.assertEqual(result["overall_status"], "blocked_unreviewed_delivery_mismatch")
            self.assertFalse(result["W05_executed"])
            self.assertIn("W02_code_review", result["stale_blockers"])
            self.assertEqual((ctx["attempt"], ctx["previous_input_digests"]), (1, []))
