# <Module> Reference Index

> 模块概览 + 本目录导航。通用 `ub-*` skill 据本目录 + `_manifest.yaml` 加载模块知识。
> 复制本目录到 `references/<module>/` 后逐文件填写；填完跑 `python3 lint.py` 校验。

## 模块概览（填）
- 全称 / 定位：<module 是什么>
- 上游代码路径：<drivers/.../>（与 _manifest.code_roots 一致）
- 关键子组件：<列出，如 cmdq / jetty / mapt …>
- 编译方式：<local | remote(SSH)>（与 _manifest.verification.runner 一致）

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
| `components/<c>.md` | 子组件特性；从 `components/_TEMPLATE.md` 复制 | 按需 | 按需 |
