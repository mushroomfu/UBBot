# <Module> Verification Matrix

> 承载多维验证：配置矩阵、RAS/性能不劣化、集成/回归。不适用的维度标注即可（通用 ub-ut 据此跳过）。

## Applies-To
- 阶段子步骤：4 验证（kconfig-matrix / ras / regression / 集成）

## 配置矩阵（对应 verify.kconfig-matrix）
| 配置组合 | 须编译通过 |
|---|---|
| `<CONFIG_X=y, CONFIG_Y=m>` | [ ] |
| `<CONFIG_X=n>` | [ ] |

## RAS / 性能不劣化（对应 verify.ras）
- 关键路径：<如枚举/消息收发/中断路径> 不得劣化
- 判定基线：<性能基准数值/方法>

## 集成 / 回归（对应 verify.regression）
- 集成验证：<debugfs / sysfs / 专用工具验证方式>
- 回归基线对比：<与哪个基线比、判定标准>

## Required-Checks
- [ ] 所有配置组合编译通过
- [ ] 关键路径性能无劣化
- [ ] 回归对比通过
