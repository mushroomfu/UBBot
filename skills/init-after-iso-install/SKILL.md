---
name: init-after-iso-install
description: Generalized post-ISO host initialization checklist generator for W01 optional environment setup (U10; legacy alias init_after_ISO_install). Separates network config, SSH connectivity, and UB driver verification per project.
---

# init-after-iso-install (Generalized — U10 / §5.4)

- **Origin**: Clean-room generalized under `MulanPSL-2.0` from `skills/patch-compile-workflow/init_after_ISO_install` (`4a0c483d`).
- **Legacy Alias**: `init_after_ISO_install`.
- **Engine**: `engines/lab_ops.py:generate_post_iso_init`.
- **Isolation**: Saves checklists under `<project>/.ubbot-workspace/env-init/<project>/` so configurations never leak across projects; unexecuted UB driver checks are strictly marked `not_run`.
