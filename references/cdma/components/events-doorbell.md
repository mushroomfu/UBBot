# CDMA Events And Doorbell

## Applies-To
- 子步骤：design.interface / develop.implement / verify.perf / verify.regression

## Responsibilities
- JFC 完成事件、JFAE 异步事件、poll / wait 与 doorbell mmap。

## Key-Rules
- SQE 写入后按既有屏障顺序更新 doorbell。
- CQE owner 位、ci 翻转与 arm_sn 更新保持一致。
- 异步回调访问对象前后维持正确引用计数。

## Required-Checks
- [ ] poll 与 wait 两种模式都有回归
- [ ] CQ 环绕与空队列边界有 UT
- [ ] 热路径无多余锁区和日志
