# UBASE/UNIC Code Paths

## Applies-To
- 语义阶段/子步骤：develop.implement
- 任务类型：feature / bugfix

## Load-When
- 开发阶段定位改动文件时

## Key-Rules（文件 → 职责）
| 文件 | 职责 | 常改场景 |
|---|---|---|
| `kernel/drivers/ub/ubase/ubase_dev.c` | device、auxiliary device、能力与生命周期 | probe、能力、activate、reset 回调 |
| `kernel/drivers/ub/ubase/ubase_cmd.c` | cmdq CSQ/CRQ | firmware 命令、timeout、错误路径 |
| `kernel/drivers/ub/ubase/ubase_ctrlq.c` | ctrlq 通道 | 服务消息、远端控制 |
| `kernel/drivers/ub/ubase/ubase_eq.c` | AEQ/CEQ | 中断与事件 |
| `kernel/drivers/ub/ubase/ubase_mailbox.c` | mailbox | mailbox-by-event |
| `kernel/drivers/ub/ubase/ubase_reset.c` | reset | 恢复、状态迁移 |
| `kernel/drivers/net/ub/unic/unic_dev.c` | UNIC device/channel | channel、MTU、RSS、service task |
| `kernel/drivers/net/ub/unic/unic_netdev.c` | netdev ops | open/stop、MAC、VLAN、通知链 |
| `kernel/drivers/net/ub/unic/unic_hw.c` | UNIC firmware 封装 | speed、FEC、RSS、MTU、promisc |
| `kernel/drivers/net/ub/unic/unic_tx.c` | TX 数据路径 | SQ、描述符、DMA、清理 |
| `kernel/drivers/net/ub/unic/unic_rx.c` | RX 数据路径 | RQ、CQ、NAPI、page pool |

## Required-Checks
- [ ] 变更落在 `_manifest.code_roots` 范围内
- [ ] 新增文件同步更新 Makefile/Kconfig
- [ ] 公共 API 变更同步头文件、调用方和 LLT

## Pitfalls
- 只改 UNIC 调用方不核对 UBASE 公共 API，会在混合路径留下断层。
- 新增 firmware 命令时漏补 LLT mock 和错误路径，回归会晚到远程执行阶段才暴露。

## Examples
- 新增 ethtool queue 配置：`unic_ethtool.c`、`unic_dev.c`、必要的 `unic_hw.c` 命令封装及 LLT。
