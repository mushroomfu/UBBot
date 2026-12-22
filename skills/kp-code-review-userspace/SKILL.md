---
name: kp-code-review-userspace
description: Optional C/C++ userspace UB library and CLI code review checklist loaded on demand by W02 for userspace repositories (umdk, libcdma, libummu, ubctl, ubutils). Embedded reference sub-groups are internal and not registered as standalone skills.
---

# kp-code-review-userspace (Optional W02 Userspace Domain Rules)

- **Origin**: Clean-room generalized under `MulanPSL-2.0` from `skills/kunpeng-code-review/skills/kp-code-review-userspace` (`4a0c483d`).
- **Scope**: Loaded on demand by W02 `code-review` for userspace repositories; not required for ordinary projects.
- **Six Internal Review Dimensions** (stored under internal `references/`, never registered as standalone skills):
  1. Public ABI & header installation completeness (`CMakeLists.txt`, exported symbols, `kernel_headers/` sync)
  2. Memory safety & lifetime (bounds, integer overflow, use-after-free, null checks)
  3. Thread safety & atomic/lock ordering across multi-queue poll/wait paths
  4. Return value & `errno` propagation consistency
  5. CLI output compatibility, timezone/format stability & backward-compatible options
  6. Build system, packaging & MIT / `kernel_headers` license boundary checks
