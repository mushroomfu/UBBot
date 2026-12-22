# Closeout-Readiness Checklist

> 共享层：closeout 前置核验协议。ub-leader 在主干阶段全部完成后、进入 closeout 各步骤之前加载本文件，核验全阶段产物齐全且正确。
> Leader 在 closeout-readiness 门禁前加载本文件。机读校验由 `scripts/closeout_checklist.py` 提供。

## Applies-To
- 阶段：closeout 前置（主干完成后、closeout 步骤 1 之前）
- 适用：所有 UB 模块

## 触发条件
1. 主干阶段全部完成（dev 模式：review 通过；full 模式：verify 通过或跳过）
2. workflow context 存在（`.knowledge/events.ndjson` 已有 workflow.started + 各 subagent 终态事件）

## 校验项

按流程模式（dev / full）核验。每项要求**文件存在且非空**（目录要求存在且含文件）。

### 主干产物（dev 模式必检）

| 阶段 | 产物 | 校验内容 |
|------|------|---------|
| requirement | `requirement_analysis.md` | 四段完整（原始需求/澄清记录/分类结果/内容清单） |
| design | `detailed_design.md` | 存在且无占位符（TBD/TODO/适当） |
| design | `delta/<domain>/spec.md` | 机读格式（## ADDED / ## Requirement: / ### Scenario: / GIVEN/WHEN/THEN） |
| design | STC 用例（`<module>-stc-output/`） | json + xlsx + run_stc.sh + verify_*.sh 齐全；review PASS |
| pre-dev（profile 启用时） | `.verification/red/` | 当前设计/测试输入绑定的 RED 基线与逐 case 原始失败证据；独立核验 red-ok |
| 验证与审查 | `.verification/context.json`、`.verification/results/` | 工作流/run/attempt 与当前输入绑定；逐 required entry 仅接受最新终态 generation |
| develop | `implementation_notes.md` | 存在且非空 |
| develop（compile 子步骤） | `patch/*.patch` | 至少 1 个社区合规 patch |
| develop（compile 子步骤） | `patch_report.md` | 存在且含 validate 结果；不早于最新 patch |
| develop（compile 子步骤） | `pre_review_report.md` | 存在且无阻断 Error；不早于最新 patch |
| develop（compile 子步骤） | `compile_report.md` | 存在且 `Status:` 可解析（PASS/FAIL/DEFERRED）；PASS→passed，FAIL→failed，DEFERRED 仅当 profile 显式声明 `verification_level: deferred` 才计 not_applicable，否则阻断；不早于最新 patch |
| test | `test_report.md` | 义务与豁免**由当前 profile manifest 推导**：required verification 条目声明 `test_report` → 必须存在且 `Status: PASS`（BLOCKED/ABORTED→failed，DEFERRED→阻断）；profile 显式声明 build-only/deferred 且无 required 条目要求 → not_applicable（豁免依据入报告）。不得按模块名或裸 `--build-only` 推断 |
| review | `module_review_report.md` | 存在且含审查结论；blocking findings 已修复或显式 waive；不早于最新 patch |

### full 模式追加

| 阶段 | 产物 | 校验内容 |
|------|------|---------|
| verify | `deploy_report.md` | 存在且 RPM 安装/目标文件验证通过 |
| verify | `stc_exec_report.md` | 存在且全部 required STC 用例通过（`--stc` 启用时） |

### 知识事件（workflow context 存在时必检）

| 产物 | 校验内容 |
|------|---------|
| `.knowledge/events.ndjson` | 存在且可解析；含 workflow.started + 各阶段终态事件 |
| `.knowledge/retrieved.json` | 存在（routing 0e 建立 workspace 时产出） |

> `.knowledge/episode.json` / `candidates.json` / `registry-receipt.json` 是 closeout 步骤 3 产出，**不在本清单核验范围**（此刻尚未生成）。

### 门禁通过态

| 门禁 | 通过条件 |
|------|---------|
| red-ok | profile 启用 pre-dev 时，隔离 baseline 上逐 case 预期断言失败；缺失、陈旧或环境失败均阻断 |
| requirement-clarify | 澄清问题已用户回答 + 内容清单草案已确认 |
| design-gate | 设计覆盖需求 + 影响分析 + 规范依据 + STC 已生成 + 用户确认 |
| compile-pass | 编译成功 + patch validate 通过 + pre-review 无阻断 |
| review-gate | blocking findings 全部修复或显式 waive（记录批准人） |
| deploy-ok（full） | RPM 安装成功 + 目标文件验证通过 |
| stc-pass（`--stc`） | 全部 required STC 用例通过 |

