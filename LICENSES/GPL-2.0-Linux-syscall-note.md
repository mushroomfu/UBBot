# Linux-syscall-note Exception Reference

Kernel UAPI headers in `openeuler/kernel` (`include/uapi/**`) and their synced
copies under userspace repositories (`kernel_headers/**`, `setub/kernel_headers/**`)
carry the Linux kernel UAPI syscall exception:

- `SPDX-License-Identifier: GPL-2.0+ WITH Linux-syscall-note`
- `SPDX-License-Identifier: GPL-2.0 WITH Linux-syscall-note`

Reference: https://docs.kernel.org/process/license-rules.html

UBBot's `engines/license_resolver.py`, `skills/ub-patch`, and `W05` delivery
preview explicitly check that:
1. UAPI headers and userspace `kernel_headers/` copies retain their original
   `WITH Linux-syscall-note` SPDX exception.
2. UBBot's default `MulanPSL-2.0` license is never stamped onto target kernel or
   userspace business source files.
