# CDMA Code Paths

## Applies-To
- 子步骤：develop.implement

## Key-Rules
| 路径 | 职责 | 常改场景 |
|---|---|---|
| `drivers/ub/cdma/` | 内核驱动 | probe、资源、ioctl、事件、数据路径 |
| `include/ub/cdma/` | 内核导出头 | 新增内核 API |
| `include/uapi/ub/cdma/` | UAPI ABI | ioctl 与跨态结构 |
| `libcdma/` | 用户态库 | API、命令封装、queue、event |
| `libcdma/kernel_headers/cdma_abi.h` | 用户态 ABI 副本 | UAPI 同步 |
| `cdma/cdma_develop/scripts/` | 分析、风格与生成辅助（外部工具区） | 静态检查 |
| `cdma/remote-compiler/scripts/` | SSH 编译编排（外部工具区，legacy） | 远程 compile / run |

## Required-Checks
- [ ] 改 UAPI 时同步用户态 ABI 副本
- [ ] 新文件加入 Makefile 或 CMakeLists
- [ ] 非源码报告不落入源码目录

## Pitfalls
- 忘记同步构建文件会在远程编译阶段才暴露。