## 状态语义

每项校验的终态使用全工作流统一枚举（唯一定义在 `agents/ub-leader.md`）：
`passed / failed / deferred / not_applicable`。

- **deferred 绝不等于 passed**：required 验证项延期一律阻断，除非当前 profile manifest 显式声明该延期（`verification_level: deferred`），此时按 not_applicable 记录并附 profile 依据。
- **豁免必须显式且来自当前 profile**：机读校验从 `references/<module>/_manifest.yaml` 的 verification 条目推导 test_report 义务；`--build-only` 只是与 profile 的一致性断言，与 profile 矛盾时被拒绝。
- **当前版本绑定**：patch_report / pre_review_report / compile_report / test_report / module_review_report 不得早于最新 `patch/*.patch`（compile-fix 改 patch 后旧预检全部失效，必须重跑）。

## 执行方式

leader 在 closeout 步骤 1 之前：

1. 加载本文件，逐项人工核验（L2/L3 校验已在各 subagent 返回时做过 per-stage 检查；本步骤做**聚合收尾核验**）
2. 调用机读校验（必做）：
   ```bash
   python -B skills/ub-workflow/scripts/closeout_checklist.py \
     --workspace ub-workspace/changes/<change-id> \
     --module <module> --mode <dev|full> [--stc] [--build-only]
   ```
   （full 模式跑了 STC 就必须显式传 `--stc`，与 `--stc` 启用语义一致）
   → 三层校验：存在性 + 结果 schema（Status 词表）+ 当前版本绑定与 profile 一致性；
   逐项输出 `passed/failed/deferred/not_applicable`，exit 0（无 failed/deferred 阻断项）/ 1（有阻断项）
3. 全绿 → 进入 closeout 步骤 1（workflow_report.md）
4. 有缺失/阻断 → 按下表处理，**不得进入 closeout**

## 失败处理

| 缺失项 | 处理 |
|--------|------|
| requirement/design 产物缺失 | 回退 `ub-design`（resume）补齐 |
| develop 产物缺失（含 compile 子步骤件套） | 回退 `ub-develop` 补齐 |
| test 产物缺失 | 回退 `ub-ut` 补齐 |
| review 产物缺失 | 回退 `ub-review` 补齐 |
| verify 产物缺失（full） | 回退 `ub-verify` 补齐 |
| 知识事件缺失 | 补发对应终态事件（通常由 subagent 调 knowledge_capture.py；review 由 Leader 在完整性校验通过后代写） |
| 多项缺失 | 报告用户，按最前缺失阶段回退 |

## 产物
- 核验报告（内联展示或 `closeout_readiness_report.md`，若调用脚本则由脚本输出）

## 门禁
本清单全绿是 closeout 的**硬前置**；任一项不满足，closeout 步骤 1 不得开始。

## Pitfalls
- 把 stc-pass 等同于本清单 → stc-pass 只验 STC 用例通过，不验全产物；本清单是聚合核验。
- 在 episode/candidates 未生成时报缺失 → 这些是 closeout 产出，不在本清单范围。
- 按模块名硬编码豁免名单 → 豁免只来自**当前** profile manifest 的 verification 条目（历史上被当作 build-only 的模块可能已要求 UT run/coverage/regression）；名单会过期，manifest 不会。
- 把 DEFERRED/BLOCKED 报告当作通过 → deferred 绝不等于 passed；required 义务延期且无 profile 显式声明 → 阻断。
- 用旧报告过清单 → compile-fix 改动 patch 后，早于最新 patch 的预检/验证报告一律判 STALE 阻断，必须重跑。


执行报告必须按 `references/_shared/artifact-contracts.md` 的执行回执 v3 生产：裸命令用 `run --report-mode command`；自带报告的 runner 用 `run --report-mode structured`，并通过 `--report-dir "{report_dir}"`（或 `{report_path}`/指定环境变量）输出到本轮隔离目录。review/远程返回用 Leader 的 `begin`→执行及完整性检查→`complete --generation <本轮 begin 返回的 token>`。新 begin/run 会立即使旧 PASS 失去当前完成资格；逐 required entry 留证，只有最新 terminal generation 可用于收尾。缺失、迟到或绑定不符均阻断，不得事后给旧报告补签。
