# SPDX-License-Identifier: MulanPSL-2.0
"""Unit tests for P01 Foundation (U01/U02) and P02 Shared Components (U02/U06)."""
from __future__ import annotations

import copy
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

UBBOT_ROOT = Path(__file__).resolve().parents[1]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.catalog_validator import validate_catalog_data
from engines.compile_runner import run_compile_verification
from engines.execution_context import ExecutionContext
from engines.license_resolver import check_file_license
from engines.patch_engine import validate_patch
from engines.report_schema import build_report, make_step_record, validate_report


class TestP01CatalogValidator(unittest.TestCase):
    def setUp(self) -> None:
        self.wf = yaml.safe_load((UBBOT_ROOT / "catalog" / "workflows.yaml").read_text(encoding="utf-8"))
        self.sk = yaml.safe_load((UBBOT_ROOT / "catalog" / "skills.yaml").read_text(encoding="utf-8"))

    def test_foundation_catalog_passes(self) -> None:
        res = validate_catalog_data(self.wf, self.sk, UBBOT_ROOT, strict_files=False)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["entrypoints_count"], 4)
        self.assertEqual(res["assessments_count"], 5)
        self.assertEqual(res["candidates_accounted"], 36)

    def test_rejects_duplicate_skill_id(self) -> None:
        sk = copy.deepcopy(self.sk)
        sk["skills"].append(copy.deepcopy(sk["skills"][0]))
        res = validate_catalog_data(self.wf, sk, UBBOT_ROOT, strict_files=False)
        self.assertFalse(res["ok"])
        self.assertTrue(any("duplicate skill id" in e for e in res["errors"]))

    def test_rejects_w03_as_standalone_entrypoint(self) -> None:
        wf = copy.deepcopy(self.wf)
        wf["entrypoints"].append({"id": "w03-recheck", "workflow_code": "W03"})
        res = validate_catalog_data(wf, self.sk, UBBOT_ROOT, strict_files=False)
        self.assertFalse(res["ok"])
        self.assertTrue(any("W03" in e for e in res["errors"]))

    def test_rejects_dependency_cycle_and_path_traversal(self) -> None:
        sk = copy.deepcopy(self.sk)
        sk["skills"][0]["depends_on"] = ["ub-patch"]
        for item in sk["skills"]:
            if item["id"] == "ub-patch":
                item["depends_on"] = [sk["skills"][0]["id"]]
                item["path"] = "../outside/SKILL.md"
        res = validate_catalog_data(self.wf, sk, UBBOT_ROOT, strict_files=False)
        self.assertFalse(res["ok"])
        self.assertTrue(any("dependency cycle" in e for e in res["errors"]))
        self.assertTrue(any("path traversal" in e for e in res["errors"]))

    def test_rejects_unverified_license_bundled_and_nested_reference(self) -> None:
        sk = copy.deepcopy(self.sk)
        sk["skills"].append({
            "id": "unverified-demo",
            "status": "bundled",
            "visibility": "optional",
            "path": "skills/kp-code-review-kernel/references/ref1/SKILL.md",
            "license_verified": False,
        })
        res = validate_catalog_data(self.wf, sk, UBBOT_ROOT, strict_files=False)
        self.assertFalse(res["ok"])
        self.assertTrue(any("unverified license" in e for e in res["errors"]))
        self.assertTrue(any("reference material registered" in e for e in res["errors"]))

    def test_rejects_lowercase_skill_and_missing_frontmatter(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad_dir = root / "skills" / "demo-bad"
            bad_dir.mkdir(parents=True)
            (bad_dir / "skill.md").write_text("# No frontmatter\n", encoding="utf-8")
            wf = copy.deepcopy(self.wf)
            for e in wf["entrypoints"]:
                e.pop("manifest_path", None)
                e["required_skills"] = ["demo-bad"]
                e["optional_skills"] = []
            sk = {"skills": [{
                "id": "demo-bad",
                "status": "bundled",
                "visibility": "entrypoint",
                "path": "skills/demo-bad/skill.md",
                "license_verified": True,
            }]}
            res = validate_catalog_data(wf, sk, root, strict_files=True, expected_candidate_count=None)
            self.assertFalse(res["ok"])
            self.assertTrue(any("uppercase SKILL.md" in e for e in res["errors"]))
            self.assertTrue(any("frontmatter" in e for e in res["errors"]))


class TestP02SharedComponents(unittest.TestCase):
    def test_u06_restricted_module_states_and_anti_inflation(self) -> None:
        sha = "a" * 40
        steps = [
            make_step_record(
                "compile:module",
                "passed",
                receipt={"command": "python -V", "exit_code": 0, "env_summary": {"os": "test"}},
            ),
            make_step_record("test:ut-exec", "not_run", reason="build-only check in CDMA/UMMU profile"),
            make_step_record("deploy:evb", "blocked", recovery_condition="enable remote.deploy in module manifest"),
            make_step_record("stc:exec", "not_applicable", required=False, contract_ref="references/cdma/_manifest.yaml"),
        ]
        rep = build_report(
            workflow_id="ub-workflow",
            assessment_id="W01",
            change_id="chg-cdma-01",
            repo_commits={"openeuler/kernel": sha},
            steps=steps,
        )
        self.assertEqual(rep["status"], "blocked")
        self.assertEqual(len(rep["unverified_items"]), 2)

        # Trying to forge overall passed when a required step is blocked must fail validation
        forged = copy.deepcopy(rep)
        forged["status"] = "passed"
        errs = validate_report(forged)
        self.assertTrue(any("contradicts incomplete" in e for e in errs))

    def test_execution_context_isolation_and_stale_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p1 = Path(td) / "proj_kernel"
            p2 = Path(td) / "proj_umdk"
            sha1 = "1" * 40
            sha2 = "2" * 40
            c1 = ExecutionContext(p1, "same-chg-01")
            c2 = ExecutionContext(p2, "same-chg-01")

            c1.init_or_load(workflow_id="ub-workflow", repo_commits={"openeuler/kernel": sha1}, patch_digest="p1")
            c2.init_or_load(workflow_id="ub-workflow", repo_commits={"openeuler/umdk": sha2}, patch_digest="p2")

            c1.record_stage("design", status="passed", depends_on_inputs=["repo_commits"], summary="ok")
            c1.record_stage("compile", status="passed", depends_on_inputs=["repo_commits", "patch_digest"], summary="ok")
            c2.record_stage("compile", status="passed", depends_on_inputs=["repo_commits", "patch_digest"], summary="ok")

            # Mutating patch_digest on proj_kernel invalidates compile ONLY, preserves design and leaves proj_umdk untouched
            ctx1_after = c1.init_or_load(workflow_id="ub-workflow", repo_commits={"openeuler/kernel": sha1}, patch_digest="p1-v2")
            self.assertEqual(ctx1_after["attempt"], 2)
            self.assertEqual(ctx1_after["stages"]["design"]["status"], "passed")
            self.assertEqual(ctx1_after["stages"]["compile"]["status"], "stale")
            self.assertEqual(c2.load()["stages"]["compile"]["status"], "passed")

    def test_license_resolver_section_5_7_targets(self) -> None:
        self.assertTrue(check_file_license("openeuler/kernel", "drivers/ub/ubus/foo.c", "// SPDX-License-Identifier: GPL-2.0+\n")["ok"])
        self.assertTrue(check_file_license("openeuler/kernel", "include/uapi/ub/ubus/ubus.h", "/* SPDX-License-Identifier: GPL-2.0+ WITH Linux-syscall-note */\n")["ok"])
        self.assertFalse(check_file_license("openeuler/kernel", "include/uapi/ub/ubus/ubus.h", "/* SPDX-License-Identifier: GPL-2.0+ */\n")["ok"])
        # Forbid MulanPSL-2.0 leak onto kernel/userspace target code
        leak = check_file_license("openeuler/ubutils", "setub/main.c", "// SPDX-License-Identifier: MulanPSL-2.0\n")
        self.assertFalse(leak["ok"])
        self.assertEqual(leak["status"], "forbidden_default_license_leak")
        # Mixed repo umdk
        self.assertTrue(check_file_license("openeuler/umdk", "src/urma/lib/core.c", "// SPDX-License-Identifier: MIT\n")["ok"])
        self.assertTrue(check_file_license("openeuler/umdk", "src/usock/ums/kmod/ums_clc.c", "// SPDX-License-Identifier: GPL-2.0\n")["ok"])
        self.assertFalse(check_file_license("openeuler/umdk", "src/usock/ums/kmod/ums_clc.c", "// SPDX-License-Identifier: MIT\n")["ok"])
        self.assertTrue(check_file_license("openeuler/ubutils", "setub/kernel_headers/ubus.h", "/* SPDX-License-Identifier: GPL-2.0+ WITH Linux-syscall-note */\n")["ok"])

    def test_patch_validation_and_compile_runner(self) -> None:
        good_patch = (
            "From: Alice Dev <alice@example.org>\n"
            "Subject: [PATCH] ub: ubus: fix sample header\n"
            " continuation line\n\n"
            "Fix issue.\n\n"
            "Signed-off-by: Alice Dev <alice@example.org>\n"
            "---\n"
            "diff --git a/drivers/ub/ubus/demo.c b/drivers/ub/ubus/demo.c\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/drivers/ub/ubus/demo.c\n"
            "@@ -0,0 +1,2 @@\n"
            "+// SPDX-License-Identifier: GPL-2.0+\n"
            "+int demo(void) { return 0; }\n"
        )
        res = validate_patch(good_patch, target_repo="openeuler/kernel")
        self.assertTrue(res["ok"], res["errors"])

        bad_patch = good_patch.replace("GPL-2.0+", "MulanPSL-2.0").replace("Signed-off-by: Alice Dev <alice@example.org>", "Change-Id: test-only")
        bad_res = validate_patch(bad_patch, target_repo="openeuler/kernel")
        self.assertFalse(bad_res["ok"])
        self.assertTrue(any("Signed-off-by" in e for e in bad_res["errors"]))
        self.assertTrue(any("internal-only" in e for e in bad_res["errors"]))
        self.assertTrue(any("license check failed" in e for e in bad_res["errors"]))

        # Compile runner: real command pass + missing tool block + dry_run not_run
        with tempfile.TemporaryDirectory() as td:
            ok_step = run_compile_verification(mode="module", target_dir=Path(td), command=[sys.executable, "-c", "print('ok')"])
            self.assertEqual(ok_step["status"], "passed")
            blk_step = run_compile_verification(mode="rpm", target_dir=Path(td), required_tool="nonexistent-cross-gcc-xyz")
            self.assertEqual(blk_step["status"], "blocked")
            nr_step = run_compile_verification(mode="module", target_dir=Path(td), dry_run=True)
            self.assertEqual(nr_step["status"], "not_run")


if __name__ == "__main__":
    unittest.main()
