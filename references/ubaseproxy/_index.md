# UBASEPROXY Reference Index

## 模块概览
- 定位：基于Linux auxiliary bus的UB安全代理驱动。
- 代码根：`kernel/drivers/ub/ubaseproxy/`。
- 关键路径：provider创建设备、driver注册、probe/remove、故障记录。
- 编译配置：`CONFIG_UB_UBASEPROXY`，支持内建或模块方式。

## 目录导航
| 文件 | 内容 |
|---|---|
| `architecture.md` | provider/consumer架构与生命周期 |
| `api.md` | 复用的内核和UB公共接口 |
| `data-structures.md` | 设备私有结构与状态机 |
| `code-paths.md` | 文件职责和联动修改 |
| `conventions.md` | 模块约定与hard gate |
| `spec-protocol.md` | 规范来源和兼容性边界 |
| `test-conventions.md` | mockcpp与GTest协议 |
| `verification-matrix.md` | 编译、功能和异常验证 |
| `workflow-policy.md` | 开发与收尾策略 |
| `failure-modes.md` | 已知故障模式 |