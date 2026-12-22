# UBASE/UNIC Data Structures

## Applies-To
- 语义阶段/子步骤：design.data-structures
- 任务类型：feature / bugfix

## Load-When
- 设计涉及状态机、队列、DMA、firmware 消息或 channel 重建

## Key-Rules
- UBASE 核心设备状态承载硬件资源、cmdq、ctrlq、eq、reset 与 auxiliary device 生命周期。
- cmdq 使用 CSQ/CRQ 环形队列；描述符数量、PI/CI、doorbell 和 timeout 语义必须按现有路径复用。
- `struct unic_dev` 是 UNIC 主设备；包含 UBASE 公共体、channel、capability、vport、统计和 service task。
- `struct unic_channels` 维护 SQ/RQ/CQ、NAPI、深度、RSS、聚合参数、`mutex` 和状态位。
- TX/RX 描述符和 DMA buffer 生命周期必须与队列创建、销毁和 reset 对称。

## Required-Checks
- [ ] 新增字段的生命周期和锁保护明确
- [ ] firmware 字段偏移、对齐、字节序和保留位已确认
- [ ] 环形队列 wrap、空满判断和错误路径覆盖
- [ ] DMA map/unmap、alloc/free 对称

## Pitfalls
- PI/CI wrap 或 queue depth 判断错误会造成越界、队列卡死或数据丢失。
- reset 与异步事件并发时，旧上下文可能在释放后仍被访问。

## Examples
- UNIC channel 热修改必须在 `channels.mutex` 保护下执行，并在失败时回滚旧配置。
