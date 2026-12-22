# UBASEPROXY API

## Applies-To
- design.interface / develop.implement / test.ut-gen

## Reused APIs
| 接口 | 用途 | 参数来源要求 |
|---|---|---|
| `auxiliary_driver_register` | 注册driver | 模块静态driver对象 |
| `auxiliary_driver_unregister` | 反注册driver | 与注册使用同一对象 |
| `devm_kzalloc` | 分配设备私有数据 | auxiliary device所属device |
| `dev_set_drvdata` / `dev_get_drvdata` | 绑定和读取私有数据 | probe/remove对应device |
| `ubase_adev_fault_log` | 记录probe等故障 | adev、已确认event id、上下文 |
| `ubase_update_adev_status` | 更新设备状态 | 状态值必须来自公共定义 |

## Interface Rules
- 不新增仅转调已导出接口的thin wrapper。
- 所有返回值和错误码沿用Linux内核约定。
- 当前无用户态接口；新增ioctl、sysfs或UAPI时必须更新spec-protocol和验证矩阵。

## Required-Checks
- [ ] 所有复用接口签名已在目标内核树验证
- [ ] 每个参数来源已由设计阶段确认
- [ ] 错误返回和资源清理一致