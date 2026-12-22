# <Module> API

## Applies-To
- 语义阶段/子步骤：design.interface / develop.implement / test.ut-gen
- 任务类型：feature / bugfix

## Load-When
- 设计或修改对外/内部接口时
- 写 UT 需要 mock/调用接口时

## Key-Rules
- 内核态接口：<函数签名 / 参数语义 / 返回值 / 错误码>
- 用户态接口：<ioctl / sysfs / netlink / 字符设备 等>
- 接口稳定性：<哪些是 ABI 锁定，改动须走 reservation>

## Required-Checks
- [ ] 新增接口参数校验完整
- [ ] 错误路径返回值符合约定
- [ ] 接口变更同步更新 data-structures.md / test-conventions.md

## Pitfalls
- <如：忘记校验用户态传入长度 → 越界>

## Examples
- <接口声明 + 一个调用示例>
