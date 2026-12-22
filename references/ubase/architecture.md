# UBASE/UNIC Architecture

## Applies-To
- 语义阶段/子步骤：requirement.domain-knowledge / design.architecture
- 任务类型：feature / bugfix / optimization

## Load-When
- 用户提到 UBASE、UNIC、cmdq、ctrlq、mailbox、reset、netdev、ethtool、TX/RX 或 channel
- 影响分析触及本 profile 的任一 `code_roots`

## Key-Rules
- UBASE 是公共底座：管理 UB auxiliary device、硬件资源、命令队列、事件队列、mailbox、reset、QoS 与统计。
- UNIC 是网络层：在 UBASE auxiliary device 上注册 netdev，承载 open/stop、ethtool、channel、TX/RX、NAPI、VLAN 与地址通知。
- firmware 交互优先走 UBASE cmdq/ctrlq 封装；UNIC 不应绕过公共层直接复制底层机制。
- 典型初始化：UBASE device probe → 资源与队列初始化 → auxiliary device → UNIC probe → channel/netdev 初始化。
- UNIC channel 变更受 `channels.mutex` 保护，并需考虑关闭、重建和回滚。

## Required-Checks
- [ ] 需求属于 UBASE 核心、UNIC 网络层或混合路径
- [ ] UBASE 与 UNIC 边界没有倒置
- [ ] 初始化、失败回滚、卸载路径对称
- [ ] 变更是否影响 firmware、kernel API 或 KABI

## Pitfalls
- 在 UNIC 层复制 cmdq 逻辑会让 firmware 错误处理和 reset 语义分叉。
- 只实现 channel 创建不补销毁和回滚，会在 reopen 或 reset 路径泄漏资源。

## Examples
```text
UNIC ethtool request
  -> UNIC netdev/channel logic
  -> UBASE public API
  -> cmdq or ctrlq
  -> firmware
```
