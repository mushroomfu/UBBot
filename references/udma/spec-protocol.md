# UDMA Spec And Protocol

## Stack Protocol

UDMA participates in the UB stack below UBCORE and above UMMU. UBCORE-facing APIs should remain stable while UDMA handles hardware-specific resources.

## Queue Families

| Family | Protocol role |
|---|---|
| JFS | Send/write/read/atomic operation submission |
| JFR | Receive operation handling |
| JFC | Completion queue and CQE parsing |
| Jetty | Data path object that binds queue families and transport mode |

## Memory And Token Protocol

Segment and TID handling must preserve:

- LOCAL_ONLY, READ, WRITE, and ATOMIC access classes
- TOKEN_NONE and PLAIN_TEXT token policies
- SVA bind/unbind state
- PIN, NON_PIN, and SVA mode distinctions
- integration with UMMU permission and translation identity

## Transport Protocol

TP handles TPID/TPN, MAMI, UB/UBOE mode, and RM/UM/RC/CTP transport behavior. CtrlQ operations must preserve command status and failure diagnostics.

## Diagnostics Protocol

DFX tables exist for Jetty, JFR, JFS, JFC, Segment, EID, and Jetty Group. Debug switches must not alter normal resource lifetime or hide failures.
