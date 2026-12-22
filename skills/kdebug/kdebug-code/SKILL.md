---
name: kdebug-code
description: Internal W04 sub-skill for code-level root-cause localization (routed exclusively by parent kdebug entrypoint).
---

# kdebug-code (Internal Branch of kdebug)

Focuses on kernel driver and userspace code defects (race conditions, timestamp/clock errors, register/field decoding mismatches, error-code propagation). Always binds findings to actual observed logs and source lines.
