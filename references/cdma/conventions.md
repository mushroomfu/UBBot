# CDMA Conventions

## Applies-To
- 子步骤：requirement.spec-basis / develop / review

## Key-Rules
- 开发顺序：设计确认 -> ABI 与头文件 -> 内核实现 -> 用户态实现 -> 远程验证。
- 命名：函数和结构使用 `cdma_` 前缀，宏与枚举成员使用 `CDMA_` 前缀。
- 内核代码遵循 Linux kernel 风格；数据路径小函数优先 `static inline`。
- ABI 修改同步 `include/uapi/ub/cdma/cdma_abi.h` 与 `libcdma/kernel_headers/cdma_abi.h`。
- patch generate / validate 是统一 workflow 基线步骤。

## Hard-Gates
- [ ] 禁止本地执行 gcc、g++、make 或 cmake；编译必须委派远程 SSH runner
- [ ] 修改源码前先展示文件清单、影响范围并获得用户确认
- [ ] 设计文档确认后才能进入代码阶段
- [ ] 代码确认后才能进入远程编译阶段

## Required-Checks
- [ ] 用户输入边界、错误码传播、goto 回收链已审查
- [ ] 锁、IDR、引用计数和异步回调生命周期已审查
- [ ] 数据路径性能影响有验证计划

## Pitfalls
- 自动修复测试与 Mock 可以最多重试 5 次；被测源码缺陷只能报告并走源码确认流程。
