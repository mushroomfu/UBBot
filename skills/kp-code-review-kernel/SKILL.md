---
name: kp-code-review-kernel
description: Optional Linux kernel and UB driver domain code review checklist loaded on demand by W02 for kernel repositories. Embedded reference sub-groups are internal and not registered as standalone skills.
---

# kp-code-review-kernel (Optional W02 Kernel Domain Rules)

- **Origin**: Clean-room generalized under `MulanPSL-2.0` from `skills/kunpeng-code-review/skills/kp-code-review-kernel` (`4a0c483d`).
- **Scope**: Loaded on demand by W02 `code-review` when reviewing Linux kernel / UB driver patches. Ordinary non-UB projects do not require this skill.
- **Six Internal Review Dimensions** (stored under internal `references/`, never registered as standalone skills):
  1. Concurrency & locking symmetry (`spin_lock`/`mutex`/`rcu` acquisition & error-path unwind)
  2. Resource & DMA lifecycle (`alloc`/`free`, refcount balance, probe/remove symmetry)
  3. UAPI & ABI compatibility (`include/uapi/**` struct padding, backwards compatibility, `Linux-syscall-note`)
  4. Error codes, integer overflow & bounds validation (user-space copy & ioctl validation)
  5. Reset, hotplug & workqueue teardown (`cancel_work_sync`, `cancel_delayed_work_sync`)
  6. Kconfig, modular build (`m` vs `y`) & symbol export consistency
