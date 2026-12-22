# CDMA Architecture

## Applies-To
- 子步骤：requirement.domain-knowledge / design.architecture
- 任务类型：feature / bugfix / optimization

## Key-Rules
- CDMA 是 Linux auxiliary bus 驱动，分为用户态库、内核态驱动和 ubase 硬件抽象层。
- 用户态通过 ioctl、mmap 和事件 fd 进入内核态；内核态通过 ubase 完成寄存器、中断和 DMA 映射。
- 主资源链：device -> context -> queue -> JFC / CTP / JFS；数据链：segment -> SQE -> doorbell -> CQE。
- 数据路径包括 DMA read/write、SQE 构造、doorbell 写入和 CQE 轮询；设计必须避免不必要分配、长锁区和日志。
- 控制路径包括 probe/remove、context、queue、segment、reset 与 stop-flow。

## Required-Checks
- [ ] 新能力插入点属于数据路径还是控制路径已明确
- [ ] 跨态接口、资源回收和 ubase 依赖影响已分析
- [ ] 数据路径性能风险有基线验证计划

## Pitfalls
- 把控制路径检查塞进 DMA 热路径，会造成吞吐回退。
- 只实现用户态或内核态一侧，会让 ioctl / mmap 契约漂移。

## Examples
```text
dma_write
  -> cdma_write
  -> cdma_u_post_jfs_wr
  -> cdma_post_sq_wr
  -> SQE + doorbell
  -> CQE poll
```
