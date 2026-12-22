# UBASE/UNIC STC Conventions

> ub-design skill 的 stc-design.md 协议在 ubase/UNIC 模块的专属注入：UNIC 模块表、ID 格式、源码路径、debugfs/printk 提取、用例结构、校验规则。stc-design.md 原生驱动 STC pipeline（analyst→collect→[P6]→generate→review + P1-P9）；本文件提供 UBASE/UNIC 专属细节。

## Applies-To
- stc-gen 阶段（design 子流程，develop 之前硬关门）

## UNIC 模块表（ID/名称/优先级/源文件）
完整 22 模块见 `stc-modules.md`。关键 P0 模块：

| 模块ID | 名称 | 优先级 | 源文件 |
|---|---|---|---|
| INIT | 初始化 | P0 | unic_main.c, unic_dev.c |
| NETDEV | 网络设备 | P0 | unic_netdev.c |
| TXRX | 收发路径 | P0 | unic_tx.c, unic_rx.c |
| CHANNEL | 通道 | P0 | unic_channel.c |
| MAC | MAC 地址 | P0 | unic_mac.c |

（VLAN/STATS/ETHTOOL/DEBUGFS/DCB 等 P1/P2 模块见 stc-modules.md）

## ID 格式
`UNIC-<MODULE>-<test_point>-NNN`（regex：`^UNIC-[A-Z]+-[a-z_]+-\d{3}$`），如 `UNIC-INIT-module_load-001`。

## 优先级定义
- `P0`：Must pass —— 关键功能
- `P1`：Should pass —— 重要功能
- `P2`：Nice to have —— 可选功能

## 测试类型
`FUNCTIONAL` / `PERFORMANCE` / `RELIABILITY` / `SECURITY` / `CONCURRENT`

## 文件路径约定
- 输入：`requirements.json`、`coverage_matrix.json`、`dependency_graph.json`、`<NAME>_STC_Testcases.json`（既有用例）
- 输出：`<NAME>_STC_Testcases.xlsx` / `<NAME>_STC_Testcases.json`、`review_report.{json,md}`（`<NAME>` 与输出目录格式见 stc-design.md 输出格式节）

## 常量
- MTU：`MTU_DEFAULT=1500`、`MTU_MIN=68`、`MTU_MAX=65535`、`MTU_JUMBO=9000`
- 影响级别：`CRITICAL`（全面回归）/ `HIGH`（重点回归）/ `MEDIUM`（部分回归）/ `LOW`（快速冒烟）

## 源码路径（collect 阶段 grep）
- UNIC 驱动：`drivers/net/ub/unic/`
- UBASE 驱动：`drivers/ub/ubase/`
- debugfs 提取：`grep -rn "debugfs_create_" drivers/net/ub/unic/ drivers/ub/ubase/`
- printk 关键字：`grep -rn "dev_\w\+(" drivers/net/ub/unic/ drivers/ub/ubase/`

## 关键接口（collect 提取）
- `net_device_ops`（UNIC 网络设备操作集）
- `ethtool_ops`
- debugfs 接口

## 用例结构
字段：`id/name/priority/risk_category/precondition/steps/verify_cmd/expected/recover/note`。完整字段说明见 `stc-test-case-structure.md`。

## 验证规则
- 必填字段：`id, name, priority, precondition, steps, verify_cmd, expected, recover, note`（recover 键必须存在；B 类允许空值——失败时系统可能已不可用，见 stc-design.md B 类规则）
- 必需环境变量：`NETDEV, NETDEV1, NETDEV2, IPADDR, NETMASK, TARGET_IP`
- 可选环境变量：`VLANID, VLANIP, OLDMAC, NEWMAC, MTU_DEFAULT, MTU_MIN, MTU_MAX, MTU_JUMBO, TARGET_IPV6, DEBUGFS_PATH`（完整定义见 stc-environment.md）
- 结构/内容/覆盖/一致性校验明细见 `stc-validation.md`（review FAIL 时由 fail loop 按需读取，逐条核对后再回写）

## 环境变量与拓扑
`env.sh` 配置（NETDEV、模块路径、IP 拓扑等）见 `stc-environment.md`。

## 模块依赖关系
> 权威源为 `stc-modules.md` 的模块定义（含 Python dict 版本，generate 脚本以该版为准）；本表为其摘要视图，两处须同步修改。

```
INIT -> 无依赖
NETDEV -> INIT
MAC -> INIT
VLAN -> NETDEV, MAC
TXRX -> NETDEV, MAC, CHANNEL
STATS -> TXRX
ETHTOOL -> NETDEV, STATS
DEBUGFS -> INIT
DCB -> NETDEV
CHANNEL -> INIT
RESET -> INIT
EVENT -> INIT
CMD -> INIT
GUID -> INIT
LB -> NETDEV
IP -> NETDEV
CRQ -> INIT
BOND -> NETDEV, IP
CONCURRENT -> NETDEV, MAC, VLAN
PERF -> TXRX
SECURITY -> NETDEV, MAC, VLAN
RELIABILITY -> INIT, NETDEV, TXRX
```

## 与旧 ubase-stc-create skill 的关系
旧 `ubase-stc-create`（外部独立 skill）的 context 知识已收敛进本目录（stc-conventions / stc-modules / stc-test-case-structure / stc-environment / stc-validation）；STC pipeline 与 P1-P9 原则由 `skills/ub-design/stc-design.md` 承载。不再依赖外部 skill 目录。
