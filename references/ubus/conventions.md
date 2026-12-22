# UBUS Conventions

> 共享 kernel 纪律见 `_shared/kernel-conventions.md`；本文件只放**模块特有**约定。

## Applies-To
- 语义阶段/子步骤：requirement.spec-basis / develop / review
- 任务类型：全部

## Key-Rules
- 模块编码约定：UBUS 通用逻辑进 common 层；硬件差异进 vendor 层；服务逻辑进 services 层。
- commit 前缀：`ub: ubus: ...`。
- 规范依据：UB Base Specification 2.0；资源管理重点对照第 10 章。
- ops 扩展：使用 KABI reservation；注册与注销必须成对。

## Hard-Gates（阻断性，不满足不得进下一阶段）
- [ ] 新增或修改消息编码已对照协议规范
- [ ] KABI 变更已使用 reservation，不破坏既有布局
- [ ] common 与 vendor 分层没有倒置

## Required-Checks（审查项）
- [ ] 安全敏感路径（用户态输入/边界）已校验
- [ ] 兼容性（KABI/ABI）无破坏

## Pitfalls
- 只验证默认 Kconfig，遗漏 built-in、module 或关闭组合。
- 只改注册路径，漏掉错误回滚和注销路径。
