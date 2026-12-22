# UDMA Component: JFC/JFR/JFS

JFC, JFR, and JFS are the completion, receive, and send queue families.

## JFC

- Completion queue states: INVALID, VALID, ERROR.
- Types include normal, STARS, and CCU.
- Required behavior includes arm, poll, CQE parse, completion merge, and lockless queue safety.

## JFR

- Receive queue states include RESET, READY, ERROR, INVALID.
- Required behavior includes threshold limits, overflow detection, and opcode validation.

## JFS

- Send queue operations include SEND, SEND_WITH_IMM, SEND_WITH_INVALID, WRITE, WRITE_WITH_IMM, READ, CAS, FAA, NOP, and INVALID.
- Atomic operations require explicit data and permission coverage.

## Review Focus

Queue-family changes need invalid opcode tests, queue-state tests, and diagnostics that include opcode and queue identity.
