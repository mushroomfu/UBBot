# UBUS Architecture

## Applies-To
- 语义阶段/子步骤：requirement.domain-knowledge / design.architecture
- 任务类型：feature / bugfix / optimization

## Load-When
- 用户提到 UBUS、总线驱动、UBFI、UDEV 或任一子组件
- 影响分析触及 `drivers/ub/ubus/` 或 `include/ub/ubus/`

## Key-Rules
- 整体架构：common 层提供 UB 协议通用逻辑；vendor-specific 层实现硬件相关 ops；services 层承载 RAS、热插拔和 GUCD。
- 关键路径：模块初始化 → bus/controller 注册 → services 初始化 → 枚举拓扑 → entity 注册 → 资源管理。
- 消息路径：上层请求 → `message_ops` → 通用消息封装 → vendor 队列 → 完成回调。
- 新增硬件能力优先扩展 ops，禁止把 vendor 逻辑塞回 common 层。

## Required-Checks
- [ ] 架构变更是否影响跨态（用户态↔内核态）接口
- [ ] 是否需要走 KABI/ABI reservation（见 conventions.md）

## Pitfalls
- common 与 vendor 边界混写会导致硬件差异泄漏到协议层。
- 修改 reset、RAS、hotplug 任一路径时，必须联动检查另外两条恢复路径。

## Examples
```text
common protocol layer
  -> controller/entity/resource
  -> services(ras, hotplug, gucd)
  -> vendor-specific ops
```
