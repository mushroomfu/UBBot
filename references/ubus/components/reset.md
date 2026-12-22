# UBUS Reset Component

## Applies-To
- 影响阶段/子步骤：design.interface / develop.implement / verify.ras

## Load-When
- 需求触及端口、entity 或设备 reset。

## Responsibilities
- 协调 reset prepare、执行与 done 回调，恢复 entity 可用状态。

## Key-Rules
- prepare 与 done 回调必须对称。
- reset 与 hotplug 并发路径必须联动分析。

## Required-Checks
- [ ] 端口级、entity 级、设备级 reset 均验证
- [ ] 失败回滚后状态标记一致

## Pitfalls
- 只恢复硬件不恢复 entity 状态，会表现为 reset 后设备不可用。
