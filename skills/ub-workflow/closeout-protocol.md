# Closeout 执行步骤

> ub-leader 在主干阶段全部完成后加载本文件，执行 closeout。

## 前置条件

主干阶段全部完成（review 通过 + verify 通过或跳过）。closeout-readiness 核验（步骤 0）全绿后才开始下列步骤。

## 执行步骤

### 0. closeout-readiness 核验（closeout 前置门禁）

加载 `skills/ub-workflow/closeout-checklist.md`，逐项核验全阶段产物齐全且正确（dev/full 模式产物 + 知识事件 + 门禁通过态）。机读校验**必做**（存在性 + 结果 schema + 状态语义 + 当前版本绑定 + profile 一致性）：

```bash
python -B skills/ub-workflow/scripts/closeout_checklist.py \
  --workspace ub-workspace/changes/<change-id> \
  --module <module> --mode <dev|full> [--stc] [--build-only]
```

义务与豁免由当前 profile manifest 推导；`--build-only` 只是与 profile 的一致性断言（profile 要求 test_report 时该参数被拒绝），不构成裸豁免。deferred 绝不等于 passed。

exit 0（无 failed/deferred 阻断项）→ 进步骤 1；exit 1 → 按 `closeout-checklist.md` 失败处理表回退对应阶段，**不得进入步骤 1**。

### 1. 生成 workflow_report.md

记录：module、change-id、需求、各阶段状态、加载的 reference、behavior Requirement/Scenario（如有）、delta 状态、pre-review 结果（来自 ub-develop 的 compile 子步骤，pre_review_report.md）、test（UT）与 compile 结果、compile-fix 轮次、review 轮次、产物清单、deploy 结果、archive 状态、knowledge episode/candidates/registry 状态、残留风险。

### 2. 归档 delta spec

执行 `skills/ub-workflow/scripts/archive_spec.py` 将 delta spec 合并到 `references/<module>/behavior/<domain>/spec.md`，采用两段式事务流程：

```bash
# 2a. dry-run：与真实归档同一 planner，预测冲突/错误并产出计划 receipt
python skills/ub-workflow/scripts/archive_spec.py \
  --workspace ub-workspace/changes/<change-id> --module <module> --dry-run
# exit 0 → 继续 2b；exit 1/2 → 按 archive-protocol.md 冲突解决/错误处理，不得强行提交

# 2b. 提交：--plan-file 校验 receipt 完整指纹（目标/旧摘要/待写入正文/改名目标），
#     目标被其他运行修改或 delta 被改动则拒绝过期计划
python skills/ub-workflow/scripts/archive_spec.py \
  --workspace ub-workspace/changes/<change-id> --module <module> \
  --plan-file ub-workspace/changes/<change-id>/.archive/plan-<timestamp>.json
```

提交产生事务记录 `.archive/tx-*.json`；写入失败自动回滚，中断恢复用 `--rollback-tx`。归档策略详见 `archive-protocol.md`。

### 3. 知识生命周期（结晶与注册）

若存在 workflow context：

1. 调用 `skills/ub-workflow/scripts/knowledge_finalize.py` 结晶事件流：
   ```bash
   python -B skills/ub-workflow/scripts/knowledge_finalize.py \
     --workspace ub-workspace/changes/<change-id> \
     --module <module> --change-id <change-id> --status completed
   ```
   → 生成 `.knowledge/episode.json` + `.knowledge/candidates.json`

   （`--status` 支持 completed|blocked|aborted|failed；成功链此处用 completed。非成功终态不走 closeout，由 leader 在退出路径 finally 调用，见 workflow-gates.md「退出前知识收尾」——**该节的 finalize + ingest 两步与本步骤 3 的 1+2 完全同构：成功链的 closeout 即 finally 收尾在 completed 终态的实例**）

2. 调用 `skills/ub-workflow/scripts/knowledge_registry.py ingest` 注册候选知识：
   ```bash
   python -B skills/ub-workflow/scripts/knowledge_registry.py ingest \
     --project-root . \
     --workspace ub-workspace/changes/<change-id> \
     --module <module> \
     --change-id <change-id>
   ```
   → 生成 `.knowledge/registry-receipt.json`

3. 验证 `events.ndjson`、`episode.json`、`candidates.json`、`registry-receipt.json` 均存在且可解析

### 4. delivery-report

记录：设计确认、review、LLT 状态、runner 配置确认、真实结果、未执行环境边界和残留风险。

### 5. learnings

新故障根因进入知识候选（由步骤 3 的 finalize + ingest 覆盖：episode → candidates → 晋升门禁）。**禁止直接改写 `references/<module>/failure-modes.md`**——正式 reference 变更走知识晋升 + 人工治理（knowledge-lifecycle.md 不可变规则 5）；failure-modes.md 是每次 change 都注入的模块知识，未经治理的自动回填会污染后续所有任务。

## 产物

- closeout-readiness 核验报告（步骤 0；若调用 `closeout_checklist.py`，由脚本输出）
- `workflow_report.md`
- `archive_report.md`（来自 archive_spec.py）
- `.knowledge/episode.json`（若存在 workflow context）
- `.knowledge/candidates.json`（若存在 workflow context）
- `.knowledge/registry-receipt.json`（若存在 workflow context）

## 门禁

closeout-readiness 核验（步骤 0）全绿 + `workflow_report.md` 完整 + archive 合并完成

## 知识生命周期时点汇总

| 时点 | 动作 | 执行者 |
|------|------|--------|
| workspace 建立后 | 写 workflow.started + retrieve | leader（routing.md 0e） |
| 各 subagent 返回前 | 写终态事件（completed/failed/blocked） | subagent 自行调用 knowledge_capture.py；**review 阶段例外**：ub-review 为 edit: deny + bash: deny，随返回提交 knowledge_event 载荷，由 leader 代写（产物责任分离，见 agents/ub-review.md） |
| closeout 时 | 结晶事件流（finalize）+ 注册候选知识（ingest） | leader（本文件步骤 3） |

> 完整协议见 references/_shared/knowledge-lifecycle.md 和 skills/ub-workflow/knowledge-promotion.md
