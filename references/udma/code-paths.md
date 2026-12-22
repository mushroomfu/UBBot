# UDMA Code Paths

## Canonical Driver Path

The code-review skill identifies the kernel driver root as:

`kernel/drivers/ub/urma/hw/udma/`

## Expected Files

| File | Scope |
|---|---|
| `udma_main.c` | Driver entry and top-level lifecycle |
| `udma_ctl.c` | Control path |
| `udma_cmd.c` | Command handling |
| `udma_common.c` | Shared helpers |
| `udma_jetty.c` | Jetty lifecycle and data path |
| `udma_jfs.c` | Send queue |
| `udma_jfr.c` | Receive queue |
| `udma_jfc.c` | Completion queue |
| `udma_segment.c` | Segment registration and access |
| `udma_tid.c` | Token identity |
| `udma_db.c` | Doorbell pages |
| `udma_dfx.c` | Diagnostics |
| `udma_ctx.c` | Context state |
| `udma_eq.c` | Event queue |
| `udma_eid.c` | Entity identity |
| `udma_ctrlq_tp.c` | Control queue transport path |
| `udma_mue.c` | MUE integration |
| `udma_jetty_group.c` | Jetty group |

## Knowledge Sources

| Path | Purpose |
|---|---|
| `udma/udma_develop_team/references/udma_*_skill.md` | Component knowledge docs |
| `udma/UT/SKILL.md` | Prompt-driven UT workflow |
| `udma/UT_compile/SKILL.md` | Compile command templates |
| `udma/STC/SKILL.md` | System test workflow |
| `udma/code_review/udma-code-review.md` | Review focus and risk list |

## Path Policy

Future manifests must use repository-relative paths. Knowledge-source paths in this file are descriptive evidence, not manifest-ready code roots.
