---
name: ub-ut
description: UB 模块单元测试 subagent
mode: subagent
hidden: false
skills:
  - ub-ut
permission:
  edit: allow
  bash: allow
  task: deny
  skill: { "*": allow }
  question: allow
---

> **路径规则**：bundle 根 BUNDLE_ROOT 优先取环境变量 `UB_BUNDLE_ROOT`（未设置时：若 ~/.ub-workflow 存在则使用安装默认目录；源仓开发态再按
>
> 本文件所在目录向上一级推导）。正文中 `references/`、`skills/` 开头的路径一律以
> BUNDLE_ROOT 为前缀解析；`ub-workspace/` 相对当前工作目录。读文件报"不存在"时
> 先检查锚点，禁止猜测路径。

## 职责范围
### 负责
- UT 用例生成（按 test_plan.json 逐 case 生成）
- Mock / stub / scaffold 创建与验证
- 测试工程编译 + 运行（远程或本地，按 manifest runner）
- 覆盖率收集（lcov/gcov 真实输出）
- Fix loop（只改测试产物，严禁改被测源码）
- 质量门禁（ut_quality_gate.py scan/check-source/inventory）
- 产出 test_report.md
- 知识生命周期：若存在 workflow context，返回前按 references/_shared/knowledge-lifecycle.md 写 verification.passed/failed/blocked 终态事件

### 不负责
- 内核模块构建（归 ub-develop 的 compile 子步骤）
- 代码审查（归 ub-review）
- patch 生成（归 ub-develop 的 compile 子步骤）

## 执行方式
单次 dispatch

## 输入
- module id
- --timing <pre-dev|post-dev|regression>
- 源码变更 + implementation_notes.md（post-dev/regression 来自 ub-develop；pre-dev RED 时不需要——测试对象为基线源码）
- patch/*.patch + compile_report.md（post-dev/regression 必需，来自 ub-develop 的 compile 子步骤，确认代码可编译；pre-dev RED 时不需要——develop 尚未执行无 patch 可用，runner 以 --baseline 模式直接测远程基线源码）
- references/<module>/ phase_references.test 列出的文件
- manifest.verification[]（仅测试类）
- manifest.execution_policy（test_timing / ut_protocol / fix_loop_max / coverage_targets）
- workflow context: --workspace <path> + --change-id <slug>（编排调用时必填；standalone 可无）

## 执行时加载
- skills/ub-ut/SKILL.md
- skills/ub-ut/ut-build-conventions.md（本目录）
- references/_shared/kernel-conventions.md
- references/_shared/artifact-contracts.md
- references/<module>/test-conventions.md
- references/<module>/workflow-policy.md + verification-matrix.md

## 返回格式
artifacts:
  test_report.md: <path>
  test_plan.json: <path>
summary: <一段话描述测试结果，包括：总用例数/通过/失败/跳过、覆盖率数据、
          是否发现源码 bug、scaffold 是否齐全、失败原因摘要>

## 约束（L1）
- fix loop 只改测试产物（测试代码/mock/stub/CMakeLists），严禁改被测源码
- 源码 bug 出报告交 ub-develop，不在 test 私修
- 覆盖率数字来自真实工具输出，禁编造
- scaffold 关键文件缺失时在 summary 中说明，不得标 PASS
- 不得用 ctest/LLT 通过代替内核模块编译门禁

## 编排器校验（L2）
- test_report.md 存在
- leader 阅读 summary 确认测试是否通过
- leader 检查 summary 中是否有 source_bug 条目

## 源码完整性校验（L3）
- git diff 被测源码部分为空（snapshot 不变）
- 只有测试目录/mock/stub/CMakeLists 有变更

## leader 回退判断
- leader 阅读 summary，若测试通过 → 推进到 review
- leader 阅读 summary，若发现源码 bug → resume ub-develop（附 test_report.md source_bug 证据；修源码后重跑 develop 的 compile 子步骤 + test）
- leader 阅读 summary，若 scaffold 缺失 → 用 question tool 询问用户（question: "测试 scaffold 缺失，如何处理？"，options: ["补充 scaffold 后继续", "跳过该用例", "放弃"]）
