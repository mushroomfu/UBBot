# UMMU Reference Index

UMMU is the unified memory management module below UDMA. It exposes user-mode allocation and permission APIs, maps those requests to kernel ioctl/mmap control paths, and programs the hardware IOMMU translation resources.

This profile is live under `ub-leader | ummu`. It has a reviewed `_manifest.yaml`
and a durable local runner at `references/ummu/scripts/ut_workflow.sh`. The current
verification level is **build-only** by CVO direction: the runner can compile CMake
or Kbuild sources and writes a durable `test_report.md`, but it must not be described
as a KUnit/kselftest pass until a stricter test runner or real-source transcript closes
the verification debt.

## Reference Set

| File | Purpose |
|---|---|
| `architecture.md` | User/kernel/hardware split, translation modes, main workflows |
| `api.md` | Public UMMU API, ioctl/mmap surface, command semantics |
| `data-structures.md` | User and kernel structures, queues, tables, state holders |
| `code-paths.md` | Real source roots and expected implementation files |
| `conventions.md` | Naming, UAPI, ABI, error-handling, and design rules |
| `spec-protocol.md` | Hardware register, translation, interrupt, and protocol facts |
| `test-conventions.md` | KUnit/kselftest/test-runner conventions and coverage expectations |
| `verification-matrix.md` | Required verification coverage by phase and feature |
| `workflow-policy.md` | UMMU-specific workflow and review policy |
| `failure-modes.md` | Known failure modes and required diagnostics |
| `components/` | Module-specific high-risk subsystems |

## Components

| Component | File | Scope |
|---|---|---|
| MAPT | `components/mapt.md` | MAPT tables, entries, queue commands, permission encodings |
| Stage-1 translation | `components/stage1-translation.md` | S1 configuration, VA translation, USVA/KSVA interactions |
| Stage-2 translation | `components/stage2-translation.md` | S2/nested mode, IOVA/IPA mapping, VM use cases |
| IOMMU integration | `components/iommu-integration.md` | Linux IOMMU driver, queues, interrupts, IOPF, device nodes |

## Live Manifest Boundary

`references/ummu/_manifest.yaml` is present and is loaded by `smoke.py` as a live
profile. It intentionally declares `verification_level: build-only` and keeps
`compatibility.legacy_adapter: ummu-workflow` with an exit condition so the bridge
does not become permanent.

The route is already canary-switched. Future work should close the build/test
verification debt, not revert the manifest to a draft state.
