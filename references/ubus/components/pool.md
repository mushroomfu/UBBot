# UBUS Pool Component

## Applies-To
- 影响阶段/子步骤：design.data-structures / develop.implement / verify.regression

## Load-When
- 需求触及消息池、notify handler 或端口 reset 通知。

## Responsibilities
- 管理消息池和通知载荷，向处理函数分发 reset 等事件。

## Key-Rules
- 消息长度和载荷类型必须在消费前验证。
- notify handler 的注册与注销必须对称。

## Required-Checks
- [ ] 非法长度和未知消息类型被拒绝
- [ ] reset notify 走正确端口

## Pitfalls
- 未校验载荷长度会把格式错误的消息带入恢复路径。
