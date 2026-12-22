# UDMA API Reference

UDMA APIs are distributed across user library glue, UBCORE-facing kernel operations, and hardware-specific component operations.

## Component API Areas

| Area | Typical operations |
|---|---|
| Jetty | create, modify state, post, flush, destroy |
| JFS | create send queue, post send/write/read/atomic, destroy |
| JFR | create receive queue, post receive, threshold handling, destroy |
| JFC | create completion queue, arm, poll, parse CQE, destroy |
| Segment | register, grant, revoke, unmap, destroy |
| TID | allocate/bind/unbind/free token identity |
| TP | create/modify/destroy transport path |
| EID | create/query/destroy entity identity |
| Doorbell | allocate/map/free doorbell pages |
| DFX | query tables, enable debug switches, dump runtime state |

## Operation Families

JFS operation coverage must include send, send-with-immediate, send-with-invalidate, write, write-with-immediate, read, compare-and-swap, fetch-and-add, NOP, and invalid opcode paths.

## State Contract

State transitions must be explicit for Jetty, JFS, JFR, JFC, and TP. Invalid state transitions should return clear errors and must not leak resources or leave queues armed.

## UMMU Boundary

Segment and TID APIs cross into UMMU concepts. Do not duplicate UMMU permission or SVA semantics in UDMA; keep the boundary explicit and covered by integration tests.
