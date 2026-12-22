# UDMA Data Structures

## Core Families

| Family | State or structure facts |
|---|---|
| Jetty | RESET, READY, SUSPENDED, ERROR, INVALID states; normal, DWQE, CCU types |
| JFS | Send queue buffers, SQ WQE operation data, atomic request data |
| JFR | Receive queue state, threshold limits, overflow and opcode validation |
| JFC | Completion queue state, CQE parsing, arm mode, completion merge |
| Segment | Access flags, token policy, PIN/NON_PIN/SVA modes, grant/revoke state |
| TID | Kernel/user modes, SVA bind/unbind xarray, token ID limits |
| TP | TPID/TPN, MAMI, UB/UBOE modes, RM/UM/RC/CTP transport semantics |
| EID | 128-bit identity, SEID/UE/GUID fields, xarray ownership |
| Doorbell | 4-byte SW DB entry, page bitmap, refcount, mutex |
| DFX | Debug switches and tables for major resource families |

## Transport Modes

| Mode | Meaning |
|---|---|
| RM | Reliable message-style transport |
| RC | Reliable connection-style transport |
| UM | Unreliable message-style transport |
| CTP | Control transport path |

## Invariants

- Resource ID allocation must be paired with deterministic free.
- Queue state must reject invalid opcode/state combinations.
- Doorbell page lifetime must be refcounted and protected by locks.
- Segment tokens must not be reused after revoke/free.
- EID and TP state must stay consistent across CtrlQ operations.
