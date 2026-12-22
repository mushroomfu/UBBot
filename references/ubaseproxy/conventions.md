# UBASEPROXY Conventions

> 共享 kernel 纪律见 `_shared/kernel-conventions.md`；本文件只放**模块特有**约定。

## Applies-To
- 语义阶段/子步骤：develop / review
- 任务类型：全部

## Key-Rules
- UBASEPROXY 使用 `ubaseproxy_` 前缀。
- 基于 auxiliary bus 实现 probe/remove，参考 unic 驱动模式。
- firmware 交互走既有 ubase cmdq/mailbox 封装。
- commit 前缀：`ub: ubaseproxy: ...`。

## Hard-Gates（阻断性）
- [ ] 涉及 ubase proxy 安全策略时，设计已获用户确认

## Required-Checks（审查项）
- [ ] 错误处理和资源释放完整
- [ ] probe/remove 对称（init/uninit、alloc/free）
- [ ] 同类型局部变量已合并声明
- [ ] 驱动内可复用 helpers 已优先使用

## Pitfalls
- 重复实现 ubase 已 export 的接口 → 直接调用，不套壳。
