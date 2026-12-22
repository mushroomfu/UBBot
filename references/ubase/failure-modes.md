# UBASE/UNIC Failure Modes（故障模式库）

> 承载横切 debug/排障。新故障修复后回填根因和验证证据。

## Applies-To
- 横切：任何阶段遇问题

## 故障条目
### LLT 部署成功但没有验证到本地修改
- 类别：环境配置错误
- 涉及组件：remote LLT、`ut_test_config.ini`
- 根因：生效配置的本地 workspace 或远程目录指向旧项目。
- 复现：核对配置路径、远端同步目录和被测提交。
- 修复：展示配置并由用户确认；SSH 连通性与同步路径都通过后再执行。
- 经验沉淀：远程可连接不等于远程验证的是当前代码。

### UNIC 链接出现大量 UBASE undefined reference
- 类别：LLT scaffold 缺陷
- 涉及组件：UNIC CMake、UBASE driver sources
- 根因：UNIC LLT 未把 `UBASE_DRIVER_SRCS` 传给目标。
- 复现：远程编译 UNIC LLT。
- 修复：补齐 CMake 依赖并重新编译全量 case。
- 经验沉淀：先验证 scaffold，再分析生成器。

### cmdq 请求超时或队列卡死
- 类别：队列状态错误
- 涉及组件：cmdq、reset、firmware
- 根因：PI/CI、queue space、CMD_DISABLE 或 reset 状态处理不一致。
- 复现：覆盖队列接近满载、reset 并发和 timeout 路径。
- 修复：沿既有 cmdq 路径核对锁、状态位、doorbell 和错误码。
- 经验沉淀：不要绕过公共 cmdq 封装。

### UNIC channel 热修改后资源异常
- 类别：资源生命周期
- 涉及组件：channel、TX/RX、NAPI、RSS
- 根因：重建失败路径没有恢复旧 channel 或对称释放 DMA/NAPI 资源。
- 复现：open 状态修改 channel，并注入中途失败。
- 修复：在 `channels.mutex` 保护下补回滚与对称释放。
- 经验沉淀：创建、销毁、reopen、reset 必须联动审查。

## Pitfalls
- 修症状不追配置、状态机或生命周期根因，会让同类错误反复出现。
