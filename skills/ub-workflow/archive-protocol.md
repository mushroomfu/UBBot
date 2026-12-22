# Archive Protocol

> 共享层：归档 delta spec → behavior spec 的协议。`archive_spec.py` 的语义规范文档。
> closeout.archive 子步骤注入本文件。

## Applies-To
- 阶段：closeout.archive
- 适用：所有 UB 模块（行为规格可选声明 behavior_root）

## 触发条件

archive 只在以下条件**全部满足**时执行：
1. compile-pass 通过（编译成功 + patch validate 通过）
2. review-gate 通过（review-fix 闭环收敛）
3. stc-pass 通过（全部 required STC 用例通过）
4. change workspace 中存在 `delta/` 目录

## 合并策略（按 Requirement ID 判定）

所有判定以 **pre-archive 基线**（归档前磁盘现状）为基准，先完整计划、后统一写入：

| Delta 操作 | 基线状态 | 行为 |
|-----------|-----------|------|
| `ADDED` | 文件与 Requirement 均不存在 | 计划新增；同域多条 ADDED 在内存合并后**一次落盘**（文件不存在则创建） |
| `ADDED` | Requirement 已存在，内容一致 | **no-op**（可验证重放，报告记录 `no-op`） |
| `ADDED` | Requirement 已存在，内容不同 | **CONFLICT** — 写 CONFLICT 标记，需人工裁决；零正式修改 |
| `MODIFIED` | Requirement 存在，内容一致 | **no-op**（重放） |
| `MODIFIED` | Requirement 存在，内容不同 | 逐 Requirement 替换：保留未变更条款，只更新目标条款 |
| `MODIFIED` | 基线缺失 | **ERROR** — 禁止静默降级为 ADDED；确需新增请显式写 `ADDED` |
| `REMOVED` | Requirement 存在 | 逐 Requirement 删除；域内全部删除后重命名 `spec.md.archived-YYYY-MM-DD` |
| `REMOVED` | 基线缺失，且历史事务记录中已提交过同 id 操作 | **no-op**（重放） |
| `REMOVED` | 基线缺失，且无已提交历史 | **ERROR** |
| `IMPLEMENTATION-ONLY` | — | 跳过（无行为变更） |

补充规则：
- **未知 delta 操作**（如 `MODIFED` 拼写错误）是解析错误，不再静默跳过；
  "非空但零有效操作区段"的 delta 同样报错。
- 同一轮归档中两个操作触碰**同一 Requirement**（含跨 delta 文件）→ ERROR，不做部分合并。

## dry-run 与真实归档共用同一 planner

- `--dry-run` 与真实归档走**完全相同的计划代码路径**：冲突/错误预测与真实执行一致。
- `--dry-run` 不写任何正式 spec，只把计划 receipt 写入 `<workspace>/.archive/plan-*.json`
  （含每条计划写入的完整指纹：目标、动作、旧内容摘要、待写入正文摘要与改名目标）。
- `--plan-file <receipt>`：真实提交前校验 receipt 完整指纹（target/action/old_sha256/
  new_sha256/rename_to）；目标在 dry-run 之后被其他运行修改，**或 delta 被改动导致计划
  写入的正文/改名目标与 receipt 不符**（同目标同动作的旧回执绝不放行不同归档内容）→
  **拒绝过期计划**（exit 1），零写入。
- 退出码：`0` 成功（或 dry-run 计划干净）；`1` 解析/计划/写入错误；`2` CONFLICT 待人工裁决。

## plan-then-commit 与事务回滚

- **完整计划无冲突后再写正式目标**：任何一项 CONFLICT/ERROR → 不产生任何部分正式修改。
- 写入前备份原文件为 `spec.md.bak-YYYY-MM-DD`（rewrite/rename 均备份）。
- **恢复记录先于正式写入落盘**：每条写入按 `备份物理落盘 → state=applying+backup 路径
  持久化 → 正式修改 → state=applied 持久化` 推进；进程在任意时点被中断（kill/断电/崩溃），
  事务记录中都已具备完整恢复信息。
- 每次提交写事务记录 `<workspace>/.archive/tx-*.json`：
  操作条目 + 每条写入的 `target/action/backup/old_sha256/new_sha256/state`。
- 提交中任何写入失败（含提交时点发现目标被并发修改）→ **自动按反序回滚**已进入执行的写入
  （`applying` 与 `applied` 均参与；create→删除、rewrite→从备份恢复、rename→改回），
  事务标记 `rolled-back`。
- 回滚**严格校验还原结果**：目标必须回到记录的原始摘要（rename 目标必须消失）；备份缺失、
  备份内容与原始摘要不符或校验失败 → 该写入与事务置为 `rollback-failed` 并以非零码退出，
  **绝不虚报 rolled-back**；状态保留可重试。
- 回滚前核对目标**当前摘要**：目标若已被后续事务或外部编辑修改（不再等于本事务的写入
  结果摘要），拒绝删除/用旧备份覆盖，事务置 `rollback-failed` 并非零码退出——
  `--rollback-tx` 绝不销毁后续事务的数据。
- 中断恢复 / 手工回滚：`archive_spec.py --rollback-tx <tx.json>` 按事务记录反向恢复，
  识别 `applied`、`applying`（中断）与 `rollback-failed`（重试）条目。
- 重复执行同一 delta：内容一致的 ADDED/MODIFIED 与已提交历史中的 REMOVED 均为
  **可验证 no-op**（正式 spec 摘要不变，报告记录 `no-op`）。

## 冲突解决

当 ADDED 遇到内容不同的已存在 Requirement：
1. `archive_spec.py` 写 `spec.md.CONFLICT-<date>-<slug>` 到同目录（正式 spec 不被修改）
2. 人工选择：合并 / 拒绝 / 替换（标记文件内含三种决议的操作步骤）
3. 删除冲突标记、修正 delta 后重跑 archive（可先 `--dry-run` 验证预测）

## 产物

- `archive_report.md`（默认 `<workspace>/archive_report.md`，`--report-out` 可改）：
  记录所有操作条目、no-op 重放、冲突和错误。
- `<workspace>/.archive/tx-*.json`：提交事务记录（回滚与重放判定依据）。
- `<workspace>/.archive/plan-*.json`：dry-run 计划 receipt。

## Pitfalls

- 在 closeout 之前直接编辑 behavior spec → 跳过 delta reconcile；且目标摘要或 delta
  内容变化（待写入正文指纹不符）都会让既有 dry-run 计划在提交时被当作过期计划拒绝。
- 冲突标记不处理 → 每次重跑都会因 CONFLICT 拒绝写入（幂等，但阻塞归档闭环）。
- IMPLEMENTATION-ONLY 当 ADDED 用 → delta 表格无变更，但 behavior 会缺失。
- 用 `MODIFIED` 表达新增 → 直接 ERROR；新增必须显式 `ADDED`（禁止静默降级）。
- 忽略 `rolled-back` 事务记录直接重跑 → 应先确认回滚后基线，再 `--dry-run` 重新计划。
