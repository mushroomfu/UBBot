# <Module> Spec Protocol

> 承载规范章节、寄存器定义、跨态协议与兼容性约束。无专属规范时明确写“不适用”，不可留空。

## Applies-To
- 子步骤：requirement.spec-basis / develop.spec-helper / review.spec-review
- 任务类型：feature / bugfix / optimization

## Load-When
- 需求、设计、实现或审查涉及协议、寄存器、ABI/KABI、跨态接口时

## Normative-Sources
| 来源 | 版本/章节 | 适用范围 | 必须满足的约束 |
|---|---|---|---|
| `<spec-name>` | `<version §x.y>` | `<接口/寄存器/流程>` | `<可执行规则>` |

## Register-And-Protocol-Rules
- 寄存器：<offset / bit / access / reset value / side effect；不适用则写明>
- 跨态协议：<字段 / 长度 / 编码 / 错误码 / 兼容规则；不适用则写明>
- ABI/KABI：<锁定项 / reservation 做法 / 兼容策略>

## Required-Checks
- [ ] 设计决策逐项标注规范依据或“不适用”
- [ ] 实现与规范章节、寄存器定义、错误码一致
- [ ] 审查已验证兼容性与跨态输入边界

## Pitfalls
- <如：只写“符合规范”但不标章节，导致无法审查>
