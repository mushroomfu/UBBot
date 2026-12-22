# UBUS Reference Index

> UBUS 总线驱动的模块知识入口。通用 `ub-*` skill 先读 `_manifest.yaml`，
> 再按阶段和影响范围加载本目录文档。

## 模块概览
- 全称 / 定位：UnifiedBus 总线驱动，负责 UB 设备枚举、配置、消息、资源、RAS 与热插拔。
- 上游代码路径：`drivers/ub/ubus/`、`include/ub/ubus/`。
- 关键分层：common 层、vendor-specific 层、services 层。
- 关键子组件：enum、config、port、route、msg、controller、entity、interrupt、decoder、resource、pool、instance、ras、link、reset、hotplug。
- 本仓库边界：这里只能验证统一 workflow 契约；真实内核编译、Kconfig、集成和 RAS 必须在 openEuler 内核 workspace 执行。

## 目录导航
| 文件 | 内容 | 喂给阶段子步骤 | 必填 |
|---|---|---|---|
| `architecture.md` | 模块架构 | requirement.domain-knowledge / design.architecture | 是 |
| `api.md` | 内核态/用户态接口 | design.interface / develop.implement / test.ut-gen | 是 |
| `data-structures.md` | 核心数据结构 | design.data-structures | 是 |
| `code-paths.md` | 文件→职责 | develop.implement | 是 |
| `conventions.md` | 约定/hard-gate/规范依据/commit 前缀 | requirement.spec-basis / develop / review | 是 |
| `spec-protocol.md` | 规范章节/寄存器/跨态协议/兼容性 | requirement.spec-basis / develop.spec-helper / review.spec-review | 是 |
| `test-conventions.md` | UT/STC/Mock 框架 + 编译方式 | test / verify | 是 |
| `verification-matrix.md` | 配置矩阵/集成/RAS/回归基线 | verify | 是 |
| `workflow-policy.md` | test timing / UT 协议 / closeout | workflow 横切 | 是 |
| `failure-modes.md` | 故障模式库 | 横切 debug | 是 |
| `components/*.md` | 高风险子组件特性 | 按需 | 按需 |
