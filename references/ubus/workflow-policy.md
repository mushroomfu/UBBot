# UBUS Workflow Policy

> 人读说明，对应机读 `_manifest.execution_policy`。模块的执行顺序/协议差异在此解释，并在 manifest 声明。

## Applies-To
- 横切：驱动 `ub-leader` 编排（test 时机 / UT 协议 / closeout）

## test_timing（对应 execution_policy.test_timing）
- **pre-dev（TDD RED）**：本 profile 未启用。具体 bugfix 仍应先写回归测试。
- **post-dev（验证）**：执行 gtest runner，并在具备内核 workspace 时完成模块编译。
- **regression（回归）**：按 verification matrix 完成 Kconfig、集成、RAS 和性能回归。

## ut_protocol（对应 execution_policy.ut_protocol）
- 取值：`batch`。
- 协议细节：UBUS 现有 gtest 生成链支持批量生成；每轮验证仍需全量编译和运行。

## closeout（对应 enabled_substeps.closeout）
- delivery-report：记录加载的 refs、runner、执行环境、真实结果、未执行 precondition 和残留风险。
- learnings：故障定位后补充 `failure-modes.md`。

## Pitfalls
- 把 profile dry-run 写成 Kconfig 或 RAS 已通过，会制造假证据。
- 漏掉 closeout 的环境边界记录，会让后续 reviewer 误判完成度。
