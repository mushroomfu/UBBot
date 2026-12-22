#!/usr/bin/env python3
# SPDX-License-Identifier: MulanPSL-2.0
"""Target Community Repository License Resolver & SPDX Checker (§5.7).

Enforces section 5.7 license boundary rules:
- Target kernel/userspace business code inherits target repo/branch/path license.
- UAPI headers and userspace kernel_headers copies MUST preserve Linux-syscall-note.
- UBBot's default MulanPSL-2.0 MUST NEVER be stamped onto target kernel or userspace business code.
"""
from __future__ import annotations

import re
from typing import Any

SPDX_RE = re.compile(r"SPDX-License-Identifier:\s*([^\r\n*/]+)")


def resolve_expected_license(repo: str, rel_path: str) -> dict[str, Any]:
    norm_repo = repo.strip().lower()
    if norm_repo.startswith("openeuler/"):
        norm_repo = norm_repo.split("/", 1)[1]
    path = rel_path.replace("\\", "/").lstrip("/")

    if norm_repo == "kernel":
        if path.startswith("include/uapi/"):
            return {
                "repo": "openeuler/kernel",
                "branch": "OLK-6.6",
                "path": path,
                "expected_spdx": ["GPL-2.0+ WITH Linux-syscall-note", "GPL-2.0 WITH Linux-syscall-note"],
                "require_syscall_note": True,
                "forbid_mulan": True,
                "basis": "Linux kernel UAPI header rule (§5.7)",
            }
        return {
            "repo": "openeuler/kernel",
            "branch": "OLK-6.6",
            "path": path,
            "expected_spdx": ["GPL-2.0+", "GPL-2.0", "GPL-2.0-only", "GPL-2.0-or-later"],
            "require_syscall_note": False,
            "forbid_mulan": True,
            "basis": "openEuler OLK-6.6 kernel driver license rule (§5.7)",
        }

    if norm_repo == "umdk":
        if path.startswith("src/usock/ums/kmod/"):
            return {
                "repo": "openeuler/umdk",
                "branch": "master",
                "path": path,
                "expected_spdx": ["GPL-2.0", "GPL-2.0+", "GPL-2.0-only"],
                "require_syscall_note": False,
                "forbid_mulan": True,
                "basis": "umdk mixed repo kmod subdirectory GPL-2.0 rule (§5.7)",
            }
        if "/kernel_headers/" in f"/{path}":
            return {
                "repo": "openeuler/umdk",
                "branch": "master",
                "path": path,
                "expected_spdx": ["GPL-2.0+ WITH Linux-syscall-note", "GPL-2.0 WITH Linux-syscall-note"],
                "require_syscall_note": True,
                "forbid_mulan": True,
                "basis": "umdk kernel_headers UAPI copy syscall-note preservation (§5.7)",
            }
        return {
            "repo": "openeuler/umdk",
            "branch": "master",
            "path": path,
            "expected_spdx": ["MIT"],
            "require_syscall_note": False,
            "forbid_mulan": True,
            "basis": "umdk core userspace library MIT license (§5.7)",
        }

    if norm_repo in {"libcdma", "libummu", "ubctl", "ubutils"}:
        if "kernel_headers/" in path:
            return {
                "repo": f"openeuler/{norm_repo}",
                "branch": "openEuler-24.03-LTS-Next",
                "path": path,
                "expected_spdx": ["GPL-2.0+ WITH Linux-syscall-note", "GPL-2.0 WITH Linux-syscall-note"],
                "require_syscall_note": True,
                "forbid_mulan": True,
                "basis": f"{norm_repo} synced kernel UAPI header preserves Linux-syscall-note (§5.7)",
            }
        return {
            "repo": f"openeuler/{norm_repo}",
            "branch": "openEuler-24.03-LTS-Next",
            "path": path,
            "expected_spdx": ["MIT"],
            "require_syscall_note": False,
            "forbid_mulan": True,
            "basis": f"{norm_repo} root MIT license (§5.7)",
        }

    if norm_repo == "ubbot":
        return {
            "repo": "openeuler/UBBot",
            "branch": "master",
            "path": path,
            "expected_spdx": ["MulanPSL-2.0", "MIT"],
            "require_syscall_note": False,
            "forbid_mulan": False,
            "basis": "UBBot main repo default MulanPSL-2.0 (or retained MIT for migrated files)",
        }

    return {
        "repo": repo,
        "branch": "unknown",
        "path": path,
        "expected_spdx": [],
        "require_syscall_note": False,
        "forbid_mulan": False,
        "status": "pending_manual_license_check",
        "basis": "Unknown target repository; manual license verification required before delivery",
    }


def check_file_license(repo: str, rel_path: str, file_text: str) -> dict[str, Any]:
    rule = resolve_expected_license(repo, rel_path)
    matches = [m.strip() for m in SPDX_RE.findall(file_text[:1024])]
    detected = matches[0] if matches else None

    if rule.get("status") == "pending_manual_license_check":
        return {
            "ok": False,
            "status": "pending_verification",
            "repo": repo,
            "path": rel_path,
            "detected_spdx": detected,
            "expected_spdx": [],
            "reason": rule["basis"],
        }

    if rule["forbid_mulan"] and detected and "MulanPSL" in detected:
        return {
            "ok": False,
            "status": "forbidden_default_license_leak",
            "repo": rule["repo"],
            "path": rel_path,
            "detected_spdx": detected,
            "expected_spdx": rule["expected_spdx"],
            "reason": "UBBot default MulanPSL-2.0 must not be stamped onto target kernel/userspace business code",
        }

    if rule["require_syscall_note"]:
        if not detected or "Linux-syscall-note" not in detected:
            return {
                "ok": False,
                "status": "missing_syscall_note",
                "repo": rule["repo"],
                "path": rel_path,
                "detected_spdx": detected,
                "expected_spdx": rule["expected_spdx"],
                "reason": "UAPI / kernel_headers file must preserve WITH Linux-syscall-note",
            }

    if detected is None:
        return {
            "ok": False,
            "status": "missing_spdx_header",
            "repo": rule["repo"],
            "path": rel_path,
            "detected_spdx": None,
            "expected_spdx": rule["expected_spdx"],
            "reason": "Missing SPDX-License-Identifier header",
        }

    if detected not in rule["expected_spdx"]:
        return {
            "ok": False,
            "status": "license_mismatch",
            "repo": rule["repo"],
            "path": rel_path,
            "detected_spdx": detected,
            "expected_spdx": rule["expected_spdx"],
            "reason": f"Detected {detected!r} not in expected {rule['expected_spdx']}",
        }

    return {
        "ok": True,
        "status": "passed",
        "repo": rule["repo"],
        "path": rel_path,
        "detected_spdx": detected,
        "expected_spdx": rule["expected_spdx"],
        "basis": rule["basis"],
    }
