# UBASE/UNIC Workflow Policy

> 人读说明，对应机读 `_manifest.execution_policy`。

## Applies-To
- 横切：驱动 `ub-leader` 编排

## test_timing（对应 execution_policy.test_timing）
- **pre-dev（TDD RED）**：profile 不声明全量 pre-dev LLT。具体 bugfix 仍需先建立回归测试。
- **post-dev（验证）**：review-fix 收敛后进入 LLT，逐 case 编译运行。
- **regression（回归）**：每个新增 LLT case 都重跑全量 case；真实需求还需按 matrix 执行 STC 与性能回归。

## ut_protocol（对应 execution_policy.ut_protocol）
- 取值：`per-case-recompile`。
- 协议：选择一个 pending case → 生成一个 case → 远程编译并运行全量 case → 失败进入最多 10 次修复循环 → 状态外置 → 成功后处理下一个 case。

## Main Workflow
```text
requirement (需求澄清 + 影响分析)
  -> design (ub-design：详细设计 + delta spec)
  -> STC 生成 (stc-design.md：设计期硬关门，develop 之前必须完成)
  -> design-gate (HARD STOP：用户明确确认)
  -> develop (ub-develop：implement + patch generate + pre-review + compile + compile-fix；
              单次 dispatch 内部串行，产出源码 + implementation_notes.md + patch 件套 + compile_report)
  -> per-case LLT loop (test 阶段，ub-ut --timing post-dev：生成 llt/ + 远程编译运行)
  -> review-fix loop, max 3 rounds
  -> optional remote compile
  -> optional deploy with explicit user confirmation
  -> [optional stc-exec / ut-exec on target environment]
  -> closeout (交付报告 + archive_spec.py 合并 delta spec)
```

## closeout（对应 enabled_substeps.closeout）
- delivery-report：记录设计确认、review、LLT 状态、runner 配置确认、真实结果、未执行环境边界和残留风险。
- learnings：新故障根因回填 `failure-modes.md`。

## Pitfalls
- review-fix、LLT fix 和 compile-fix 是不同闭环，不能混写状态。
- unified manifest 暂不声明 shared compile/deploy adapter：尚未抽取时不得用占位冒充可调用能力。
