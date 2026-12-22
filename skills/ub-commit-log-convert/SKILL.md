---
name: ub-commit-log-convert
description: Template-driven commit log converter for W05 (U10). Maps source issue/commit fields to target community submission formats via user-supplied YAML templates, preserves authors and Signed-off-by chains, flags missing fields without fabricating facts, and pipes directly into ub-patch validation.
---

# ub-commit-log-convert (Generalized Template-Driven — U10 / §5.4)

- **Origin**: Clean-room generalized under `MulanPSL-2.0` from `skills/patch-compile-workflow/ub-commit-log-convert` (`4a0c483d`).
- **Engine**: `engines/commit_log_converter.py`.
- **Public Example Templates**:
  - `templates/issue-to-openeuler-kernel.yaml`
  - `templates/conventional-to-userspace.yaml`
- **Guarantees**:
  - Zero hardcoded internal release prefixes or team tags.
  - Never mutates source `.patch` files in-place.
  - Preserves `From:` author, all `Signed-off-by:` lines, and exact unified diff bytes.
  - Explicitly flags missing required fields instead of guessing or fabricating values.
