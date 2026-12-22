#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Generalized W01 Lab & Environment Preparation Helpers (U10 / §5.4).

Implements offline-verifiable plan generators with zero hardcoded internal hosts,
example IP enforcement, and explicit unverified status separation for:
1. ub-deploy (merging kernel-deploy-and-reset): reboot / cpu0-reset / none
2. openeuler-iso-install: parameterized OS/ISO/host/boot/optional BMC + version-match skip
3. init-after-iso-install (alias init_after_ISO_install): per-project isolated init checklists
"""
from __future__ import annotations

import ipaddress
from pathlib import Path
from typing import Any

EXAMPLE_RESERVED_NETS = [
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
]


def _is_doc_example_ip(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host.strip())
    except ValueError:
        return False
    return any(addr in net for net in EXAMPLE_RESERVED_NETS)


def plan_kernel_deploy(
    *,
    rpm_files: list[str],
    target_host: str,
    reboot_method: str = "none",
    hardware_adapter: str | None = None,
    module_deploy_enabled: bool = False,
    execute: bool = False,
) -> dict[str, Any]:
    if reboot_method not in {"reboot", "cpu0-reset", "none"}:
        raise ValueError(f"unsupported reboot_method: {reboot_method!r}")
    if not rpm_files:
        raise ValueError("at least one RPM path is required")
    if not target_host or _is_doc_example_ip(target_host):
        return {
            "status": "blocked",
            "reason": f"target_host {target_host!r} is missing or uses RFC 5737 documentation example address; supply real authorized host",
            "plan": [],
        }

    warnings: list[str] = []
    blocked_reasons: list[str] = []

    if reboot_method == "cpu0-reset" and not hardware_adapter:
        blocked_reasons.append("cpu0-reset requires explicit user-configured hardware_adapter (e.g. BMC/power controller)")

    if execute and not module_deploy_enabled:
        blocked_reasons.append("module manifest has remote.deploy.available=false; live EVB execution is blocked")

    steps = [
        {"step": "verify_rpms", "inputs": rpm_files, "status": "planned"},
        {"step": "upload_and_install_rpm", "target": target_host, "command_template": "rpm -ivh --force <rpms>", "status": "planned"},
        {"step": "set_default_boot_entry", "command_template": "grubby --set-default <vmlinuz>", "status": "planned"},
    ]
    if reboot_method == "none":
        steps.append({"step": "reboot", "status": "not_run", "reason": "user selected reboot_method=none"})
        kernel_activation_status = "not_run_pending_reboot"
    elif reboot_method == "reboot":
        steps.append({"step": "reboot", "method": "ssh_reboot", "status": "planned"})
        kernel_activation_status = "pending_verification_after_reboot"
    else:
        steps.append({
            "step": "reboot",
            "method": "cpu0-reset",
            "hardware_adapter": hardware_adapter,
            "status": "blocked" if not hardware_adapter else "planned",
        })
        kernel_activation_status = "blocked_missing_adapter" if not hardware_adapter else "pending_verification_after_reset"

    return {
        "status": "blocked" if blocked_reasons else ("preview_ready" if not execute else "blocked"),
        "reboot_method": reboot_method,
        "target_host": target_host,
        "rpm_install_status": "planned_not_executed",
        "active_kernel_status": kernel_activation_status,
        "blocked_reasons": blocked_reasons,
        "warnings": warnings,
        "plan": steps,
    }


def plan_iso_install(
    *,
    iso_path: str,
    target_host: str,
    target_os_version: str = "openEuler-24.03-LTS-SP3",
    current_os_version: str | None = None,
    boot_mode: str = "grub2",
    bmc_adapter: dict[str, Any] | None = None,
    force: bool = False,
    dry_run: bool = True,
) -> dict[str, Any]:
    if not target_host or _is_doc_example_ip(target_host):
        return {
            "status": "blocked",
            "reason": f"Refused target_host {target_host!r}: supply an explicit authorized host instead of documentation example IP",
            "plan": [],
        }
    if current_os_version and current_os_version == target_os_version and not force:
        return {
            "status": "skipped_already_installed",
            "target_host": target_host,
            "current_os_version": current_os_version,
            "target_os_version": target_os_version,
            "plan": [],
        }
    steps = [
        {"step": "validate_iso_and_host", "iso_path": iso_path, "target_host": target_host},
    ]
    if bmc_adapter:
        steps.append({"step": "optional_bmc_power_on", "adapter": bmc_adapter.get("type", "custom"), "host": bmc_adapter.get("host")})
    else:
        steps.append({"step": "optional_bmc_power_on", "status": "not_applicable", "reason": "BMC adapter not configured; using standard SSH+boot path"})
    steps.extend([
        {"step": "upload_iso", "iso_path": iso_path},
        {"step": "configure_bootloader", "boot_mode": boot_mode, "target_os": target_os_version},
        {"step": "post_install_version_check", "expected_os": target_os_version, "status": "not_run" if dry_run else "planned"},
    ])
    return {
        "status": "preview_ready" if dry_run else "requires_explicit_live_execution",
        "dry_run": dry_run,
        "target_host": target_host,
        "target_os_version": target_os_version,
        "bmc_enabled": bool(bmc_adapter),
        "plan": steps,
    }


def generate_post_iso_init(
    *,
    project_name: str,
    workspace_dir: Path,
    interface_name: str,
    ip_address: str,
    netmask: str,
    gateway: str,
    ssh_pubkey_path: str | None = None,
    ub_modules: list[str] | None = None,
) -> dict[str, Any]:
    if _is_doc_example_ip(ip_address) or _is_doc_example_ip(gateway):
        raise ValueError("Do not use RFC 5737 documentation example IPs as real static network config")
    out_dir = Path(workspace_dir) / ".ubbot-workspace" / "env-init" / project_name
    out_dir.mkdir(parents=True, exist_ok=True)
    mods = list(ub_modules or [])
    checklist = {
        "project": project_name,
        "sections": {
            "network": {
                "interface": interface_name,
                "ip_address": ip_address,
                "netmask": netmask,
                "gateway": gateway,
                "status": "planned_not_run",
            },
            "connectivity": {
                "ssh_pubkey_path": ssh_pubkey_path,
                "gateway_ping": "not_run",
                "ssh_key_login": "not_run",
            },
            "ub_driver_verification": {
                "modules": mods,
                "results": {m: {"status": "not_run", "reason": "target host not yet verified"} for m in mods},
            },
        },
    }
    import json
    out_file = out_dir / "init-checklist.json"
    out_file.write_text(json.dumps(checklist, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"status": "ok", "checklist_path": str(out_file), "checklist": checklist}
