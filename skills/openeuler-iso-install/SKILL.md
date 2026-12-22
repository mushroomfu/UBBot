---
name: openeuler-iso-install
description: Generalized openEuler ISO provisioning planner for W01 optional environment setup (U10). Parameterizes OS version, ISO image, target host, boot mode, and optional BMC adapter; supports offline dry-run preview and version-match skip.
---

# openeuler-iso-install (Generalized — U10 / §5.4)

- **Origin**: Clean-room generalized under `MulanPSL-2.0` from `skills/patch-compile-workflow/openeuler-iso-install` (`4a0c483d`).
- **Engine**: `engines/lab_ops.py:plan_iso_install`.
- **User Configuration**: OS version, ISO path, explicit target host (refuses RFC 5737 doc example IPs), bootloader mode, and optional BMC power-management adapter.
- **Offline Preview**: Supports `--dry-run` plan generation without lab hardware, skips installation when target OS version already matches, and operates without BMC when BMC is unconfigured.
