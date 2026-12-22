# UBASE cmdq Component

## Load-When
- 变更涉及 firmware 命令、CSQ/CRQ、timeout、reset 并发或 mailbox-by-event

## Key-Rules
- 复用 `ubase_cmd_send_inout()`、`ubase_cmd_send_in()` 及扩展版本。
- 保持描述符检查、锁、queue space、doorbell、等待响应和错误清理顺序。
- reset 或 CMD_DISABLE 状态下的返回与重试语义必须沿用既有路径。

## Required-Checks
- [ ] 队列满、timeout、reset 并发、非法参数和内存失败已覆盖
- [ ] 新 opcode 有 firmware 来源和 LLT
