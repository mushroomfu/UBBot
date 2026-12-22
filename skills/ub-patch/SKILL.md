---
name: ub-patch
description: Unified patch generation, RFC 2822 metadata validation, Signed-off-by chain preservation, and target-repository SPDX license verification for W01 and W05. Absorbs legacy ub-patch-generate and ub-patch-validate rules.
---

# ub-patch (Unified Patch & Metadata Validator)

- **Origin**: Migrated from `ub-drv-develop/skills/ub-patch` (`fcb1e403`) with merged metadata/format rules from `skills/patch-compile-workflow/ub-patch-generate` and `ub-patch-validate` (`4a0c483d`).
- **Engine**: `engines/patch_engine.py` + `engines/license_resolver.py`.
- **Legacy Aliases**: `ub-patch-generate`, `ub-patch-validate`.

## Validation Rules

1. Unfold multi-line RFC 2822 `Subject:` headers before validating subject length and prefix.
2. Preserve original `From:` author identity and `Signed-off-by:` chain; reject missing sign-off when required.
3. Reject internal-only metadata leaks (`Change-Id:`, internal team tags, internal release tags).
4. Enforce section 5.7 target community repository license boundaries (`kernel` `GPL-2.0+`, UAPI `WITH Linux-syscall-note`, userspace `MIT` + synced `kernel_headers/` exception, `umdk` `src/usock/ums/kmod/` `GPL-2.0`). Never stamp `MulanPSL-2.0` onto target kernel/userspace business code.
5. Keep patch generation and validation strictly separate from remote PR submission (handled by W05 `community-delivery`).
