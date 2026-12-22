# 自动知识生命周期（跨模块共享）

> 目标：把工作流中已经发生的事实自动沉淀为可追溯 episode 和候选知识，
> 不再让 Agent 判断“这次是否值得优化”。任何阶段都不自动修改正式 reference。

## Applies-To

- 阶段：所有主干阶段及 closeout
- 适用：统一工作流和带有 workflow context 的公共阶段 skill
- 运行时目录：`<workspace>/.knowledge/`

## 不可变规则

1. 调用方一旦提供已确认的 `workspace`、`module`、`change-id`，事件捕获即为默认动作，不询问用户是否学习或优化。
2. 只记录已观察事实。根因、修复和验证没有证据时留空，不由模型补全。
3. `events.ndjson` 只追加；事件必须通过 schema、隐私过滤、内容完整性和 artifact SHA-256 校验。
4. 工作流无论 `completed`、`blocked`、`aborted` 还是 `failed`，都必须执行结晶。
5. `candidates.json` 不是正式知识库；P1 只允许把满足门禁的候选注册为运行时 active version，禁止自动改写 `references/<module>/` 或公共 skill。**同一 change 的非成功终态注册（blocked/failed/aborted）在续跑产生新终态后由新注册取代（supersede）；completed 注册永不取代。**
6. 知识产物不能替代 design、verification、review、patch 或 live delivery 证据，也不能改变这些 gate 的真实结果。

## 产物

| 路径 | 语义 |
|---|---|
| `.knowledge/events.ndjson` | schema v1 的追加式事实事件流 |
| `.knowledge/episode.json` | 单次 change 的阶段、失败、artifact 和来源事件汇总 |
| `.knowledge/candidates.json` | 仅含满足证据门槛的候选知识；允许 `candidate_count: 0` |
| `.knowledge/retrieved.json` | 启动时从项目注册表读取的 active runtime knowledge；允许为空 |
| `.knowledge/registry-receipt.json` | 本次 episode 注册、晋升和冲突结果 |

## 自动触发点

| 触发点 | 责任方 | 最小事件 |
|---|---|---|
| workflow context 建立后 | `ub-leader` | `workflow.started / started` |
| workflow start 已落盘后 | `knowledge_registry.py retrieve` | 只读取 active immutable version |
| 被尝试阶段结束 | 执行该阶段的公共 skill | 一个终态事件：`completed`、`passed`、`failed`、`blocked` 或 `skipped` |
| review 阶段结束（设计内例外） | `ub-leader`（ub-review 为 edit: deny + bash: deny，无法自行执行脚本） | 依 reviewer 返回的 `knowledge_event` 载荷调 `knowledge_capture.py` 代写 review 终态事件，绑定 leader 依 `report_body` 持久化的 `module_review_report.md` |
| 阶段未能自行落事件 | `ub-leader` | 同一阶段的 fallback 观察事件 |
| 工作流退出前 | `knowledge_finalize.py`（由编排器必调） | 自动追加 workflow 终态事件，然后执行结晶 |
| 结晶成功后（所有终态：completed / blocked / aborted / failed） | `knowledge_registry.py ingest`（由编排器调用） | 注册 episode 并执行确定性晋升门禁 |

同一故障的失败、修复和验证事件必须使用相同 `correlation-id`。重试使用
`attempt` 区分；重复执行同一逻辑事件会按 `event_id` 去重。

## 捕获命令

```bash
python3 skills/ub-workflow/scripts/knowledge_capture.py \
  --workspace <workspace> \
  --module <module> \
  --change-id <change-id> \
  --phase <phase> \
  --skill <skill> \
  --event-type <event-type> \
  --outcome <outcome> \
  --summary <observed-summary> \
  [--attempt <n>] \
  [--correlation-id <id>] \
  [--artifact <workspace-relative-path>] ... \
  [--file <path>] ... [--symbol <symbol>] ... \
  [--error-signature <stable-signature>] \
  [--symptom <observed-symptom>] \
  [--root-cause <verified-root-cause>] \
  [--fix <applied-fix>] \
  [--verification <verification-evidence>]
```

不得把 token、密码、私钥或 `<private>...</private>` 内容写入参数。适配器会做
二次脱敏，但调用方仍须最小化记录内容。`--artifact` 必须位于 workspace 内且真实存在。

## 结晶命令

closeout 使用 finally 语义执行一次（成功链）；阻断/失败/中止/探索结束路径由 leader 在退出前以对应 --status 调用（见 workflow-gates.md「退出前知识收尾」，其第二步的 ingest 即本节注册命令）。结晶器会先验证 `workflow.started`，再自动追加与 `--status` 一致的 workflow 终态事件：
执行顺序固定为 delivery report 草稿 → archive → 结晶（含 workflow 终态捕获）→ 注册候选 →
以 knowledge 状态更新最终 `workflow_report.md`。这样 episode 能覆盖 archive 结果，最终报告也能索引注册结果。

```bash
python3 skills/ub-workflow/scripts/knowledge_finalize.py \
  --workspace <workspace> \
  --module <module> \
  --change-id <change-id> \
  --status completed|blocked|aborted|failed
```

结晶器不调用 LLM。只有同时满足以下条件时才生成候选：

- 同一 correlation 中存在失败，并且最后一次失败之后有成功终态；
- symptom、root cause、fix、verification 四项都来自事件事实；
- 成功终态事件至少绑定一个已计算 SHA-256 的 artifact。

不满足门槛时仍生成 episode 和空候选列表；这不是错误。

## 失败语义

- 捕获失败：重试同一事件；持久失败时标记 `knowledge_capture=failed`。
- 结晶失败或事件流缺失：标记 `knowledge_finalize=failed`，收尾不完整（并跳过注册）。
- 知识链路失败不得把已通过的测试改写为失败，也不得把失败测试改写为通过；
- 检索失败：requirement 不完整；注册失败（所有终态路径）：收尾不完整。两者都不得伪装成空结果。
  它只阻断“完整收尾”声明。
- `workflow_report.md` 必须列出五项知识产物、候选数量、注册与晋升结果。

## 候选晋升边界

P1 的项目级注册、确定性晋升、冲突处理、版本回滚和启动检索见
`skills/ub-workflow/knowledge-promotion.md`。只有 active immutable version 可进入运行时上下文；正式 reference
仍需独立治理流程，不能由 registry 或 LLMWiki 反向自动覆盖。
