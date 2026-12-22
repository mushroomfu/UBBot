# CDMA Test Conventions

## ub-ut 协议对齐
本模块 UT 由公共 `ub-ut` Master Controller 驱动（`ut_protocol: batch`）。pre-flight 验 scaffold（见下 Build-Only Preconditions）→ batch 循环（批量生成→编译→运行→fix loop，max 5，见下 Failure Loop）→ 覆盖 → 报告。**fix loop 只改测试产物，不改被测源码**（源码 bug 出修复建议，见下 Failure Loop 已对齐）。CDMA 用 **GTest 用户态独立测试**（非 mockcpp+llt），构建差异见下；mockcpp+llt 通用约定见 `skills/ub-ut/ut-build-conventions.md`（本模块不直接用）。

## Applies-To
- 子步骤：test.ut-gen / test.stc / test.mock / verify.compile / verify.run / verify.coverage / verify.perf

## Key-Rules
- **test.ut-gen**：Google Test；生成物放 `tests/kernel/` 或 `tests/user/`，设计文档放 `tests/docs/`。
- **test.stc**：设计阶段输出 STC，覆盖正常、异常、边界和性能场景。
- **test.mock**：内核 API 与用户态系统调用按影响范围生成 Mock。
- **verify.compile**：当前 live profile 的默认档位是 build-only，本地可执行 CMake/Kbuild
  编译并写 `compile_report.md`（与 manifest `expected_artifacts: [compile_report]` 一致，
  不得写 `test_report.md`）；legacy `cdma/remote-compiler/scripts/compiler.py`
  不能作为 unified required runner。
- **verify.run**：生成 UT 后立即远程 compile / run，不等待手工触发。
- **verify.coverage**：目标为语句覆盖率 90% 以上、分支覆盖率 85% 以上、函数覆盖率 100%；数字必须来自真实工具输出。
- **verify.perf**：按响应时间、吞吐、资源占用和变更前后基线验证。

## Remote Preconditions
- 环境引用：`cdma-remote-compiler-ssh`。
- shared adapter 首选配置项：`UB_REMOTE_VERIFY_SSH_HOST`、`UB_REMOTE_VERIFY_SSH_USER`、
  `UB_REMOTE_VERIFY_SSH_KEY`、`UB_REMOTE_VERIFY_SSH_PORT`。
- 自动化门禁配置：`UB_REMOTE_VERIFY_COMMAND_TIMEOUT_SECONDS`、
  `UB_REMOTE_VERIFY_CONNECT_TIMEOUT_SECONDS`、
  `UB_REMOTE_VERIFY_STRICT_HOST_KEY_CHECKING`。
- legacy `UB_COMPILE_SSH_HOST`、`UB_COMPILE_SSH_USER`、`UB_COMPILE_SSH_KEY`
  仍作为迁移 fallback；`patch-compile-workflow`、`ub-backport` 和
  `cdma/remote-compiler` 完成迁移前不得删除。
- 迁移时通过 SSH 配置指定原编译机。
- shared adapter 每次使用 `/tmp/ub-verify/name-timestamp-token` 形态的独立目录；
  `compile_session_YYYYMMDDHHMM` 仅描述 legacy runner。
- SSH/SCP 必须 `BatchMode=yes`，默认 `StrictHostKeyChecking=yes`，并带连接与命令超时。

## Build-Only Preconditions
- `UB_COMPILE_SOURCE_DIR` 或 `--source-dir` 指向 `libcdma/` 或 `drivers/ub/cdma/`。
- Kbuild source 需要可写、已配置的完整 kernel build tree；缺 `include/config/auto.conf`
  或 sandbox 不允许写 `.tmp_*` 时必须 fail-closed。
- build-only report 必须写 `build_only: 1` 和 tests 未执行说明。

## Failure Loop
- 测试或 Mock 问题：自动分析并修复，最多 5 次，每次都重新委派远程编译。
- 被测代码问题：生成修复建议，不自动修改源码。

## Required-Checks
- [ ] build-only compile report 归档
- [ ] SSH 配置已确认且连通
- [ ] unified runner 已闭合目录上传、非零退出码、测试执行和 test report 下载
- [ ] test report 来自真实远程结果
- [ ] 覆盖率与性能数值未编造

## Pitfalls
- build-only canary 不连接 SSH，不等于真实远程验证已执行。
- legacy remote runner 尚未闭合，不能替代后续 `remote_verify.py` plan。
