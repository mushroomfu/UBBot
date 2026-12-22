# <Module> Workflow Policy

> 人读说明，对应机读 `_manifest.execution_policy`。模块的执行顺序/协议差异在此解释，并在 manifest 声明。

## Applies-To
- 横切：驱动 `ub-leader` 编排（test 时机 / UT 协议 / closeout）

## test_timing（对应 execution_policy.test_timing）
- **pre-dev（TDD RED）**：<本模块是否测试先行；若是，RED→GREEN→REFACTOR 步骤说明>
- **post-dev（验证）**：<开发后标准验证>
- **regression（回归）**：<基线对比方式；不适用则标注"本模块不适用">

## ut_protocol（对应 execution_policy.ut_protocol）
- 取值：<per-case-recompile（逐 case 全量重编）| batch>
- 协议细节：<如"每次只加一个 case → 全量重编译运行 → 失败先修 → 状态外置到 *.json">

## closeout（对应 enabled_substeps.closeout）
- delivery-report：<交付报告格式>
- learnings：<经验/开发历程沉淀方式；不适用则标注>

## Pitfalls
- <如：跳过 RED 直接写实现 → 违反 TDD；漏 closeout → 经验不沉淀>
