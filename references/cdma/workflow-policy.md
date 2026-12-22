# CDMA Workflow Policy

> 人读说明，对应 `_manifest.execution_policy`。

## Applies-To
- 横切：驱动 `ub-leader` 编排

## test_timing
- **pre-dev**：profile 不声明全量 pre-dev UT；bugfix 仍按通用 TDD 纪律先建立 RED。
- **post-dev**：代码确认后，生成 UT / Mock 并立即委派远程 SSH runner。
- **regression**：远程批量执行 UT、覆盖率与性能回归。

## ut_protocol
- 取值：`batch`。
- CDMA 没有 UBASE 的逐 case 全量重编协议；测试集合按批次远程编译运行。

## Main Workflow
```text
requirement (保留原始需求 + 影响分析)
  -> design (ub-design：详细设计 + delta spec)
  -> STC 生成 (stc-design.md：设计期硬关门，develop 之前必须完成)
  -> design-gate (HARD STOP：用户明确确认)
  -> develop (ub-develop：implement + patch generate + pre-review + compile + compile-fix；
              单次 dispatch 内部串行，产出源码 + implementation_notes.md + patch 件套 + compile_report)
  -> user confirms source change plan
  -> code review + static check (ub-review)
  -> UT / Mock generation (ub-ut --timing post-dev)
  -> closeout (delivery report + archive_spec.py)
```

## closeout
- delivery-report：记录设计确认、源码确认、SSH 配置、远程结果、覆盖率、性能与未执行项。
- learnings：新故障根因回填 `failure-modes.md`。

## Pitfalls
- 不能把 `remote-compiler` 模块专属 skill 冒充 unified shared adapter。
- build-only pre-check（`required: false`）只验证局部编译档位，不冒充 ub-compile、SSH、UT、硬件 run、覆盖率或性能已执行；正式门禁为 kernel-module-build。
- legacy runner `compiler.py` 会吞错/销毁 session，不能作为 live manifest runner。
