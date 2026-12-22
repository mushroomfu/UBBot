# UBASE/UNIC Verification Matrix

> 承载 LLT、STC 与可选交付验证（性能为预留，当前不启用）。profile canary 只验证契约，不冒充远程执行。

## Applies-To
- 阶段子步骤：test.run / test.coverage / test.regression / verify.compile

## LLT（必须）
| 检查 | 判定 |
|---|---|
| LLT scaffold 完整 | CMake、stub、mockcpp 和状态目录约定通过检查 |
| 远程配置已确认 | 生效配置由用户核对，SSH 连通性验证通过 |
| 逐 case 回归 | 每新增一个 case 后远程编译并运行全量 case |
| 状态外置 | plan、current、compile_result、fix_attempt 持续更新 |
| 覆盖率 | lcov/gcov 真实输出；未采集时显式报告 |

## STC（按 UNIC 影响启用）
| 检查 | 判定 |
|---|---|
| 分层边界 | 只验证外部可观测行为 |
| P6 用户确认门 | generate 前已确认实现细节和验证手段 |
| 风险分类 | A 类标准验证；B 类以 `echo ALIVE` 判定存活 |
| 可执行性 | `bash -n` 和源码交叉校验通过 |

## 性能（预留，当前不启用；待 catalog 启用 perf substep 后激活）
- 路径：中断、NAPI、DMA、批处理、零拷贝、锁和 NUMA。
- 判定：变更前后使用同硬件、同配置、同 workload；无基线时先采集，不编造数值。

## Delivery Boundary
- legacy 流程具备 patch generate、patch validate、`ub-compile` 远程编译和 `ub-deploy`。
- unified shared compile/deploy adapter 尚未抽取，因此 manifest 不声明占位 adapter。
- 部署涉及上传 RPM、reset 和恢复验证；每次都需用户明确确认。

## Execution Boundary
- 本 profile canary 不连接 SSH、不运行 LLT、不部署内核。
- 真实需求进入 verify gate 后，必须在正确 kernel workspace 和已确认远程环境执行。

## Required-Checks
- [ ] LLT 逐 case 全量回归通过
- [ ] STC 与性能维度按影响范围执行
- [ ] 未执行项记录环境前置条件
