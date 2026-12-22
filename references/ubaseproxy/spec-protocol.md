# UBASEPROXY Spec Protocol

## Applies-To
- requirement.spec-basis / develop.spec-helper / review.spec-review

## Normative Sources
| 来源 | 适用范围 | 执行规则 |
|---|---|---|
| 目标内核的Linux auxiliary bus实现 | driver注册和probe/remove | 函数签名和生命周期以目标源码为准 |
| UBASE provider源码 | 设备枚举、匹配名、能力位、创建条件 | 必须记录文件与行号，禁止猜测 |
| 项目kernel conventions | 风格、错误处理、兼容性 | 实现和审查必须逐项检查 |

## Protocol Rules
- 当前阶段不定义硬件寄存器或新增用户态协议。
- auxiliary匹配名必须来自provider侧id和suffix组合证据。
- 故障event id必须确认模块编号无冲突。
- 新增公共结构或UAPI时必须单独评估ABI/KABI。

## Required-Checks
- [ ] 每项设计决策有代码或规范依据
- [ ] 无未确认的硬件数值进入实现
- [ ] provider和consumer的生命周期契约一致