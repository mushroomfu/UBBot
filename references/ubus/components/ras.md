# UBUS RAS Component

## Applies-To
- 影响阶段/子步骤：design.interface / develop.implement / verify.ras

## Load-When
- 需求触及 RAS、错误注入、恢复队列或 GHES。

## Responsibilities
- 接收错误、分类级别、异步调度恢复，并按端口级或设备级路径执行 reset。

## Key-Rules
- 错误上下文生命周期必须覆盖异步工作队列。
- 端口级错误与设备级错误使用对应恢复路径。

## Required-Checks
- [ ] 错误注入覆盖可纠正、不可纠正非致命和致命场景
- [ ] 恢复后 entity 状态正确

## Pitfalls
- 异步恢复时提前释放上下文会导致 use-after-free。
