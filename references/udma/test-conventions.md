# UDMA Test Conventions

## ub-ut 协议对齐
本模块 UT 由公共 `ub-ut` Master Controller 驱动（`ut_protocol: batch`）。pre-flight 验 scaffold → batch 循环（批量生成→编译→运行→fix loop）→ 覆盖 → 报告。**fix loop 只改测试产物，不改被测源码**（源码 bug 出报告交 develop）。

> **⚠️ 重依赖墙（pilot 实证 2026-06-26）**：UDMA 驱动头按值嵌入大型 ubcore 结构（`struct udma_dev { struct ubcore_device ub_dev; ... }`、`struct udma_context { struct ubcore_ucontext base; ... }`），`#include ".c"` 经头链强制 stub 整个 `ubcore_device`——**用户态 mockcpp+llt 不实际**（连纯逻辑文件 `udma_seg_tree.c` 都被墙挡死）。**UDMA 推荐 KUnit**（内核原生，真实结构可用）或重构驱动头解耦。通用 mockcpp+llt 约定见 `skills/ub-ut/ut-build-conventions.md`（重依赖驱动段）；本文件下方 "Unit Test Compile Rules" 为 mockcpp 时代的遗留规则，仅对轻依赖文件有效。

## Current Test Reality

UDMA tests are prompt-skill driven. `UT`, `UT_compile`, and `STC` provide procedures and command templates, but there is no durable module-level runner script suitable for a live `_manifest.yaml`. **Step 3 待办**：为 UDMA 建一个 durable runner（参考 ubaseproxy pilot 的本地 cmake/ctest 命令，或 ut_workflow.sh），否则 manifest `verification.runner` 无法 live。

## Unit Test Compile Rules

- Use C++14.
- Use gtest and mockcpp.
- Include the tested `.c` file directly in the unit test.
- Do not compile or link the target `.c` file as a separate `.o`.
- Put shared stubs in `test_stub.c`.
- Use the `udma-user-test/` target directory pattern from the current assets.

## Test Style

- Use Arrange/Act/Assert.
- Verify mocks with `GlobalMockObject::verify()`.
- Use `#define typeof __typeof__` when required by the C test harness.
- Use real malloc-backed addresses where pointer identity matters.

## System Tests

STC should use real dependencies and hardware-facing paths where required. System tests must not be used as a substitute for unit coverage of error branches.

## Live Manifest Gate

Do not declare a fake runner path. A live manifest requires a real command that compiles, runs, propagates failure, and leaves a durable local report.
