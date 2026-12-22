# UBUS Spec Protocol

> 承载规范章节、寄存器定义、跨态协议与兼容性约束。无专属规范时明确写“不适用”，不可留空。

## Applies-To
- 子步骤：requirement.spec-basis / develop.spec-helper / review.spec-review
- 任务类型：feature / bugfix / optimization

## Load-When
- 需求、设计、实现或审查涉及协议、寄存器、ABI/KABI、跨态接口时

## Normative-Sources
| 来源 | 版本/章节 | 适用范围 | 必须满足的约束 |
|---|---|---|---|
| UB Base Specification | 2.0，第 10 章资源管理 | resource、decoder、配置与消息路径 | 设计逐项标注规范依据 |
| openEuler KABI 规则 | 当前目标内核版本 | ops 与对外结构体 | 扩展使用 reservation |

## Register-And-Protocol-Rules
- 寄存器：具体 offset、bit、access 和 side effect 在需求设计中逐项引用；本 profile 不臆造硬件数值。
- 消息协议：新增 `msg_code` 或 `sub_msg_code` 时记录长度、编码、错误处理和兼容策略。
- ABI/KABI：对外 ops 和结构体扩展走 KABI reservation，禁止直接破坏布局。
- `develop.spec-helper`：UBUS 未识别到可执行 helper，因此不启用；规范仍用于 requirement 与 review。

## Required-Checks
- [ ] 设计决策逐项标注规范依据或“不适用”
- [ ] 实现与规范章节、寄存器定义、错误码一致
- [ ] 审查已验证兼容性与跨态输入边界

## Pitfalls
- 只写“符合规范”但不标章节，会导致设计和审查无法复核。
