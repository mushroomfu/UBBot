# UBUS Hotplug Component

## Applies-To
- 影响阶段/子步骤：design.interface / develop.implement / verify.integration / verify.ras

## Load-When
- 需求触及热插拔、slot 事件、entity 添加或移除。

## Responsibilities
- 处理热插拔事件，协调 entity、resource、link 和 RAS。

## Key-Rules
- 添加、移除、失败回滚三条路径必须对称。
- 移除前阻止后续异步任务继续访问 entity。

## Required-Checks
- [ ] 重复添加和移除无资源泄漏
- [ ] 热插拔期间 RAS 事件处理正确

## Pitfalls
- 漏掉异步事件排空会在移除后访问失效 entity。
