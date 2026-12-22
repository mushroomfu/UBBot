# CDMA Segment And SVA

## Applies-To
- 子步骤：design.data-structures / develop.implement / verify.regression

## Responsibilities
- segment 管理本地注册、远端导入、SVA、长度、token 与生命周期。

## Key-Rules
- 注册前校验地址、长度、权限与上下文。
- grant、pin、IDR 分配和回收必须成对。
- 本地 segment 与远端 segment 方向语义不可互换。

## Required-Checks
- [ ] 空指针、零长度、越界长度有 UT
- [ ] grant 失败后的回收路径完整
- [ ] reset 后 segment 状态一致
