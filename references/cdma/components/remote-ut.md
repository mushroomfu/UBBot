# CDMA Remote UT

## Applies-To
- 子步骤：test.ut-gen / test.mock / verify.compile / verify.run

## Responsibilities
- 当前 live profile 先执行 build-only compile；生成 tests 目录内容后，后续债再委派
  SSH runner 在远程环境运行。

## Key-Rules
- build-only 档位允许统一 runner 执行 CMake/Kbuild 编译；不得声称执行 UT 或硬件 run。
- legacy runner 候选：`cdma/remote-compiler/scripts/compiler.py`，仅作反例与迁移输入，不得作为 unified required runner。
- shared lifecycle：`skills/ub-compile/scripts/remote_verify.py`。
- build-only runner：`skills/ub-compile/scripts/build_only_verify.sh`。
- SSH 环境引用：`cdma-remote-compiler-ssh`。
- 测试与 Mock 自动修复最多 5 次；源码缺陷只报告。
- shared lifecycle 已补齐递归 staging、非零退出码、截断失败诊断、always-run report、
  durable report 下载、cleanup opt-in、subprocess timeout 与非交互 SSH hardening，
  并有 fake-SSH 回归测试。
- CDMA remote run plan 仍须补齐真实远程 compile/run/report 命令；未完成前不得把
  remote/hardware run 标为通过。

## Required-Checks
- [ ] SSH 配置展示并确认
- [ ] 远程 session 目录隔离
- [x] build-only runner 已抽取并通过 fake Kbuild/CMake 回归
- [x] shared lifecycle 已抽取并通过 fake-SSH 回归
- [ ] CDMA live plan 已从真实远程命令取证并通过 dry-run
- [ ] test report 来自真实远程执行

## Pitfalls
- build-only report 不等于 remote UT report。
