# UMMU Spec And Protocol

## Capability Registers

| Register area | Meaning |
|---|---|
| CAP2 | Stage-1 and Stage-2 capability signals |
| CAP5 | MAPT support and related capability bits |
| CR0 | Enable and mode control bits |
| TECT/TCT | Translation context table configuration |

## Protocol Concepts

| Concept | Meaning |
|---|---|
| TID | Translation identifier owned by user/kernel state |
| EID | Entity identity used by upper layers and translation contexts |
| PASID | Process address space identity used in SVA-style paths |
| IOPF | I/O page fault path requiring deterministic recovery |
| PRI | Page request interface for faulted translations |

## Translation Modes

- DMA mode uses device-visible addresses and explicit permissions.
- KSVA maps kernel-space virtual address workflows.
- USVA maps user-space virtual address workflows.
- Nested mode composes S1 and S2 and must not be tested as a single flat mapping.

## Interrupts And Queues

MSI, event queues, and management command queues are part of the protocol surface. Tests and diagnostics must preserve queue opcode, owner, status, and completion information when failures happen.

## Compatibility

The ioctl magic and command numbering are ABI-sensitive. Do not renumber commands or resize UAPI structs without an explicit compatibility plan and review.
