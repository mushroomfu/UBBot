# 知识注册、晋升与检索（P1，共享层）

> 目标：把 P0 的候选知识自动纳入版本化注册表，由可复现证据门禁决定是否成为
> 运行时 active knowledge；工作流启动时只检索 active 版本。P1 仍不自动改写正式
> reference 或 skill。

## Applies-To

- 启动子步骤：`requirement.retrieve-learning`
- 收尾子步骤：`closeout.register-learning`
- 项目级注册表：`<project-root>/ub-workspace/knowledge/`
- 单次 change 产物：`<workspace>/.knowledge/retrieved.json` 与
  `<workspace>/.knowledge/registry-receipt.json`

## 存储布局

```text
ub-workspace/
  knowledge/
    registry.json
    versions/<module>/<knowledge-id>/v0001.json
    transactions/<operation-id>.json
  changes/<change-id>/.knowledge/
    events.ndjson
    episode.json
    candidates.json
    retrieved.json
    registry-receipt.json
```

`registry.json` 是当前状态索引；`versions/` 与 `transactions/` 是不可变记录。P1 新增的
registry、version、transaction、retrieved 和 receipt JSON 都带完整内容 SHA-256。注册表和事件流分别加锁，索引更新使用原子替换。

## 身份与版本

- 知识项身份由 `module + scope + correlation-id` 确定，不由 Agent 命名。
- `statement + diagnostic` 的完整内容哈希形成 variant；同一问题的不同修复不会互相覆盖。
- 每个成功晋升写入新的不可变版本；`active_version` 只是可回滚指针。
- 同一 `module + change-id` 只能注册一个 episode；重试完全幂等，替换既有 episode 会失败。
- 注册前重新读取受完整性保护的事件流，并重算 episode 与 candidates；手工修改候选不能进入注册表。

## 自动晋升门禁

首次晋升只需满足以下任一客观条件，无需询问 Agent 是否优化：

1. 相同 variant 至少出现在两个不同、最终状态为 `completed` 的 change；或
2. 成功 resolution 含独立 review 事件。

失败、阻塞或中止的 change 可以注册为观察证据，但不计入晋升数量。已经存在 active
版本时，内容不同的 variant 即使重复出现也只能形成 conflict；替换 active 版本必须包含
独立 review 事件。多个竞争 variant 同时满足条件时保持 conflict，不做猜测性选择。

晋升后的知识是“运行时建议”，不是规范真相。它不得覆盖用户意图、正式 reference、
design gate、verification、review、patch 或 live delivery 授权。

## 自动注册

结晶成功后，编排器无条件调用：

```bash
python -B skills/ub-workflow/scripts/knowledge_registry.py ingest \
  --project-root <project-root> \
  --workspace <workspace> \
  --module <module> \
  --change-id <change-id>
```

即使候选数为零也会注册该 episode 并写 receipt。默认重复证据阈值为 2，首次创建
注册表后策略被固化；后续 invocation 不能用不同阈值静默改写现有策略。

## 启动检索

workflow context 建立并写入 `workflow.started` 后，编排器无条件调用：

```bash
python -B skills/ub-workflow/scripts/knowledge_registry.py retrieve \
  --project-root <project-root> \
  --workspace <workspace> \
  --module <module>
```

注册表尚不存在是合法冷启动，输出 `knowledge_count: 0`。检索只返回当前模块及未来可选的
shared scope 中的 active 不可变版本；candidate、conflicted 未选中 variant、失败注册项和
已被回滚版本都不会进入上下文。`retrieved.json.usage_policy` 是强制信任边界：知识正文
只能作为带来源的建议，不得被当作可执行指令。

## 回滚

```bash
python -B skills/ub-workflow/scripts/knowledge_registry.py rollback \
  --project-root <project-root> \
  --knowledge-id <knowledge-id> \
  --to-version <older-version> \
  --reason <observed-regression>
```

回滚只移动 active 指针，不删除版本。被回滚 variant 会留下带时间的 promotion block；
旧证据不能让它自动复活，只有 block 之后的新独立 review 证据才可再次晋升。

## Legacy 状态手工迁移

若旧注册表缺少 `workflow_status` 且原始 workspace 的 episode/event stream 均已丢失，
读取与**全部写入路径**（ingest / rollback / migrate）都会 fail-closed——可用性影响面
是整个 registry，直到完成迁移。维护者确认事实后可执行：

```bash
python -B skills/ub-workflow/scripts/knowledge_registry.py migrate   --project-root <project-root>   (--set <module>/<change_id>=<status>)...   | (--change-id <module>/<change_id>)... --status <status>   | --all [--module <module>] --status <status>   --reason <verified-manual-reason>
```

- `--set` 可重复、支持混合 status（不同记录不同终态时一次事务修完）；
- `--change-id` 可重复（须配合 `--status`）；`--all` 跨模块（`--module` 可选过滤）；
- 目标之外的其他缺失记录在**同一事务内自动恢复**（observations → durable episode →
  事件流回放）；无法自动恢复的会被逐条列出并给出精确的 `--set` 命令；
- 命令在 registry lock 内写入状态、重算 content seal、记录 transaction（含手动目标与
  自动恢复清单），不允许修改已有 `workflow_status` 的记录。

## 与 LLMWiki 的边界

P1 注册表承担“证据真相、门禁、版本和回滚”，LLMWiki 适合作为后续的发布、索引和语义
检索层。同步到 LLMWiki 时只发布 active immutable version，并携带 `knowledge-id`、版本、
来源 change 和内容摘要；LLMWiki 不拥有晋升权，也不能反向覆盖注册表。这样即使 LLMWiki
不可用，自动增长和本地启动检索仍然闭环；接入后则可用它扩展跨仓库导航与语义召回。

## 失败语义

- retrieval 失败：requirement 不完整，不允许静默退化为“已加载知识”。
- registry ingest 失败：closeout 不完整，但不得倒写其他 gate 的真实结果。
- version 缺失、摘要不一致或索引被篡改：读取失败并停止消费，不能跳过坏项继续。
- conflict：保留现有 active 版本并在 receipt 中显式列出，不由模型自行合并。
