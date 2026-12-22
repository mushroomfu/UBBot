# UMMU Failure Modes

| Failure mode | Risk | Required handling |
|---|---|---|
| Missing device node | Tests pass locally but fail on target | Report `/dev/ummu/tid` availability and permissions |
| Partial TID allocation | Resource leak or stale identity | Cleanup all subordinate state on failure |
| Grant failure after MAPT allocation | Leaked table/entry/segment resources | Test rollback path explicitly |
| Permission bit pass-through | Unauthorized memory access | Validate permission enum before programming |
| S1/S2 confusion | Wrong translation domain | Separate tests and docs for each mode |
| Queue opcode mismatch | Silent hardware command failure | Preserve opcode/status/completion diagnostics |
| IOPF/PRI recovery gap | Device hang or data corruption | Test fault path and invalidation behavior |
| UAPI layout drift | ABI break | Require compatibility review for struct changes |
| Build-only report misread as test pass | Route is live but KUnit/kselftest did not run | Preserve `build_only: 1`, tests-not-run text, and verification debt until stricter evidence exists |

## Diagnostic Rule

Remote, kernel, or build-only failures must retain command, return code, stderr/stdout
tail, selected source/kernel root, and any generated report path. A "failed" boolean
without diagnostics is not acceptable for live promotion or debt closure.
