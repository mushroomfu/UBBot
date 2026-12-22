# SPDX-License-Identifier: MulanPSL-2.0
"""Tests for P06 (W01 Driver Workflow, U04 Cross-Repo ABI Tracker, U10 W01 Generalized Skills)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

UBBOT_ROOT = Path(__file__).resolve().parents[1]
if str(UBBOT_ROOT) not in sys.path:
    sys.path.insert(0, str(UBBOT_ROOT))

from engines.cross_repo import ABI_MAPPINGS, analyze_interface_impact
from engines.lab_ops import generate_post_iso_init, plan_iso_install, plan_kernel_deploy
from engines.license_resolver import check_file_license
from engines.report_schema import validate_report


class TestP06CrossRepoAndLabOps(unittest.TestCase):
    def setUp(self) -> None:
        self.fix = UBBOT_ROOT / "evals" / "fixtures" / "u04_ubus_ubutils"
        self.v1 = (self.fix / "kernel_ubus_v1.h").read_text(encoding="utf-8")
        self.v2_abi = (self.fix / "kernel_ubus_v2_abi_change.h").read_text(encoding="utf-8")
        self.v2_comment = (self.fix / "kernel_ubus_v2_comment_only.h").read_text(encoding="utf-8")
        self.sha_k1 = "1" * 40
        self.sha_k2 = "2" * 40
        self.sha_u1 = "3" * 40

    def test_u04_all_five_section_6_2_acceptance_cases(self) -> None:
        # Ensure all 5 §6.1 ABI module mappings exist
        self.assertEqual(set(ABI_MAPPINGS.keys()), {"UBUS", "CDMA", "UMMU", "UDMA", "UBCTL"})

        # Case 1: Both repos present, semantic ABI change -> flags sync_required on ubutils
        r1 = analyze_interface_impact(
            module="UBUS", change_id="u04-c1",
            producer_commit=self.sha_k1, producer_before_text=self.v1, producer_after_text=self.v2_abi,
            consumer_commit=self.sha_u1, consumer_text=self.v1,
        )
        self.assertEqual(validate_report(r1), [])
        self.assertEqual(r1["status"], "passed")
        self.assertTrue(r1["metadata"]["consumer_sync_required"])
        self.assertEqual(r1["metadata"]["consumer_status"], "sync_required")

        # Case 2: Missing consumer repo ubutils -> blocked, never claims compatible
        r2 = analyze_interface_impact(
            module="UBUS", change_id="u04-c2",
            producer_commit=self.sha_k1, producer_before_text=self.v1, producer_after_text=self.v2_abi,
            consumer_commit=None, consumer_text=None,
        )
        self.assertEqual(r2["status"], "blocked")
        self.assertEqual(r2["metadata"]["consumer_status"], "missing_consumer_repo")

        # Case 3: Comment-only change -> distinguishes text vs ABI definition (no false ABI break)
        r3 = analyze_interface_impact(
            module="UBUS", change_id="u04-c3",
            producer_commit=self.sha_k1, producer_before_text=self.v1, producer_after_text=self.v2_comment,
            consumer_commit=self.sha_u1, consumer_text=self.v1,
        )
        self.assertEqual(r3["status"], "passed")
        self.assertTrue(r3["metadata"]["comment_only_change"])
        self.assertFalse(r3["metadata"]["semantic_abi_changed"])
        self.assertFalse(r3["metadata"]["consumer_sync_required"])

        # Case 4: Commit switch -> invalidates previous conclusions (stale)
        r4 = analyze_interface_impact(
            module="UBUS", change_id="u04-c4",
            producer_commit=self.sha_k2, producer_before_text=self.v1, producer_after_text=self.v2_abi,
            consumer_commit=self.sha_u1, consumer_text=self.v1,
            previous_analysis_commits={"openeuler/kernel": self.sha_k1, "openeuler/ubutils": self.sha_u1},
        )
        self.assertTrue(r4["metadata"]["previous_conclusions_invalidated"])
        self.assertTrue(any(s["status"] == "stale" for s in r4["steps"]))

        # Case 5: No compile host or hardware board when runtime verification requested -> blocked
        r5 = analyze_interface_impact(
            module="UBUS", change_id="u04-c5",
            producer_commit=self.sha_k1, producer_before_text=self.v1, producer_after_text=self.v2_abi,
            consumer_commit=self.sha_u1, consumer_text=self.v2_abi,
            require_runtime_verification=True, has_compile_host=False, has_hardware_board=False,
        )
        self.assertEqual(r5["status"], "blocked")
        self.assertTrue(any("compile_host" in u["reason"] for u in r5["unverified_items"]))

    def test_u10_three_w01_generalized_skills(self) -> None:
        # 1. ub-deploy (merging kernel-deploy-and-reset): 3 reboot modes + missing adapter + doc IP block
        p_reboot = plan_kernel_deploy(rpm_files=["kernel-6.6.rpm"], target_host="10.20.30.40", reboot_method="reboot")
        self.assertEqual(p_reboot["status"], "preview_ready")
        p_reset_no_adapter = plan_kernel_deploy(rpm_files=["kernel-6.6.rpm"], target_host="10.20.30.40", reboot_method="cpu0-reset")
        self.assertEqual(p_reset_no_adapter["status"], "blocked")
        p_reset_ok = plan_kernel_deploy(rpm_files=["kernel-6.6.rpm"], target_host="10.20.30.40", reboot_method="cpu0-reset", hardware_adapter="redfish-bmc")
        self.assertEqual(p_reset_ok["status"], "preview_ready")
        p_none = plan_kernel_deploy(rpm_files=["kernel-6.6.rpm"], target_host="10.20.30.40", reboot_method="none")
        self.assertEqual(p_none["status"], "preview_ready")
        self.assertEqual(p_none["active_kernel_status"], "not_run_pending_reboot")
        p_docip = plan_kernel_deploy(rpm_files=["kernel-6.6.rpm"], target_host="192.0.2.32", reboot_method="none")
        self.assertEqual(p_docip["status"], "blocked")

        # 2. openeuler-iso-install: dry-run offline preview, version match skip, no BMC, doc IP block
        iso_ok = plan_iso_install(iso_path="/isos/openEuler-24.03.iso", target_host="10.20.30.41", dry_run=True)
        self.assertEqual(iso_ok["status"], "preview_ready")
        self.assertFalse(iso_ok["bmc_enabled"])
        iso_skip = plan_iso_install(
            iso_path="/isos/openEuler-24.03.iso", target_host="10.20.30.41",
            target_os_version="openEuler-24.03-LTS-SP3", current_os_version="openEuler-24.03-LTS-SP3",
        )
        self.assertEqual(iso_skip["status"], "skipped_already_installed")
        iso_docip = plan_iso_install(iso_path="/isos/openEuler-24.03.iso", target_host="192.0.2.43")
        self.assertEqual(iso_docip["status"], "blocked")

        # 3. init-after-iso-install: two projects stay isolated and unexecuted UB checks marked not_run
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            c1 = generate_post_iso_init(
                project_name="projA", workspace_dir=ws, interface_name="eth0",
                ip_address="10.10.0.10", netmask="255.255.255.0", gateway="10.10.0.1", ub_modules=["ubus", "cdma"],
            )
            c2 = generate_post_iso_init(
                project_name="projB", workspace_dir=ws, interface_name="ens33",
                ip_address="10.10.1.20", netmask="255.255.255.0", gateway="10.10.1.1", ub_modules=["ummu"],
            )
            self.assertNotEqual(c1["checklist_path"], c2["checklist_path"])
            self.assertEqual(c1["checklist"]["sections"]["ub_driver_verification"]["results"]["ubus"]["status"], "not_run")
            self.assertEqual(c2["checklist"]["sections"]["network"]["interface"], "ens33")

    def test_w01_target_project_license_regression(self) -> None:
        self.assertTrue(check_file_license("openeuler/kernel", "drivers/ub/ubus/dev.c", "// SPDX-License-Identifier: GPL-2.0+\n")["ok"])
        self.assertTrue(check_file_license("openeuler/kernel", "include/uapi/ub/ubus/ubus.h", self.v1)["ok"])
        self.assertTrue(check_file_license("openeuler/ubutils", "setub/kernel_headers/ubus.h", self.v1)["ok"])
        self.assertTrue(check_file_license("openeuler/umdk", "src/urma/hw/udma/udma_u_jfr.c", "// SPDX-License-Identifier: MIT\n")["ok"])
        self.assertTrue(check_file_license("openeuler/umdk", "src/usock/ums/kmod/ums_clc.c", "// SPDX-License-Identifier: GPL-2.0\n")["ok"])


if __name__ == "__main__":
    unittest.main()
