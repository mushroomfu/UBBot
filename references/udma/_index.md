# UDMA Reference Index

UDMA is the Unified DMA kernel driver profile in the UB stack. It sits below UBCORE and above UMMU, with user/kernel split implementation and a multi-agent development process captured in the existing `udma_develop_team` assets.

This profile is now routed through the unified skills layer with an explicit `_manifest.yaml`. UDMA still does not have a real durable module-level verification runner equivalent to the UBASE `ut_workflow.sh` precedent, so the manifest uses a fail-closed deferred verification runner until that work is completed.

## Reference Set

| File | Purpose |
|---|---|
| `architecture.md` | Stack position, user/kernel split, component topology |
| `api.md` | User/kernel API areas and component-facing operations |
| `data-structures.md` | Jetty/JFS/JFR/JFC/Segment/TID/TP/EID/DB/DFX state |
| `code-paths.md` | Real source and knowledge paths from the current assets |
| `conventions.md` | Kernel, UT, team, and review conventions |
| `spec-protocol.md` | Transport, CtrlQ, token, segment, and UB protocol facts |
| `test-conventions.md` | UT/STC compile/run conventions and runner limitations |
| `verification-matrix.md` | Coverage matrix and live-manifest prerequisites |
| `workflow-policy.md` | Multi-agent workflow and unified profile policy |
| `failure-modes.md` | Known risks and required diagnostics |
| `components/` | UDMA-specific high-risk subsystems |

## Components

| Component | File | Scope |
|---|---|---|
| Jetty | `components/jetty.md` | Jetty lifecycle, transport modes, post/flush paths |
| JFC/JFR/JFS | `components/jfc-jfr-jfs.md` | Completion, receive, and send queue families |
| Segment | `components/segment.md` | Memory registration, token, SVA, access policy |
| TID/TP | `components/tid-tp.md` | Token identity and transport path management |
| EID/Doorbell/DFX | `components/eid-doorbell-dfx.md` | Entity identity, doorbell pages, diagnostics |

## Manifest Status

`references/udma/_manifest.yaml` exists to let `ub-leader --module udma` load the UDMA reference set and execution policy. Its verification entry is intentionally marked `verification_level: deferred` and calls `skills/ub-compile/scripts/deferred_verification.py`, which writes a durable report and exits non-zero.

The routing row is canary-switched to `ub-leader | udma` by CVO direction. Real compile/test verification remains a separate debt and must not be described as complete until a real runner replaces the deferred one.
