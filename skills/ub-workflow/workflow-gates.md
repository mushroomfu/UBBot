# 门禁规则与阶段推进

> ub-leader 在每次 subagent 返回后加载本文件，判断门禁是否通过、是否自动推进、是否回退。

## 门禁规则

| 门禁 | 类型 | 位置 | 通过条件 |
|------|------|------|---------|
| requirement-clarify | 硬门禁 | 进设计前 | 澄清问题已用户回答 + 内容清单草案已用户确认/修正 |
| design-gate | 硬门禁 | 进开发前 | 设计覆盖需求 + 影响分析 + 规范依据 + STC 已生成 + 用户确认 + （详细设计声明了 KABI/ABI 支撑路径时）已提示用户在 develop dispatch 前扩展 `references/<module>/_manifest.yaml` 的 `code_roots` 并获确认（manifest 变更不属 subagent 写域，须由用户执行；机制见 ub-patch skill 输入契约） |
| red-ok | 自动 | manifest 启用 pre-dev 时，design-gate 后、develop 前；closeout 再核验 | 能力检查后由 red_gate.py run 以独立 baseline_repo 为 cwd 执行 profile 的 baseline_argv（插件工具用 `{bundle_root}/...`，拒绝源码外链逃逸），封存逐 case 预期断言失败、原始日志及设计/测试输入摘要；develop 前 red_gate.py require 必须成功，closeout 独立消费最新 RED；缺失、BLOCKED、陈旧或篡改均阻断，deferred 不豁免（组织级例外条款见下方小节） |
| compile-pass | 自动 | 进 post-dev test 前 | compile_report.md 存在 + 编译成功 + patch/*.patch 存在 + patch_report.md 存在 + patch validate 通过 + pre_review_report.md 存在且无阻断 Error + 三份报告绑定最终版 patch（compile-fix 每轮已重跑 validate/pre-review，禁止沿用旧回执；WF-11） |
| review-gate | 自动 | 进 verify 前 | blocking findings 全部修复或显式 waive（记录批准人）+ reviewer≠writer（按实际执行实例判定，角色改名不满足）+ 本轮审查的 patch 系列指纹 = 当前 patch/*.patch 指纹（**指纹定义 = `change_context.py verify-series` 输出的 `series_fingerprint`**，其口径为逐 patch 从首个 `diff --git` 到 EOF 的 SHA-256，再按顺序聚合；社区元数据头不影响指纹，但代码空白和 patch 边界保留；review 后 patch 被重新生成而未复审 → 指纹不一致 → 阻断重审）+ 前后源码快照对比一致（source_snapshot.py compare exit 0）+ module_review_report.md 已由 leader 依 report_body 落盘（compare 之后，R6-1 时序） |
| deploy-ok（full） | 硬门禁 | 部署后 | RPM 安装成功 + 目标文件验证通过 |
| stc-pass（full，`--stc`） | 自动 | 进 closeout 前 | 全部 required STC 用例通过 |
| closeout-readiness | 自动 | 进 closeout 前（stc-pass 之后） | 全阶段产物齐全且非空（`closeout-checklist.md` / `closeout_checklist.py` 全绿） |

### red-ok 组织级例外条款（用户显式批准的例外，不绕过程序化门禁）

red-ok 的常规通过线：全部 case ∈ {done-red, pre-passed} 且有效 done-red ≥ 1 且 red-indeterminate = 0（判定细则见 ub-ut SKILL.md；pre-passed 列风险清单记录不阻断）。存在 red-indeterminate 或 0 个有效 done-red 时，**由 leader 在本门禁问用户**（subagent 只记录清单随 test_report 返回，不向用户问询）：

- ① 存在 red-indeterminate → 问 `[accept-red（接受为已知风险）/ manual-fix（修复测试或环境后重跑 pre-dev RED）/ abort]`；accept-red 须在 test_report.md 记录批准人 + 接受的 indeterminate 清单。
- ② 全部 pre-passed（0 有效 done-red）→ 问 `[proceed-without-red（放弃 TDD 前置继续）/ regenerate-tests（重新生成测试）/ abort]`；proceed-without-red 须记录批准人。

记录批准人后 red-ok 以"用户显式豁免"放行进入 develop；未记录 = 未放行。该条款是**结果评估层面**的用户显式批准例外并留痕：它不豁免 red_gate.py 程序化门禁的完整性检查——RED 证据缺失、陈旧或被篡改仍然阻断（与 waiver 同规则，批准人是问责锚点）。

## 只设计流程的终止门禁

只设计流程（`--stage design`）在 design-gate 确认后终止，不进 develop：

| 门禁 | 类型 | 位置 | 通过条件 |
|------|------|------|---------|
| design-gate（终止） | 硬门禁 | 只设计流程终点 | 设计覆盖需求 + 影响分析 + 规范依据 + STC 已生成 + 用户确认（详细设计声明 KABI/ABI 支撑路径时同样提示用户扩展 manifest code_roots） → 流程结束 |

只设计终止后：
- 产出 `design_only_summary.md`：记录需求 + 设计 + STC + design-gate 确认状态
- 不跑 closeout（closeout 假设主干全完成，不适用于只设计）
- 不归档 delta spec（设计还没落地，不合并到 behavior spec）
- 后续可 resume：`--mode dev`（design-gate 已通过，直接进 develop）

## 自动推进规则

| 阶段 | 完成后进入 |
|------|-----------|
| design-gate（test_timing 含 pre-dev 时） | test（pre-dev RED，--timing pre-dev） |
| test（pre-dev RED，red-ok 通过） | develop |
| develop（含 compile 子步骤，compile-pass 通过） | test（post-dev） |
| test（post-dev） | review |
| review（通过） | verify |
| verify | closeout |
| closeout | 结束 |

> develop 是单次 dispatch ub-develop（内部串行：实现 → patch → pre-review → 编译 + compile-fix）。返回后 leader 依次核验 develop-pass（implementation_notes）与 compile-pass（patch 件套 + 编译结果）两道门禁，均通过才推进 test。

## 门禁顺序

requirement-clarify(用户回答+确认草案) → design-gate → [pre-dev 能力检查 + red-ok（仅 test_timing 含 pre-dev 的模块）] → compile-pass → review-gate → deploy-ok（full） → stc-pass（full，`--stc`） → closeout-readiness

## review-gate severity 策略

- `blocking_severities` 默认 `[high, medium]`（对齐现有模块审查现状：high+medium 必修）；low 可选
- waive 任一 blocking finding 必须**记录批准人**，不可静默放行

## 失败回退

| 失败 | 回退到 |
|------|--------|
| 需求遗漏 | `requirement`（resume ub-design，重新返回澄清问题+内容清单草案） |
| 设计不一致 | `design`（resume ub-design + design-gate） |
| design-gate 条件 resume 达 3 次仍未通过 | 停下升级给用户 |
| pre-review 有阻断 Error | 阻断，报告 pre-review 问题给用户（develop 子步骤内部不绕过） |
| compile 失败（达 max-retries） | 阻断，报告未解决错误给用户 |
| compile-fix 改了功能逻辑 | 阻断，回退到 `develop`（leader 查 compile_fix_log.md 判定，重新 dispatch ub-develop） |
| 测试发现源码 bug | `develop`（resume ub-develop 附 source_bug 证据；修源码后重跑 develop 的 compile 子步骤 + test） |
| 审查发现实现问题 | `develop`（resume ub-develop 附 findings 证据）→ 回跑 develop 的 compile 子步骤 → `test` → 复审 |
| 审查发现设计问题 | `design`（resume + design-gate） |
| review 轮次耗尽（max 3） | 停下升级给用户 |
| 越界改码（快照失败） | 本轮结果无效（其 PASS 不接受）；review → 更换另一位 reviewer 重新 dispatch（计入轮次，再犯升级用户）；verify → 排查后重新 dispatch |
| STC 失败 | `develop`（resume ub-develop 附 stc_exec_report.md 失败证据；由 ub-develop 对照设计+实现判定根因，verify 只报事实不判根因） |
| ub-develop 判定设计缺陷（root_cause=design_defect） | `design`（resume + design-gate HARD STOP） |
| verify→develop STC 修复回路达 3 轮未收敛 | 停下升级给用户 |
| 部署失败 | 阻断，报告失败原因给用户 |

> **resume develop 的基线纪律**：每次失败证据 resume 前，leader 先执行 `change_context.py begin-attempt`（kind = test-fix / review-fix / stc-fix 对应上表回退原因；design_defect 回退 ub-design 重新通过 design-gate 后的新实现轮用 re-develop）登记新 attempt_start_commit；`change_base_commit` 读取 workspace `change-context.json` 已冻结值**沿用，不得重冻结**——重新冻结会把首次实现排除在 patch 系列外，远程基线树将无法完整 apply（verify-series 会拦截）。

## 退出前知识收尾（finally，所有终态）

知识结晶不只在成功链 closeout 执行。**leader 在任何退出路径停止前必须执行知识收尾**：

| 退出路径 | --status |
|---|---|
| 成功链（主干 + closeout 完成） | completed（closeout 步骤 3 正常执行） |
| 阻断类（pre-review 阻断 / compile 达 max-retries / review 轮次耗尽 / verify 回路耗尽 / 部署失败） | blocked 或 failed |
| 用户取消 / 中止 | aborted |
| explore 结束（产物为 exploration_notes.md） | completed |

```bash
# 第一步：结晶（所有终态必做）
python -B skills/ub-workflow/scripts/knowledge_finalize.py \
  --workspace ub-workspace/changes/<change-id> \
  --module <module> --change-id <change-id> --status <completed|blocked|aborted|failed>
# 第二步：注册（结晶成功后必做——失败终态同样注册，与 closeout-protocol.md 步骤 3 同命令；
# 晋升与否由确定性晋升门禁按数据决定（只统计 completed 观察），不因终态失败而省略注册）
python -B skills/ub-workflow/scripts/knowledge_registry.py ingest \
  --project-root . \
  --workspace ub-workspace/changes/<change-id> \
  --module <module> --change-id <change-id>
```

- 任一步失败不掩盖原阻断原因：一并报告用户（阻断消息或 workflow_report.md 中注明 `knowledge_finalize=failed` / `knowledge_registry=failed`）
- 结晶失败时跳过注册（没有 episode 可注册）；注册失败时 episode/candidates 已落盘，仅缺 registry-receipt.json
- **阻断后续跑同一 change-id 的知识语义**：非成功终态（blocked/failed/aborted）的注册在续跑后由新终态的注册**取代**（supersede）——续跑的事件流是原流的超集（events.ndjson 跨续跑追加），无信息丢失；新注册记录终态与 episode_id，旧观察记录被替换。**completed 终态的注册永不取代**（成功交付的知识是持久事实，不同 episode 试图替换同一 change-id 会被拒绝——防篡改）。
- 失败/中止不归档 delta spec（未实现行为不合并），只结晶事件流
- 成功交付归档（delta 合并、交付报告）仍仅在 closeout 执行；本节只覆盖"所有退出均做的知识 finalize"
