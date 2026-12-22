# SPDX-License-Identifier: MulanPSL-2.0
"""Tests for P08 (W05 Community Delivery + U10 ub-commit-log-convert)."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

UBBOT_ROOT = Path(__file__).resolve().parents[1]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.commit_log_converter import convert_commit_log, load_template
from engines.delivery_preview import build_delivery_preview, evaluate_platform_state
from engines.report_schema import validate_report


class TestP08DeliveryAndCommitConvert(unittest.TestCase):
    def test_u10_commit_log_converter_two_templates_and_missing_fields(self) -> None:
        tpl_kernel = load_template(UBBOT_ROOT / "skills" / "ub-commit-log-convert" / "templates" / "issue-to-openeuler-kernel.yaml")
        tpl_user = load_template(UBBOT_ROOT / "skills" / "ub-commit-log-convert" / "templates" / "conventional-to-userspace.yaml")

        raw_patch = (
            "From: Bob Contributor <bob@example.org>\n"
            "Subject: [PATCH] [UBUS] Fix numa node printing\n\n"
            "Category: bugfix\n"
            "Issue: https://atomgit.com/openeuler/kernel/issues/1001\n"
            "Change-Id: Ideadbeef123456\n"
            "Internal-Team: demo\n\n"
            "Print device numa node instead of proximity domain.\n\n"
            "Signed-off-by: Bob Contributor <bob@example.org>\n"
            "---\n"
            "diff --git a/drivers/ub/ubus/sysfs.c b/drivers/ub/ubus/sysfs.c\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/drivers/ub/ubus/sysfs.c\n"
            "@@ -0,0 +1,2 @@\n"
            "+// SPDX-License-Identifier: GPL-2.0+\n"
            "+int ub_numa(void) { return 0; }\n"
        )
        # Convert with Template 1 (kernel) supplying branch_tag override
        r1 = convert_commit_log(raw_patch, tpl_kernel, field_overrides={"branch_tag": "OLK-6.6"}, target_repo="openeuler/kernel")
        self.assertTrue(r1["ok"], r1)
        self.assertFalse(r1["source_modified"])
        self.assertIn("Subject: [PATCH] [OLK-6.6] UBUS: Fix numa node printing", r1["converted_patch"])
        self.assertIn("Signed-off-by: Bob Contributor <bob@example.org>", r1["converted_patch"])
        self.assertNotIn("Change-Id:", r1["converted_patch"])

        # Convert same input with Template 2 (userspace) — verify template works cleanly on userspace file
        user_patch = raw_patch.replace("drivers/ub/ubus/sysfs.c", "setub/main.c").replace("GPL-2.0+", "MIT")
        r2 = convert_commit_log(user_patch, tpl_user, target_repo="openeuler/ubutils")
        self.assertTrue(r2["ok"], r2)
        self.assertIn("Subject: [PATCH] UBUS: Fix numa node printing", r2["converted_patch"])

        # Missing required field (branch_tag omitted for kernel template) -> cleanly reports missing without fabricating
        r_miss = convert_commit_log(raw_patch, tpl_kernel, target_repo="openeuler/kernel")
        self.assertFalse(r_miss["ok"])
        self.assertEqual(r_miss["status"], "missing_required_fields")
        self.assertEqual(r_miss["missing_fields"], ["branch_tag"])

    def test_w05_isolated_replay_fork_check_order_license_and_platform_states(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "target_repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-b", "OLK-6.6", "--quiet"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "core.autocrlf", "false"], check=True)
            (repo / "README.md").write_text("base\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
            subprocess.run(
                ["git", "-C", str(repo), "-c", "user.name=Init", "-c", "user.email=init@example.org", "commit", "-m", "init", "--quiet"],
                check=True,
            )
            base_sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

            p1 = (
                "From: Alice <alice@example.org>\n"
                "Subject: [PATCH 1/2] ub: ubus: add uapi header\n\n"
                "Add UAPI header.\n\n"
                "Signed-off-by: Alice <alice@example.org>\n"
                "---\n"
                "diff --git a/include/uapi/ub/ubus/demo_uapi.h b/include/uapi/ub/ubus/demo_uapi.h\n"
                "new file mode 100644\n"
                "--- /dev/null\n"
                "+++ b/include/uapi/ub/ubus/demo_uapi.h\n"
                "@@ -0,0 +1,2 @@\n"
                "+/* SPDX-License-Identifier: GPL-2.0+ WITH Linux-syscall-note */\n"
                "+#define DEMO_UAPI 1\n"
            )
            p2 = (
                "From: Alice <alice@example.org>\n"
                "Subject: [PATCH 2/2] ub: ubus: use uapi header\n\n"
                "Use UAPI header.\n\n"
                "Signed-off-by: Alice <alice@example.org>\n"
                "---\n"
                "diff --git a/drivers/ub/ubus/demo_drv.c b/drivers/ub/ubus/demo_drv.c\n"
                "new file mode 100644\n"
                "--- /dev/null\n"
                "+++ b/drivers/ub/ubus/demo_drv.c\n"
                "@@ -0,0 +1,2 @@\n"
                "+// SPDX-License-Identifier: GPL-2.0+\n"
                "+int demo_drv(void) { return 1; }\n"
            )

            # 1. Valid normal delivery preview
            rep_ok = build_delivery_preview(
                change_id="w05-normal",
                base_repo_dir=repo,
                base_commit=base_sha,
                series=[
                    {"patch_id": "0001-uapi", "patch_text": p1, "depends_on": []},
                    {"patch_id": "0002-drv", "patch_text": p2, "depends_on": ["0001-uapi"]},
                ],
                source_repo="alice/kernel",
                source_branch="feat/ubus-demo",
                upstream_repo="openeuler/kernel",
                target_branch="OLK-6.6",
                pr_title="[OLK-6.6] ub: ubus: add demo uapi and driver",
                pr_purpose="Demonstrate clean replay, ordering, and UAPI syscall-note verification.",
            )
            self.assertEqual(validate_report(rep_ok), [])
            self.assertEqual(rep_ok["status"], "passed")
            self.assertFalse(rep_ok["metadata"]["remote_write"])
            self.assertTrue(rep_ok["metadata"]["replay"]["ok"])
            self.assertEqual(len(rep_ok["license_audit"]), 2)

            # 2. Expected block: direct upstream push + reversed dependency order + missing Signed-off-by
            p2_no_sob = p2.replace("Signed-off-by: Alice <alice@example.org>\n", "")
            rep_blk = build_delivery_preview(
                change_id="w05-blocked",
                base_repo_dir=repo,
                base_commit=base_sha,
                series=[
                    {"patch_id": "0002-drv", "patch_text": p2_no_sob, "depends_on": ["0001-uapi"]},
                    {"patch_id": "0001-uapi", "patch_text": p1, "depends_on": []},
                ],
                source_repo="openeuler/kernel",
                source_branch="OLK-6.6",
                upstream_repo="openeuler/kernel",
                target_branch="OLK-6.6",
                pr_title="bad",
                pr_purpose="test blocking",
            )
            self.assertEqual(rep_blk["status"], "blocked")

            # 3. Platform state machine: CI passed != approved; new push invalidates old CI & approval
            c1 = "1" * 40
            c2 = "2" * 40
            st1 = evaluate_platform_state(
                current_head_commit=c1,
                platform_events=[{"commit": c1, "kind": "ci", "status": "passed"}],
            )
            self.assertEqual(st1["overall_state"], "awaiting_review")

            st2 = evaluate_platform_state(
                current_head_commit=c2,
                platform_events=[
                    {"commit": c1, "kind": "ci", "status": "passed"},
                    {"commit": c1, "kind": "review", "status": "approved"},
                ],
            )
            self.assertEqual(st2["overall_state"], "awaiting_ci_and_review")
            self.assertEqual(st2["stale_prior_commit_events_ignored"], 2)

            st3 = evaluate_platform_state(
                current_head_commit=c2,
                platform_events=[
                    {"commit": c2, "kind": "ci", "status": "passed"},
                    {"commit": c2, "kind": "review", "status": "approved"},
                    {"commit": c2, "kind": "merge", "status": "merged"},
                ],
            )
            self.assertEqual(st3["overall_state"], "merged")


if __name__ == "__main__":
    unittest.main()
