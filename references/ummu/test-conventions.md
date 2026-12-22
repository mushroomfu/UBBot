# UMMU Test Conventions

## ub-ut 协议对齐
本模块 UT 由公共 `ub-ut` Master Controller 驱动（`ut_protocol: batch`）。pre-flight 验 scaffold → batch 循环（批量生成→编译→运行→fix loop）→ 覆盖 → 报告。**fix loop 只改测试产物，不改被测源码**（源码 bug 出报告交 develop）。UMMU 主用 **KUnit（内核态）+ 用户/API 测试**；但**纯逻辑、轻依赖文件可用户态 mockcpp**（pilot 实证 2026-06-26：`seg_tree.c` 是 maple_tree wrapper，seg_tree.h 自包含，mock maple_tree 后 3 tests passed）。mockcpp+llt 通用约定见 `skills/ub-ut/ut-build-conventions.md`。

## Current Verification Entry Point

The live manifest uses `references/ummu/scripts/ut_workflow.sh` as a durable local
entrypoint. In the current CVO-approved state it runs **build-only** verification:

`UMMU_BUILD_DIR` may be absolute or relative. A relative value is resolved against
the caller's current working directory (matching `UMMU_REPORT_DIR`); use an absolute
path when the build directory must be independent of the invocation directory.

- CMake-style UMMU source trees can be configured and built.
- Kernel Kbuild source directories can be auto-detected under a kernel root.
- The runner writes `test_report.md` and propagates non-zero failures.
- The report must state that tests were intentionally not run in build-only mode.

模块专属 UT 知识（KUnit 用例设计、stub 策略等）在各模块 `references/<module>/test-conventions.md`；
manifest runner 是唯一的验证执行入口。

## Kernel Tests

Expected KUnit coverage includes:

- `test_iommu.c`
- `test_cfg_table.c`
- `test_page_table.c`
- `test_queue.c`
- `test_interrupt.c`
- `test_perm_table.c`
- `test_sva.c`
- `test_nested.c`
- `test_qos.c`

## User/API Tests

Tests should cover:

- allocate/free TID success and failure cleanup
- grant/ungrant/ungrant-by-token
- MAPT ENTRY and TABLE mode
- permission bit validation
- invalid ioctl/mmap arguments
- `/dev/ummu/tid` missing or permission failure

## Coverage Targets

Use the existing UMMU knowledge targets as the baseline: overall line coverage around 75 percent or higher, branch coverage around 65 percent or higher, and public API coverage for all exported functions.

## Live Manifest Boundary

`_manifest.yaml` is live. Its current verification level is build-only, so a green
build-only report is not equivalent to KUnit, kselftest, system-device, coverage, or
hardware behavior evidence. Closing the verification debt requires either a stricter
runner that executes the tests above or a reviewed real-source transcript that
documents the remaining environmental boundary.
