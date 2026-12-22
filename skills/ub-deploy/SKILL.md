---
name: ub-deploy
description: Generalized kernel RPM deployment and reboot planner for W01 (absorbs kernel-deploy-and-reset). Supports reboot, hardware-adapter cpu0-reset, and none modes; enforces module remote.deploy gate and separates RPM installation from active kernel verification.
---

# ub-deploy (Generalized Deployment & Reset — U10 / §5.4)

- **Origin**: Merges `ub-drv-develop/skills/ub-deploy` (`fcb1e403`) with generalized `skills/patch-compile-workflow/kernel-deploy-and-reset` (`4a0c483d`) under `MulanPSL-2.0`.
- **Legacy Alias**: `kernel-deploy-and-reset`.
- **Engine**: `engines/lab_ops.py:plan_kernel_deploy`.
- **Safety Boundaries**:
  - Installing UBBot or enabling W01 NEVER automatically deploys or reboots any host.
  - All current UB module manifests default `remote.deploy.available: false`; live deployment remains blocked until explicitly enabled and verified.
  - Supports `reboot`, `cpu0-reset` (requires user-configured `hardware_adapter`), and `none` (records RPM install status separately from active kernel status).
