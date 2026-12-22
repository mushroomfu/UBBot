---
name: ub-compile
description: Unified UB build verification supporting both incremental/full module builds and RPM package verification. Reconciles ub-compile with legacy kernel-verify entries and emits structured v3 receipts.
---

# ub-compile (Unified Compile Verification)

- **Origin**: Migrated from `ub-drv-develop/skills/ub-compile` (`fcb1e403`), reconciling `skills/patch-compile-workflow/kernel-verify` (`4a0c483d`) and `common_info/skills/rpm_compile/kernel-verify` (`2e84c0d1`).
- **Engine**: `engines/compile_runner.py`.
- **Legacy Alias**: `kernel-verify`.

## Modes & Verification Contract

- `--mode module`: Builds target driver/userspace module against frozen baseline; header/Kconfig/new-file changes require full build rather than fast object rebuild.
- `--mode rpm`: Builds and verifies RPM artifacts independently from module builds.
- Missing toolchain or remote host returns `blocked` with explicit `recovery_condition`; skipped/dry-run returns `not_run` with explicit `reason`. Never emits `passed` without exit code 0 execution receipt.
