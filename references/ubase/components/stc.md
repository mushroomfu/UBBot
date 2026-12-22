# UNIC STC Component

## Load-When
- 设计 UNIC 外部可观测行为验证、可靠性场景或系统测试

## Key-Rules
- 流程：analyst → collect → P6 用户确认 → generate → review。
- STC 只验证外部可观测行为；内部指针、编译配置和需重编注入归 LLT 或 CI。
- A 类场景验证具体结果；B 类高风险场景以末尾 `echo ALIVE` 判断系统存活。
- 每份设计至少有一条可靠性场景，并执行脚本语法和源码交叉校验。

## Required-Checks
- [ ] verify 命令引用的 debugfs、sysfs 或日志路径有源码证据
- [ ] B 类场景不会假装验证内部状态
