# UMMU Component: MAPT

MAPT is the UMMU memory access permission table path. It supports ENTRY and TABLE modes and carries permission bits for read, write, and atomic access.

## Key Structures

| Structure | Role |
|---|---|
| `ummu_mapt_info` | MAPT configuration and current mapping metadata |
| `ummu_mapt_entry_node` | ENTRY-mode mapping holder |
| `ummu_mapt_table_node` | TABLE-mode node |
| `ummu_mapt_table_ctx` | Table lifecycle and ownership |
| `ummu_mapt_cmd_entry` | Command queue entry |
| `ummu_mapt_cpl_entry` | Completion entry |

## Required Coverage

- ENTRY mode and TABLE mode
- read/write/atomic permission combinations
- invalid permission values
- partial allocation rollback
- command completion error propagation

## Review Focus

MAPT changes need special review for permission encoding, cleanup ordering, and queue diagnostics.
