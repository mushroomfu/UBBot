# UBASE/UNIC Spec Protocol

> 承载 kernel API、firmware 契约、硬件字段与兼容性约束。具体数值必须逐需求查证，不在 profile 中臆造。

## Applies-To
- 子步骤：requirement.spec-basis / review.spec-review
- 任务类型：feature / bugfix / optimization

## Load-When
- 需求涉及 ethtool、netdev ops、opcode、cmdq、ctrlq、mailbox、寄存器、firmware 消息或 KABI

## Normative-Sources
| 来源 | 适用范围 | 必须满足的约束 |
|---|---|---|
| 目标 kernel 头文件 | ethtool、netdev 与内核 API | 签名必须与目标版本一致 |
| UBASE/UNIC 现有代码 | cmdq、ctrlq、mailbox、消息结构与错误语义 | 新能力优先复用现有模式 |
| 厂商 Firmware Interface Specification | opcode、寄存器、字段、状态码 | 找不到定义时立即停止并请求确认 |

## Register-And-Protocol-Rules
- opcode：先在现有枚举或定义中搜索；新增值必须引用厂商文档。
- firmware 消息：逐字段确认类型、偏移、对齐、字节序、取值范围、特殊值和保留位。
- kernel API：读取目标 kernel 头文件，禁止按旧版本或印象补签名。
- ABI/KABI：对外结构和回调变化必须评估兼容性；无法确认时阻断实现。
- `develop.spec-helper`：本 profile 未识别到可执行 helper，因此不启用。

## Required-Checks
- [ ] 每个硬件定义标注已验证、推断或未知
- [ ] 未知项已阻断进入实现
- [ ] review 已复核 firmware、kernel API 和兼容性

## Pitfalls
- 写“使用正确 opcode”但不给来源，会让设计无法审查。
- 把字段含义从另一个芯片或旧版本迁移过来，可能导致 firmware 错误甚至设备异常。
