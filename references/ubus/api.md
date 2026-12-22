# UBUS API

## Applies-To
- 语义阶段/子步骤：design.interface / develop.implement / test.ut-gen
- 任务类型：feature / bugfix

## Load-When
- 设计或修改对外/内部接口时
- 写 UT 需要 mock/调用接口时

## Key-Rules
- 对外头文件：`include/ub/ubus/ubus.h`。
- 关键 ops：`ub_bus_controller_ops`、`message_ops`、`ub_manage_subsystem_ops`。
- 恢复接口：`ub_reset_entity()`、`ub_device_reset()`、端口 reset 回调。
- 用户态观察与调试：sysfs、debugfs、`lsub`；新增节点必须有输入校验和回收路径。
- 接口稳定性：结构体扩展使用 KABI reservation，禁止直接破坏既有布局。

## Required-Checks
- [ ] 新增接口参数校验完整
- [ ] 错误路径返回值符合约定
- [ ] 接口变更同步更新 data-structures.md / test-conventions.md

## Pitfalls
- 新增 sysfs 写入口未校验值域会把错误状态带入恢复流程。
- 新增 ops 只实现注册不实现注销，会在卸载或失败回滚时遗留资源。

## Examples
- 设备级恢复：`ub_device_reset(entity)`。
- 实体级恢复：`ub_reset_entity(entity)`。
