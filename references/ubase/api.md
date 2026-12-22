# UBASE/UNIC API

## Applies-To
- 语义阶段/子步骤：design.interface / develop.implement / test.ut-gen
- 任务类型：feature / bugfix

## Load-When
- 设计或修改 UBASE 公共接口、UNIC netdev/ethtool 回调、firmware 命令时
- 写 LLT 需要 mock 外部依赖时

## Key-Rules
- UBASE 公共头文件位于 `kernel/include/ub/ubase/`；调用前读取真实声明，不凭记忆补签名。
- cmdq 常用入口：`ubase_cmd_send_inout()`、`ubase_cmd_send_in()` 及带 timeout 的扩展版本。
- device 常用入口：能力查询、reset stage、register/unregister 回调、activate/deactivate、MAC 与 bus EID。
- UNIC 对外路径：`net_device_ops`、`ethtool_ops`、IP/netdev notifier；签名必须对照目标 kernel 头文件。
- 新增 firmware opcode 或消息结构时，必须记录来源、字段、长度、字节序和错误语义。

## Required-Checks
- [ ] API 签名来自目标 kernel 源码或权威文档
- [ ] register/unregister、init/uninit、alloc/free 成对
- [ ] 输入值域、错误码和回滚路径完整
- [ ] LLT mock 能力与 `static inline` 限制已评估

## Pitfalls
- `static inline` 无法直接由 mockcpp 拦截；不要把 mock 失败误判成业务实现错误。
- ethtool 回调签名随 kernel 版本变化；复制旧版本实现会产生编译或运行错误。

## Examples
- firmware 读写：`ubase_cmd_send_inout(aux_dev, in, out)`。
- UNIC channel 变更：在锁保护下更新 channel 属性，失败时恢复旧状态。
