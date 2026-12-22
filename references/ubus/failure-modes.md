# UBUS Failure Modes（故障模式库）

> 承载横切 debug/排障。按症状/模块/类别组织已知故障 + 根因 + 修复 + 经验沉淀。
> `ub-leader` 失败处理时查本库；新故障修复后回填本库（closeout.learnings）。

## Applies-To
- 横切：任何阶段遇问题

## 故障条目格式（每条一节）
### 模块加载失败
- 类别：配置依赖
- 涉及组件：Kconfig、初始化
- 根因：`CONFIG_UB`、`CONFIG_UB_UBUS` 或 UBFI 前置依赖缺失。
- 复现：在目标内核 workspace 使用缺失组合构建或加载。
- 修复：补配置依赖并覆盖 Kconfig matrix。
- 经验沉淀：默认配置通过不能替代矩阵验证。

### reset 后设备不可用
- 类别：恢复路径
- 涉及组件：ras、reset、entity
- 根因：恢复流程或 entity 状态标记没有对称恢复。
- 复现：执行 reset 场景并检查设备重新可用。
- 修复：对齐 reset 回调和状态恢复。
- 经验沉淀：reset、RAS、hotplug 必须联动审查。

### hotplug 移除异常
- 类别：生命周期
- 涉及组件：hotplug、entity、resource
- 根因：事件处理、entity 移除或资源释放不对称。
- 复现：反复执行添加与移除。
- 修复：补回滚与释放路径。
- 经验沉淀：注册路径必须同时检查注销和失败回滚。

## Pitfalls
- 修了症状没追根因 → 同类故障复发（家规 W6）
