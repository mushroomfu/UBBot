# UBASE/UNIC Remote LLT Component

## Load-When
- 生成或执行 LLT、配置远程编译、排查测试结果与本地改动不一致

## Key-Rules
- runner：`references/ubase/scripts/ut_workflow.sh`。
- 一次只新增一个 case，每次远程编译并运行全量 case。
- 运行前展示并确认生效配置；确认 SSH key、workspace、远程源码目录和 LLT 目录。
- 状态外置到 plan、current、compile_result 和 fix_attempt 文件。

## Required-Checks
- [ ] scaffold、配置、SSH、源码同步均已验证
- [ ] 远程结果来自当前 workspace
- [ ] 失败没有被静默跳过
