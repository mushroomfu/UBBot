# CDMA Queue And CTP

## Applies-To
- 子步骤：design.interface / develop.implement / verify.regression

## Responsibilities
- queue 聚合 JFC、CTP 与 JFS；CTP 描述本端和对端连接路径。
- 创建顺序：queue -> JFC -> CTP -> JFS；销毁顺序反向。

## Key-Rules
- IDR 分配与引用计数必须对称。
- 队列深度、SGE 和远端参数必须在进入硬件路径前校验。
- 错误路径按逆序释放已创建资源。

## Required-Checks
- [ ] 创建中途失败无泄漏
- [ ] TP 复用引用计数正确
- [ ] queue 深度边界有 UT
