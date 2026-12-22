# UBUS Test Conventions

## ub-ut 协议对齐
本模块 UT 由公共 `ub-ut` Master Controller 驱动（`ut_protocol: batch`）。pre-flight 验 scaffold（CMake/GTest/覆盖率工具，缺依赖须报告）→ batch 循环（批量生成→编译→运行→fix loop）→ 覆盖 → 报告。**fix loop 只改测试产物，不改被测源码**（源码 bug 出报告交 develop）。UBUS 用 **gtest + gtest-mock-kernel 用户态测试**（非 mockcpp+llt），构建差异见下；mockcpp+llt 通用约定见 `skills/ub-ut/ut-build-conventions.md`（本模块不直接用）。

> 覆盖通用 workflow `test`（测试设计/生成）+ `verify`（验证）的全部子步骤。
> 不需要的子步骤标注"本模块不适用"即可（通用 skill 据此跳过）。

## Applies-To
- 语义阶段/子步骤：test.ut-gen / test.stc / test.mock / verify.compile / verify.run / verify.perf
- 任务类型：全部

## Load-When
- 测试设计、生成、执行、覆盖、性能任一子步骤

## Key-Rules（逐子步骤填，不适用就标注）
- **test.ut-gen**：使用现有 gtest 生成器；批量协议，产物由 ub-ut 按当前 change 接线（manifest `generated-gtest` argv 的 tests-dir 槽位为声明式默认 `/tmp/ubus-gtest-tests`，运行时由 ub-ut 替换为实际目录），不再落在旧 implementer 输出目录。
- **test.stc**：设计枚举、配置、消息、资源、reset、RAS、hotplug 场景。
- **test.mock**：使用 UBUS gtest mock kernel 层隔离内核依赖。
- **verify.compile / run / coverage**：manifest 中的 `generated-gtest` runner 脚本位于 `references/ubus/scripts/run_gtest.py`（纯标准库，随本仓分发）。runner 必须执行全部 `*_test` 可执行文件，并为每个二进制生成本轮独立 XML；零用例、全部 skipped/disabled、缺 XML 或复用旧 coverage.info 均视为失败。
- **verify.kconfig-matrix**：需要 openEuler 内核 workspace，覆盖 `CONFIG_UB_UBUS` 和 `CONFIG_UB_UBUS_BUS` 组合。
- **verify.integration / ras / regression / perf**：需要目标内核环境；没有环境时记录 precondition，不得写成已通过。

## Required-Checks
- [ ] 每个 verification check 的 `expected_artifacts` 真实产出（禁编造）
- [ ] 覆盖率数字来自真实工具输出

## Pitfalls
- 本仓库没有完整内核树；静态 profile dry-run 不能冒充内核构建通过。
- gtest runner 需要 CMake、GTest 和覆盖率工具；缺依赖必须报告，不得伪造覆盖率。

## Examples
- 内核模块构建命令：`make ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- M=drivers/ub/ubus`
- 静态检查：`scripts/checkpatch.pl --strict -f drivers/ub/ubus/file.c`
