# <Module> Conventions

> 共享 kernel 纪律见 `_shared/kernel-conventions.md`；本文件只放**模块特有**约定。

## Applies-To
- 语义阶段/子步骤：requirement.spec-basis / develop / review
- 任务类型：全部

## Key-Rules
- 模块编码约定：<命名前缀 / 文件组织 / 特有风格>
- commit 前缀：`<subsystem>: ...`（如 `net: <module>: ...`）
- 规范依据：<模块规范/协议章节号，供需求分析引用>

## Hard-Gates（阻断性，不满足不得进下一阶段）
- [ ] <如：涉及 firmware 契约/opcode 改动须先确认设计>
- [ ] <如：KABI 改动须先加 reservation patch>

## Required-Checks（审查项）
- [ ] 安全敏感路径（用户态输入/边界）已校验
- [ ] 兼容性（KABI/ABI）无破坏

## Pitfalls
- <模块高发审查问题>
