# UBUS Data Structures

## Applies-To
- 语义阶段/子步骤：design.data-structures
- 任务类型：feature / bugfix

## Load-When
- 设计涉及新增/修改核心结构体、状态机、引用计数

## Key-Rules
- `struct ub_entity`：UB 设备实体；枚举创建，移除或热插拔回收。
- `struct ub_bus_controller`：总线控制器；承载端口、消息和 vendor ops。
- `message_ops`：消息发送与完成路径。
- `ub_manage_subsystem_ops`：vendor 管理子系统挂接点。
- RAS 恢复条目：错误级别、端口或设备目标、异步恢复上下文。
- 资源所有权：注册成功后必须在失败回滚、卸载和热插拔移除路径对称释放。

## Required-Checks
- [ ] 新增字段是否影响 KABI（结构体大小/布局）
- [ ] 并发访问字段是否有锁保护
- [ ] 资源释放路径对称

## Pitfalls
- reset 与 hotplug 并发时，entity 生命周期和状态标记容易失配。
- RAS 工作队列异步执行时，必须保证恢复上下文仍然有效。

## Examples
- ops 扩展必须走 KABI reservation；不直接追加破坏布局的字段。
