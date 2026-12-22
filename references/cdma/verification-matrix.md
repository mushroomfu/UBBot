# CDMA Verification Matrix

> CDMA 当前 live profile 采用 build-only verification：先验证 kernel Kbuild 或
> user-space CMake 能否编译，并明确标注 tests / hardware run / remote run 未执行。
> 远程 SSH 运行、覆盖率、性能与回归仍是后续验证债，不得伪装为已完成。

## Applies-To
- 子步骤：verify.compile / run / coverage / perf / regression

## Build-Only Compile
| 检查 | 判定 |
|---|---|
| runner | `skills/ub-compile/scripts/build_only_verify.sh` |
| kernel source | `drivers/ub/cdma/`，Kbuild `obj-m += cdma.o` |
| user source | `libcdma/`，CMake shared library |
| 成功条件 | compile/build command exit 0，report 写 `build_only: 1` |
| 失败处理 | 非零传播，仍写 durable `compile_report.md`（build-only runner 只声明 compile_report，不写 test_report） |
| 诚实边界 | build-only 不声称 UT、硬件 run、远程 run、覆盖率或性能已执行 |

## Remote Compile And Run Debt
| 检查 | 判定 |
|---|---|
| SSH 配置确认 | 展示 host、user、key 引用后由用户确认 |
| 远程目录隔离 | shared adapter 使用 `/tmp/ub-verify/name-timestamp-token` 形态目录；legacy runner 使用 `compile_session_YYYYMMDDHHMM` |
| 编译位置 | 仅远程服务器执行，禁止本地编译 |
| UT 运行 | kernel / user 测试批量运行并生成 test report |
| 失败处理 | 测试与 Mock 最多修复 5 次；源码问题只报告 |

## Legacy Runner Blocker
- `cdma/remote-compiler/scripts/compiler.py` 使用 `upload_files`，不能按文档上传 `tests/` 目录。
- SSH 失败或编译失败不会转换为 CLI 非零退出码。
- 脚本未实现测试执行、test report 生成和下载。
- `cleanup()` 会删除远程 session，不能把远程目录当作可追溯报告。

## Shared Lifecycle Extracted
- 公共 `skills/ub-compile/scripts/remote_verify.py` 已实现递归 staging、远程 compile/test/report
  阶段、真实非零传播、截断失败诊断、required report 下载校验、cleanup opt-in、
  subprocess timeout 与非交互 SSH hardening。
- fake-SSH 测试覆盖 compile 失败、test 失败、缺报告、空报告、路径穿越、远程路径元字符和 cleanup gate。
- CDMA remote live plan 尚未创建：真实远程 compile/run/report 命令仍需从环境取证。shared lifecycle 完成不等于 CDMA hardware/remote run 闭合。

## Coverage
- 目标：语句覆盖率 90% 以上、分支覆盖率 85% 以上、函数覆盖率 100%。
- 目标不是结果；没有真实采集时必须标注未执行。

## Performance
- 数据路径：DMA read/write、SQE、doorbell、CQE poll。
- 判定：同硬件、同远程环境、同 workload 与变更前基线比较。

## Not Enabled By Default
- UBUS 专属 Kconfig matrix 与 RAS 维度不默认启用。
- 需求触及 reset、stop-flow 或错误恢复时，按影响范围追加验证，不伪装为默认已跑。

## Execution Boundary
- build-only runner 不连接 SSH、不下载 gtest、不运行 UT。
- build-only 成功只代表编译档位通过；真实需求触及硬件或运行语义时，必须追加
  `remote_verify.py` plan 或等价真实 runner 并归档 test report。

## Required-Checks
- [ ] build-only compile report 归档
- [ ] 远程 compile / run 通过（后置债）
- [ ] 覆盖率按影响范围采集（后置债）
- [ ] 数据路径性能无劣化（后置债）
- [ ] 回归基线对比通过（后置债）
