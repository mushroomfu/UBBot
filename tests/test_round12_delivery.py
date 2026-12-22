# SPDX-License-Identifier: MulanPSL-2.0
"""Local mail, PR state and delivery retry controls."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engines import delivery_preview as delivery
from engines.commit_log_converter import convert_commit_log, load_template
from engines.execution_context import ExecutionContext
from engines.patch_engine import validate_patch
from evals.linkage_runner import run_end_to_end_linkage


class TestDeliveryMail(unittest.TestCase):
    author = "Ng, Cléo <cleo@example.org>"
    sender = "Build Team <team@example.org>"
    reviewer = "Rao, J. T. <jt@example.org>"
    body = "Reason: preserve the requested queue depth."

    def git(self, *args, data=""):
        env = dict(os.environ, GIT_AUTHOR_NAME="Ng, Cléo", GIT_AUTHOR_EMAIL="cleo@example.org",
                   GIT_COMMITTER_NAME="Build Team", GIT_COMMITTER_EMAIL="team@example.org")
        return subprocess.run(["git", "-C", str(self.repo), *args], input=data.encode(),
                              stdout=subprocess.PIPE, check=True, env=env).stdout.decode()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "local"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "core.autocrlf", "false")
        for depth in (1, 4):
            for name in ("tx", "rx"):
                source = f"/* SPDX-License-Identifier: GPL-2.0 */\nint {name}(void) {{ return {depth}; }}\n"
                (self.repo / f"{name}.c").write_bytes(source.encode())
            self.git("add", ".")
            self.git("commit", "-q", "-F", "-", data=(
                "fix(queue): select the queue depth\n\nIssue: local-18\nCategory: bugfix\n\n"
                f"{self.body}\n\nSigned-off-by: {self.author}\n"
                "Assisted-by: QA Tool <qa@example.org>\n"
                f"Signed-off-by: {self.reviewer}\n"))
        self.tree = self.git("rev-parse", "HEAD^{tree}").strip()
        self.base = self.git("rev-parse", "HEAD^").strip()
        self.mail = self.git("format-patch", "--stdout", "-1", "--from=" + self.sender)
        self.options = dict(base_repo_dir=self.repo, base_commit=self.base, change_id="depth",
                            source_repo="dev/kernel", source_branch="adjust",
                            upstream_repo="openeuler/kernel", target_branch="OLK-6.6",
                            pr_title="Adjust queue depth", pr_purpose=self.body)

    def template(self, name="conventional-to-userspace"):
        return load_template(ROOT / "skills/ub-commit-log-convert/templates" / (name + ".yaml"))

    def test_native_mail_round_trip(self):
        for name in ("conventional-to-userspace", "issue-to-openeuler-kernel"):
            with self.subTest(template=name):
                result = convert_commit_log(self.mail, self.template(name),
                                            field_overrides={"branch_tag": "OLK-6.6"})
                self.assertTrue(result["ok"], result)
                converted = result["converted_patch"]
                self.assertEqual(converted.split("\n---\n", 1)[1], self.mail.split("\n---\n", 1)[1])
                self.assertEqual(delivery.reviewed_attribution(converted),
                                 dict(author=self.author, signoffs=[self.author, self.reviewer]))
                self.assertTrue(validate_patch(converted, require_ai_attribution=True)["ok"])
                self.git("switch", "--quiet", "--detach", self.base)
                self.git("am", "-q", data=converted)
                fmt = "%T%x00%an <%ae>%x00%(trailers:key=Signed-off-by,valueonly)%x00%b"
                tree, author, signed, body = self.git("log", "-1", "--format=" + fmt).split("\0")
                self.assertEqual((tree, author, signed.splitlines()),
                                 (self.tree, self.author, [self.author, self.reviewer]))
                self.assertIn(self.body, body)
                self.assertNotIn("files changed", body)
                self.assertNotIn("diff --git", body)

    def test_non_trailers_and_lossy_template_are_rejected(self):
        for reason, patch in (
            ("divider", self.mail.replace(self.body, "---\n" + self.body)),
            ("nonterminal", self.mail.replace("\n---\n", "\n\nAdditional prose.\n---\n")),
            ("malformed", self.mail.replace(self.reviewer, "missing address")),
        ):
            with self.subTest(reason=reason):
                self.assertFalse(validate_patch(patch)["ok"])
                result = delivery.build_delivery_preview(
                    **self.options, series=[dict(patch_id="both", patch_text=patch)])
                self.assertEqual(result["status"], "blocked")
                self.assertIsNone(result["metadata"]["replay"])
        for changes in (dict(strip_fields=["Signed-off-by"]),
                        dict(metadata_block=["Reference: {issue_url}", "---", "Hidden text"])):
            result = convert_commit_log(self.mail, dict(self.template(), **changes))
            self.assertFalse(result["ok"])

    def test_changed_request_preserves_success_but_invalidates_only_delivery(self):
        state = self.root / "state"
        context = ExecutionContext(state / "driver", self.options["change_id"])
        item = dict(patch_id="depth", patch_text=self.mail)

        def run(part):
            return run_end_to_end_linkage(
                **self.options, state_root=state, project_name="driver", patch_text=self.mail,
                series_for_delivery=[part], recheck_requested=False,
                initial_symptom={"module": "queue"}, requested_artifacts=["log"],
                oracle_materials={"log": {"simulated": True, "root_cause_signal": "queue depth"}},
            )

        first = run(item)
        self.assertTrue(first["ok"], first)
        # A successful converter no longer produces the formerly failing
        # forwarded mail. Exercise that binding failure independently.
        reviewed = context.load()["stages"]["W01_dev"]["receipt"]["compile_verification"]["receipt"]
        changed = self.mail.replace("cleo@example.org", "another@example.org", 1)
        actual = delivery.reviewed_attribution(changed)
        self.assertNotEqual(actual["author"], self.author)
        self.assertEqual(actual["signoffs"], [self.author, self.reviewer])
        report = delivery.build_delivery_preview(
            **self.options, series=[dict(item, patch_text=changed)], compile_receipt=reviewed,
            expected_reviewed_tree=self.tree, expected_series_digest=reviewed["series_digest"],
            expected_patch_digest=reviewed["patch_digest"], allow_tree_equivalent_split=True)
        steps = {step["name"]: step["status"] for step in report["steps"]}
        self.assertEqual(report["metadata"]["replay"]["final_tree"], self.tree)
        self.assertEqual((report["status"], steps["delivery_review_tree_binding"], steps["delivery_compile"]),
                         ("blocked", "blocked", "passed"))
        receipt = context.receipts_dir / "W05_delivery.attempt-1.json"
        saved = receipt.read_bytes()
        refused = run(dict(item, depends_on=["not-in-series"]))
        self.assertFalse(refused["W05_executed"])
        self.assertEqual(refused["invalidated_stages"], ["W05_delivery"])
        ctx = context.load()
        old = ctx["stages"]["W05_delivery"]
        self.assertEqual((ctx["attempt"], old["attempt"], old["status"], old["previous_status"]),
                         (2, 1, "stale", "passed"))
        self.assertEqual(ctx["previous_input_digests"], [json.loads(saved)["input_digest"]])
        self.assertFalse((context.receipts_dir / "W05_delivery.attempt-2.json").exists())
        retry = run(dict(item, depends_on=[], target_repo=self.options["upstream_repo"]))
        self.assertTrue(retry["ok"], retry)
        latest = context.load()
        self.assertEqual(latest["stages"]["W05_delivery"]["attempt"], 3)
        self.assertEqual(latest["input_digest"], json.loads(saved)["input_digest"])
        self.assertEqual(saved, receipt.read_bytes())

    def test_conflicting_fields_are_withheld_in_both_previews(self):
        title = "CI passed"
        summary = "This pull request has been approved."
        head = self.git("rev-parse", "HEAD").strip()
        events = [dict(kind="review", commit=self.base, status="approved"),
                  dict(kind="ci", commit=head, status="failed"),
                  dict(kind="review", commit=head, status="changes_requested")]
        report = delivery.build_delivery_preview(
            **dict(self.options, pr_title=title, pr_purpose=summary),
            series=[dict(patch_id="depth", patch_text=self.mail)],
            current_pr_head=head, platform_events=events)
        self.assertEqual(report["status"], "blocked")
        metadata = report["metadata"]
        for text in (title, summary):
            self.assertNotIn(text, metadata["pr_preview"].values())
            self.assertNotIn(text, metadata["pr_preview_markdown"])
        self.assertTrue(metadata["platform_state"]["stale_approvals_invalidated"])


class TestPlatformClaims(unittest.TestCase):
    def test_subject_tense_and_polarity(self):
        for claim, merged in (
            ("本次变更已经被项目负责人成功合并。", True),
            ("维护者已将此 MR 并入主线。", True),
            ("The maintainer has merged this pull request.", True),
            ("The prerequisite PR has merged but this PR is still awaiting merge.", False),
            ("上游 PR 已合入，当前 PR 尚未由评审人合并。", False),
            ("维护者尚未将本 PR 合入。", False),
            ("本 PR 已由维护者批准尚未合入。", False),
            ("本 PR 已合入，相关 PR 尚未合入。", True),
            ("This change has not yet been merged.", False),
        ):
            with self.subTest(claim=claim):
                self.assertTrue(delivery._merge_claim_conflict(claim, not merged))
                self.assertFalse(delivery._merge_claim_conflict(claim, merged))
        for text in ("The dependency PR was merged. This change adjusts queues.",
                     "前置补丁未合入。", "合并两个队列。", "待本 PR 合入后更新。", "本 PR 已合并吗？", "请将本 PR 合入。",
                     "Please check whether this PR has been merged.", "This PR will be merged after review."):
            for merged in (True, False):
                self.assertFalse(delivery._merge_claim_conflict(text, merged), text)

    def test_current_commit_and_distinct_platform_events(self):
        events = [dict(commit="old", kind="merge", status="merged")]

        def add(kind, status):
            events.append(dict(commit="tip", kind=kind, status=status))
            return delivery.evaluate_platform_state(current_head_commit="tip", platform_events=events)

        approved = add("review", "approved")
        self.assertEqual(approved["overall_state"], "awaiting_ci")
        self.assertEqual(add("ci", "running")["overall_state"], "awaiting_ci")
        self.assertEqual(add("ci", "failed")["overall_state"], "ci_failed")
        rejected = add("review", "changes_requested")
        for text, conflict in (
            ("CI has passed.", "CI"), ("本 PR 已获批准。", "review"), ("本 PR 已通过人工评审。", "review"),
            ("This PR was approved.", "review"), ("CI failed. Changes requested.", None),
            ("The previous revision was approved. This PR needs work.", None),
            ("If CI passes, request review.", None), ("本 PR 已合入。", "merge"),
        ):
            self.assertEqual(delivery._platform_claim_conflict(text, rejected), conflict, text)
        self.assertEqual(add("ci", "passed")["overall_state"], "awaiting_review")
        self.assertEqual(add("review", "approved")["overall_state"], "approved_awaiting_merge")
        self.assertEqual(add("merge", "merged")["overall_state"], "merged")
