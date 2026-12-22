# CDMA Data Structures

## Applies-To
- 子步骤：design.data-structures

## Key-Rules
- `struct cdma_dev`：设备根对象，持有能力、资源表、doorbell、事件和 SVA 状态。
- `struct cdma_context`：上下文，持有 tid、SVA 绑定、queue 与 segment 列表。
- `struct cdma_queue`：复合队列，关联 JFS、JFC 与 TP。
- `struct cdma_base_jfs`：发送队列、SQ 缓冲、索引和 doorbell。
- `struct cdma_base_jfc`：完成队列、CQ 缓冲、owner 位、索引和事件回调。
- `struct cdma_segment`：DMA segment，持有 handle、SVA、长度与 token。
- 资源 ID 多由 IDR 管理；分配、引用、销毁和错误路径必须对称。

## Required-Checks
- [ ] 新字段布局已评估 KABI / ABI 影响
- [ ] 热路径字段避免 false sharing
- [ ] IDR、refcount、锁和 goto 回收链保持对称
- [ ] reset / stop-flow 后状态转换合法

## Pitfalls
- 队列、segment 或 context 错误路径漏回收会造成资源泄漏。
- 释放对象后仍通过异步事件访问会造成 UAF。
