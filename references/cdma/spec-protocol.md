# CDMA Spec Protocol

## Applies-To
- 子步骤：requirement.spec-basis / review.spec-review

## Normative-Sources
| 来源 | 适用范围 | 必须满足的约束 |
|---|---|---|
| `cdma/opus4.6/cdma-dev/references/cdma_interfaces.md` | ioctl、mmap、导出 API | 以既有接口和状态码为准 |
| `cdma/opus4.6/cdma-dev/references/cdma_flows.md` | 资源与数据路径 | 以既有调用链确定插入点 |
| 真实源码 | 所有实现细节 | reference 仅作索引，修改前读源码确认 |

## Register-And-Protocol-Rules
- 仓库内没有可引用的版本化硬件寄存器规范；寄存器改动不得凭空补值。
- 跨态契约包括 ioctl 结构、mmap offset、事件 fd 和 ABI 头文件副本。
- 数据结构扩展优先末尾追加或 reservation；破坏布局前必须给出兼容方案。
- JFC page 与 JFS DSQE doorbell mmap 类型不得互换。

## Required-Checks
- [ ] 设计引用的函数、结构和状态码已由源码确认
- [ ] ABI / KABI 兼容影响已记录
- [ ] mmap、ioctl 与事件边界已验证

## Pitfalls
- 只引用摘要文档而不读真实源码，会把过时接口带入设计。
