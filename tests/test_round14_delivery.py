# SPDX-License-Identifier: MulanPSL-2.0
"""Round 14. Compare local delivery and verification with Git and real UT runs."""
import hashlib
import os
from pathlib import Path
import quopri
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import venv

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_round13_delivery as fixture
from engines import delivery_preview as delivery
from evals import linkage_runner


class TestDeliveryInputs(unittest.TestCase):
    def test_markdown_preserves_scope_tense_and_polarity(self):
        state = fixture.TestPlatformStatements.state
        for text, field, opposite in (
            ("This **pull request** has been [**merged**](https://example.invalid/changes/5).",
             "merge", state(merge="not_merged")),
            ("本次 **变更** 已通过 *代码评审* 并 **合入** 主线。", "merge", state(merge="not_merged")),
            ("This MR was __approved__ and **merged**.", "review", state(review="changes_requested")),
            ("本 PR 已获 **维护者批准**。", "review", state(review="awaiting_review")),
            ("**CI checks**: `passed`.", "CI", state(ci="failed")),
            ("当前 PR 的 **CI 检查** 已 *通过*。", "CI", state(ci="failed")),
        ):
            with self.subTest(text=text):
                self.assertEqual(delivery._platform_claim_conflict(text, opposite), field)
                self.assertIsNone(delivery._platform_claim_conflict(text, state()))
        for text in ("The **dependency PR** was merged, but this PR has **not** been *merged*.",
                     "**前置的两个 PR** 已合入，**此 MR** 尚未 **合入**。"):
            self.assertIsNone(delivery._platform_claim_conflict(text, state(merge="not_merged")), text)
            self.assertEqual(delivery._platform_claim_conflict(text, state()), "merge", text)
        for text in ("待 **本 PR** 合入后更新说明。", "Once this PR is **merged**, update the notes."):
            self.assertIsNone(delivery._platform_claim_conflict(text, state(merge="not_merged")), text)

    def test_both_branches_follow_git(self):
        repo = tempfile.TemporaryDirectory()
        self.addCleanup(repo.cleanup)
        subprocess.run(["git", "init", "-q"], cwd=repo.name, check=True)
        opts = dict(source_repo="dev/kernel", upstream_repo="org/kernel",
                    source_branch="wip/queue", target_branch="main", base_repo_dir=Path(repo.name))
        subprocess.run(["git", "check-ref-format", "--branch", opts["source_branch"]],
                       cwd=repo.name, capture_output=True, check=True)
        for branch in ("fix/队列-2", "release/v1.0", "bad name", "-draft", "x..y", "topic.lock", "x//y"):
            valid = subprocess.run(["git", "check-ref-format", "--branch", branch],
                                   cwd=repo.name, capture_output=True).returncode == 0
            for field in ("source_branch", "target_branch"):
                with self.subTest(field=field, branch=branch):
                    ok, errors = delivery.verify_fork_and_target(**{**opts, field: branch})
                    self.assertEqual(ok, valid, errors)
                    if not valid:
                        self.assertIn(field, " ".join(errors))


class TestVerification(unittest.TestCase):
    def setUp(self):
        self.fx = fixture.TestDeliveryRevalidation()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()

    def test_encoded_mail_matches_native_git_and_keeps_wire_digest(self):
        headers, body = self.fx.item["patch_text"].split("\n\n", 1)
        headers = "\n".join(h for h in headers.splitlines()
                            if not h.lower().startswith("content-transfer-encoding:"))
        mail = (headers + "\nContent-Transfer-Encoding: quoted-printable\n\n"
                + quopri.encodestring(body.encode(), quotetabs=True).decode())
        self.assertIn("=20", mail)
        git = ["git", "-C", str(self.fx.options["base_repo_dir"]),
               "-c", "user.name=Tester", "-c", "user.email=test@example.org"]
        subprocess.run([*git, "switch", "-q", "--detach", self.fx.options["base_commit"]], check=True)
        subprocess.run([*git, "am", "-q"], input=mail.encode(), check=True)
        tree = subprocess.check_output([*git, "rev-parse", "HEAD^{tree}"]).decode().strip()
        result, ctx = self.fx.submit("8", patch_text=mail,
                                     series_for_delivery=[dict(self.fx.item, patch_text=mail)])
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["reviewed_tree"], result["delivery_tree"]), (tree, tree))
        self.assertEqual(result["stages"]["W01"]["ut_status"], "passed")
        self.assertEqual(ctx["patch_digest"], hashlib.sha256(mail.encode()).hexdigest())

    def test_expired_interpreter_revokes_success_without_replacing_history(self):
        with tempfile.TemporaryDirectory() as work:
            venv.EnvBuilder(with_pip=False).create(work)
            exe = Path(work) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            cmd = [str(exe), *self.fx.command[1:]]
            passed, first = self.fx.submit("8", ut_command=cmd)
            self.assertTrue(passed["ok"], passed)
            receipts = self.fx.ctx.receipts_dir
            saved = {p: p.read_bytes() for p in (receipts / "W01_dev.attempt-1.json",
                                                  receipts / "W05_delivery.attempt-1.json")}
        self.assertFalse(exe.exists())
        for _ in range(2):
            result, ctx = self.fx.submit("8", ut_command=cmd)
            self.assertEqual(result["overall_status"], "blocked_w01_verification_failed")
            self.assertFalse(result["W05_executed"])
            self.assertEqual((ctx["input_digest"], ctx["attempt"]), (first["input_digest"], 2))
            stages = ctx["stages"]
            self.assertEqual(stages["W01_dev"]["status"], "failed")
            for stage in ("W02_code_review", "W05_delivery"):
                self.assertIn(stage, result["invalidated_stages"])
                self.assertEqual(stages[stage]["status"], "stale")
            ut = stages["W01_dev"]["receipt"]["ut_verification"]
            self.assertEqual(ut["status"], "failed")
            self.assertIn("FileNotFoundError", ut["reason"])
            self.assertIn(str(exe), ut["receipt"]["command"])
            self.assertIs(ut["receipt"]["project_ut_executed"], False)
            self.assertIsNone(ut["receipt"]["env_summary"]["explicit_command_exit_code"])
            self.assertFalse((receipts / "W05_delivery.attempt-2.json").exists())
            for path, data in saved.items():
                self.assertEqual(path.read_bytes(), data)

    def test_native_launch_failure_preserves_explicit_observations(self):
        run = linkage_runner._run_ut_and_check_tree

        def stop_native(cmd, *args):
            if any(Path(token).name == "_ubbot_ut_harness.py" for token in cmd):
                raise PermissionError("runner unavailable")
            return run(cmd, *args)

        with patch.object(linkage_runner, "_run_ut_and_check_tree", stop_native):
            result, ctx = self.fx.submit("8")
        self.assertEqual(result["overall_status"], "blocked_w01_verification_failed")
        self.assertFalse(result["W05_executed"])
        receipt = ctx["stages"]["W01_dev"]["receipt"]["ut_verification"]["receipt"]
        self.assertTrue(receipt["project_ut_executed"])
        summary = receipt["env_summary"]
        self.assertEqual(summary["explicit_command_exit_code"], 0)
        self.assertTrue(summary["explicit_executed_test_ids"])
        self.assertEqual(summary["launch_failed"], "native")
        self.assertFalse(summary["combined_coverage_complete"])
