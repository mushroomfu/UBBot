# UMMU Verification Matrix

| Area | Required evidence | Current manifest status |
|---|---|---|
| User API | allocate/free/grant/ungrant unit tests with negative cases | Deferred by CVO option B |
| MAPT | ENTRY and TABLE tests, permission encoding, queue command coverage | Deferred by CVO option B |
| S1 translation | KUnit/kselftest for S1 config and invalidation | Deferred by CVO option B |
| S2 translation | KUnit/kselftest for S2 and nested paths | Deferred by CVO option B |
| IOMMU integration | probe/init, queues, interrupts, IOPF/PRI tests | Deferred by CVO option B |
| Error cleanup | partial allocation and grant failure cleanup | Deferred by CVO option B |
| Performance | queue and translation stress tests where available | Deferred by CVO option B |

## Current Verification Level

CVO selected option B: do not add UMMU tests yet. The live-profile candidate therefore uses explicit **build-only** verification:

- `UMMU_BUILD_ONLY=1` is the runner default.
- A passing report must state `build_only: 1`.
- The report must include a detail that tests were intentionally not run.
- This is not equivalent to unit/KUnit coverage and must not be described as a test pass.

## Required Before Live Profile

1. A durable verification runner checked into the repository.
2. Stable command output with non-zero failure propagation.
3. Durable local report artifact.
4. Cross-individual review confirming the runner is real and not a placeholder.

These now exist for the G2 manifest profile. Route switching is a separate G3 decision and still requires CVO signoff plus source-run evidence or explicit acceptance of first-live-first-run risk.

## Runner Candidate Status

- Candidate path: `references/ummu/scripts/ut_workflow.sh`
- Current gate: skills-first route promotion selected by CVO; route can switch before the real-source transcript.
- Covered by fake-mode tests: preflight failure, configure failure, unit failure, zero-tests failure, missing system device failure, success report generation, CMake build-only, Kbuild auto-detect, Kbuild build-only, and Kbuild missing-kernel-root failure.
- Source dry-run targets:
  - user-mode CMake: `<WORKSPACE>/libummu` via `UMMU_SOURCE_DIR`
  - kernel Kbuild: `<WORKSPACE>/kernel/drivers/iommu/hisilicon` via `UMMU_SOURCE_DIR`
- Verification debt remains open until a real-source build-only transcript or stricter test runner evidence exists.
