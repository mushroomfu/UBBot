# UNIC Channel Component

## Load-When
- 变更涉及 channel、RSS、TX/RX、NAPI、ethtool queue 或 reopen

## Key-Rules
- `channels.mutex` 保护 channel 资源修改。
- 更新需覆盖旧 channel 关闭、新配置创建、失败回滚和重新打开。
- TX/RX DMA、CQ、SQ、RQ 与 NAPI 资源必须成对创建和销毁。

## Required-Checks
- [ ] netdev up/down 两种状态都已设计
- [ ] 失败注入覆盖每个资源分配阶段
- [ ] 性能基线按同 workload 对比
