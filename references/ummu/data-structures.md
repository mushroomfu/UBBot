# UMMU Data Structures

## User-Mode Structures

| Structure | Role |
|---|---|
| `ummu_ctx_info` | Per-context state for API calls and resource ownership |
| `ummu_mapt_info` | MAPT configuration and mapping metadata |
| `ummu_mapt_entry_node` | Individual MAPT entry node |
| `ummu_mapt_table_node` | MAPT table node |
| `ummu_mapt_table_ctx` | MAPT table context and lifecycle state |
| `ummu_data_info` | Data buffer or mapping descriptor |
| `ummu_seg_info` | Segment metadata used by grant/ungrant |
| `ummu_mapt_cmd_entry` | MAPT command queue entry |
| `ummu_mapt_cpl_entry` | MAPT completion queue entry |

## Kernel Structures

| Structure | Role |
|---|---|
| `ummu_device` | Top-level kernel device state |
| `ummu_capability` | Hardware capability snapshot |
| `ummu_tct_desc` | Translation context table descriptor |
| `ummu_s1_cfg` | Stage-1 translation configuration |
| `ummu_s2_cfg` | Stage-2 translation configuration |
| `ummu_queue` | Generic queue holder |
| `ummu_mcmdq` | Management command queue |
| `ummu_evtq` | Event queue |
| `ummu_tect_cfg` | TECT configuration |
| `ummu_tecte_data` | TECT entry data |

## Invariants

- A TID must not outlive the resources it owns.
- MAPT entry/table nodes must have deterministic cleanup on partial failure.
- Queue command and completion entries must be validated for length, opcode, and ownership before use.
- S1 and S2 configs must be explicit in state structures; nested mode cannot infer missing config from defaults.
