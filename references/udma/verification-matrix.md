# UDMA Verification Matrix

| Area | Required evidence | Current manifest status |
|---|---|---|
| Jetty | state transitions, post/flush, transport modes | Reference-only |
| JFS | send/write/read/atomic opcodes and invalid opcode handling | Reference-only |
| JFR | receive queue thresholds, overflow, invalid state | Reference-only |
| JFC | arm/poll/CQE parse/completion merge | Reference-only |
| Segment | register/grant/revoke, token, SVA, UMMU integration | Reference-only |
| TID/TP | identity allocation, bind/unbind, CtrlQ TP operations | Reference-only |
| EID/DB/DFX | identity state, doorbell lifetime, diagnostic table behavior | Reference-only |
| Review | resource, lock, API, security, diagnostics | Reference-only |

## Current Verification Level

CVO directed a skills-first route promotion: switch UDMA to the unified skills path first, then do real compile/test verification later.

Current manifest behavior:

- `verification_level: deferred`
- runner: `skills/ub-compile/scripts/deferred_verification.py --artifact-id compile_report`
- runner writes `compile_report.md` with `Status: DEFERRED` (filename follows the
  manifest-declared artifact id; report dir defaults to a cross-platform tempdir)
- runner exits non-zero so deferred verification cannot masquerade as a pass

This is not equivalent to compile, UT, STC, coverage, or regression evidence.

## Required To Close Verification Debt

1. A real checked-in UDMA verification runner or shared adapter plan.
2. Non-zero failure propagation from compile and test.
3. Durable local report artifact from the real runner.
4. Cross-individual review of the runner, manifest update, and route behavior.

## pre-dev 能力边界

当前 profile 保留 pre-dev 义务，但尚无真实 baseline 测试 runner；`check-timing` 必须返回 BLOCKED，deferred 构建报告不能作为 RED。`red_gate.py require` 与 closeout 均独立核验该义务，其他 compile/review 回执齐全也不能绕过缺失或 BLOCKED 的 RED。

接入时 required 测试 entry 必须声明 `runner.supports_baseline: true` 和真实 `runner.baseline_argv`。通过 `red_gate.py run` 在开发前建立独立 baseline、运行预期失败 case 并保存原始日志与设计/测试输入绑定；该生产者不依赖 patch 或 post-dev verification context。仅增加能力字段、手写 PASS 或接受环境/编译错误均不构成 RED。完整命令与结果 schema 见共享 artifact-contracts。
