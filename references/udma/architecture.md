# UDMA Architecture

UDMA is part of the UB stack:

`liburma -> libudma -> ubcore -> udma -> UMMU`

The module provides the hardware-specific DMA/RDMA-style implementation below UBCORE and depends on UMMU for memory translation and SVA-related mapping behavior.

## Implementation Split

| Area | Scope |
|---|---|
| User mode | `udma_user/`, user library glue, user-visible operations |
| Kernel mode | `udma_kernel/`, driver resources, queues, CtrlQ, interrupts |
| Hardware integration | Jetty, JFS, JFR, JFC, Segment, TID, TP, EID, doorbell, DFX |
| UMMU integration | Segment/TID/SVA mapping and translation identity |

## Major Subsystems

- Jetty: work object and high-level data path state.
- JFS/JFR/JFC: send, receive, and completion queue families.
- Segment: memory registration and access policy.
- TID/TP/EID: identity and transport path management.
- Doorbell: userspace/kernel notification pages.
- DFX: diagnostics, debug tables, and runtime visibility.

## Team Architecture

The existing UDMA workflow is multi-agent: team lead, architect, developer, QA engineer, and debug expert. That team structure remains a UDMA execution detail and does not require additional manifest schema fields.
