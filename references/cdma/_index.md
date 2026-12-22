# CDMA Reference Index

> CDMA 差异知识。当前已按 CVO A/A' 路线晋级为 live profile：
> `ub-leader | cdma` + build-only verification。硬件/远程 run 后置为验证债，
> 不再指向 legacy `remote-compiler` 作为 live runner。

## 模块概览
- 全称 / 定位：Crystal Direct Memory Access，基于 auxiliary bus 的跨节点 DMA 驱动。
- 上游代码路径：`drivers/ub/cdma/`、`include/ub/cdma/`、`include/uapi/ub/cdma/`、`libcdma/`。
- 关键子组件：队列与 CTP、segment 与 SVA、事件与 doorbell、停流、远程 UT。
- 编译方式：统一 workflow 的 live runner 先执行 build-only；kernel CDMA
  使用 Kbuild，user-space libcdma 使用 CMake。硬件 run / 远程 SSH run 后置。

## 目录导航
| 文件 | 内容 | 喂给阶段 |
|---|---|---|
| `architecture.md` | 分层与关键路径 | requirement / design |
| `api.md` | 内核态、用户态与 ioctl 接口 | design / develop / test |
| `data-structures.md` | 核心结构与资源生命周期 | design |
| `code-paths.md` | 文件到职责 | develop |
| `conventions.md` | CDMA 特有 hard gate | requirement / develop / review |
| `spec-protocol.md` | ABI、mmap 与跨态规则 | requirement / review |
| `test-conventions.md` | UT、STC、Mock 与远程编译 | test / verify |
| `verification-matrix.md` | 远程门禁、覆盖、性能与回归 | verify |
| `workflow-policy.md` | batch UT 与阶段顺序 | workflow 横切 |
| `failure-modes.md` | 故障模式库 | debug 横切 |
| `components/*.md` | 高风险组件 | 按需 |
