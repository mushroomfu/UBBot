# <Module> Failure Modes（故障模式库）

> 承载横切 debug/排障。按症状/模块/类别组织已知故障 + 根因 + 修复 + 经验沉淀。
> `ub-leader` 失败处理时查本库；新故障修复后回填本库（closeout.learnings）。

## Applies-To
- 横切：任何阶段遇问题

## 故障条目格式（每条一节）
### <故障症状，如 xxx_failed>
- 类别：<refcount_leak / resource_leak / api_misuse / …>
- 涉及组件：<模块子组件>
- 根因：<根因，不是表面现象>
- 复现：<步骤>
- 修复：<改动>
- 经验沉淀：<避免再犯的规则>

## Pitfalls
- 修了症状没追根因 → 同类故障复发（家规 W6）
