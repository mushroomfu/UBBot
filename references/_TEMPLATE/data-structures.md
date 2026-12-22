# <Module> Data Structures

## Applies-To
- 语义阶段/子步骤：design.data-structures
- 任务类型：feature / bugfix

## Load-When
- 设计涉及新增/修改核心结构体、状态机、引用计数

## Key-Rules
- 核心结构体：<名称 / 关键字段 / 生命周期 / 锁保护>
- 引用计数 / 资源所有权：<谁分配谁释放 / refcount 规则>
- 状态机：<状态枚举 + 合法转换>

## Required-Checks
- [ ] 新增字段是否影响 KABI（结构体大小/布局）
- [ ] 并发访问字段是否有锁保护
- [ ] 资源释放路径对称

## Pitfalls
- <如：refcount 泄漏 / use-after-free 高发点>

## Examples
- <结构体定义 + 字段注释>
