# UBUS Verification Matrix

> 承载多维验证：配置矩阵、RAS/性能不劣化、集成/回归。不适用的维度标注即可（通用 ub-ut 据此跳过）。

## Applies-To
- 阶段子步骤：4 验证（kconfig-matrix / ras / regression / 集成）

## 配置矩阵（对应 verify.kconfig-matrix）
| 配置组合 | 须编译通过 |
|---|---|
| `CONFIG_UB_UBUS=y, CONFIG_UB_UBUS_BUS=y` | [ ] |
| `CONFIG_UB_UBUS=y, CONFIG_UB_UBUS_BUS=m` | [ ] |
| `CONFIG_UB_UBUS=n` | [ ] |

## RAS / 性能不劣化（对应 verify.ras）
- 关键路径：枚举、消息收发、中断、reset 恢复不得劣化。
- 判定基线：以变更前同环境数据为基线；没有基线数字时先采集，禁止编造。

## 集成 / 回归（对应 verify.regression）
- 集成验证：通过 debugfs、sysfs、`lsub` 验证发现、配置、消息和资源路径。
- RAS：覆盖 reset、错误注入、hotplug 添加与移除。
- 回归基线对比：与变更前同环境、同配置数据对比。

## Execution Boundary
- 本仓库没有 openEuler 内核 workspace，不在 profile canary 中宣称上述矩阵已执行。
- 真实 UBUS 需求进入 verify gate 时，必须在有内核源码和目标环境的 workspace 完成矩阵。

## Required-Checks
- [ ] 所有配置组合编译通过
- [ ] 关键路径性能无劣化
- [ ] 回归对比通过
