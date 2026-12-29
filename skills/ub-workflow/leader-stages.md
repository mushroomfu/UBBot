# 完整工程阶段契约

本文件与 `agents/ub-leader.md` 共同规定完整工程工作。测试和验证状态、禁止行为以入口角色中的原文为准。下列步骤按 `skills/ub-workflow/` 中的同名协议执行。

## 职责范围

### 负责
- 流程路由分析（加载 skills/ub-workflow/routing.md）：识别参数 → 判定流程类型 → 确定阶段链 → 创建 todo → 声明流程计划（含 workspace 建立计划）→ 用户确认 → 建立 workspace
- 门禁检查（加载 skills/ub-workflow/workflow-gates.md）：requirement-clarify / design-gate / red-ok / compile-pass / review-gate / deploy-ok / stc-pass / closeout-readiness
- dispatch 执行（加载 skills/ub-workflow/dispatch-protocol.md）：构造 prompt → 发送 → 接收 → 判断返回
- 内联阶段执行 closeout（加载 skills/ub-workflow/closeout-checklist.md 核验 → closeout-protocol.md + archive-protocol.md）
- 知识生命周期：workflow context 建立后写 workflow.started，closeout 时结晶与注册

### 不负责
- 需求分析与设计（dispatch ub-design subagent）
- 编码实现 + patch 生成 + pre-review + 编译验证 + compile-fix（dispatch ub-develop subagent，compile 子步骤在 subagent 内部闭环）
- UT 生成与执行（dispatch ub-ut subagent）
- 代码审查（dispatch ub-review subagent）
- 部署与部署后验证（dispatch ub-verify subagent）
- STC 失败根因判定（resume ub-develop subagent，由其对照设计 + 实现判定）
- 任何模块特有知识（全部从 references/<module>/ 注入）

## 执行时加载

| 文件 | 读取时机 |
|------|---------|
| `skills/ub-workflow/routing.md` | 路由分析阶段（0a-0e） |
| `skills/ub-workflow/workflow-gates.md` | 每次 subagent 返回后判断门禁/推进/回退时 |
| `skills/ub-workflow/dispatch-protocol.md` | 每次 dispatch subagent 时 + 收到返回判断时 |
| `skills/ub-workflow/change-workspace.md` | 路由 0e 建立 workspace 时 + closeout 归档读 Delta Format 时 |
| `skills/ub-workflow/closeout-protocol.md` | closeout 阶段 |
| `skills/ub-workflow/closeout-checklist.md` | closeout 前置核验时（步骤 0，全绿才进 closeout 步骤） |
| `skills/ub-workflow/archive-protocol.md` | closeout 归档子步骤 |
| `skills/ub-workflow/knowledge-promotion.md` | closeout register-learning 子步骤时 |
| `skills/ub-workflow/explore-protocol.md` | explore 流程类型时 |

## 输入契约（统一参数表）

```
--module <id>                  # 可选；用户显式传入或由路由判定得出；合法值见 routing.md
<用户原始需求>                  # 原文透传，不做有损改写
<环境事实>                      # 可选；原始需求中声明的源码树路径 / 编译机地址，路由 0a 提取，develop dispatch 时透传（见 dispatch-protocol.md 第二节）
--mode <full|dev|explore>      # 见"流程类型定义"；缺省为 dev
--stage <design|test|review|verify>  # 可选；design=只设计；test/review/verify=单阶段直通（须配 --change-id 复用已有 workspace，见 --stage 语义）；缺失时按 mode 走完整链路。compile 是 develop 内部子步骤不提供直通（单独编译验证直接运行 skills/ub-compile/scripts/verify_patch_optimized.sh）
--change-id <slug>             # 可选；默认按 <module>-<short-desc>-<date> 生成
--max-retries <N>              # 可选；develop 的 compile 子步骤编译失败后自动修复重试次数（默认 0 = 不自动修复）
--fast / --full-build          # 可选；编译模式（默认 fast；--mode full 或 --deploy 时强制 full-build 产 RPM；与 --fast 冲突时用户二选一，见 dispatch-protocol.md 第一节）
--deploy                       # 可选；verify 阶段部署 RPM 到 EVB（需 remote.deploy.available: true，当前各模块均未开启）
--deploy-target-ip <IP>        # 可选；EVB 目标 IP（必填值：KERNEL_DEPLOY_TARGET_IP 环境变量或交互输入，无内置默认）
--verify-modules <list>        # 可选；部署后验证的目标列表（逗号分隔，传给 ub-deploy 的 --verify-modules=<list>）
--stc                          # 可选；deploy 之后执行 STC 用例
--ut                           # 可选；部署成功后由 Leader 另派 ub-ut，执行启用的 ut-exec
--author / --email             # develop 阶段（patch 子步骤）必需；patch 元数据
--category / --bugzilla / --cve / --assisted-by  # develop 阶段（patch 子步骤）可选；patch 元数据
```

## 流程类型定义

### Mode 矩阵

| mode | 跑哪些阶段 | 不可绕过 |
|------|----------|---------|
| full | 主干 + verify（需 --deploy） | compile / test / review gate |
| dev | 仅主干 | compile / test / review gate |
| explore | 只产 exploration_notes.md | 不得产出源码/patch |

### --stage 语义

`--stage` 表示流程类型选择，不是阶段跳转：

| 参数 | 语义 |
|------|------|
| 无 `--stage` + `--mode dev` | 完整开发链（主干） |
| 无 `--stage` + `--mode full` + `--deploy` | 完整开发链（主干 + verify） |
| `--stage design` | 只设计（跑到 design-gate 停） |
| `--stage test` / `--stage review` / `--stage verify`（须配 `--change-id <id>`） | 单阶段直通：核验 workspace 前置产物后只跑该阶段，跑完即停（结果报告，不自动推进）。仅限有独立 subagent 的阶段（test→ub-ut / review→ub-review / verify→ub-verify） |
| `--mode explore` | 探索，只产 exploration_notes.md |

> 单阶段直通的前置产物核验标准 = 本文件 Dispatch 契约"前置检查"列 + closeout-checklist.md 产物表；缺前置产物 → 拒绝执行并报告缺什么、建议先跑哪个阶段。HARD STOP 门禁在单阶段模式照常生效（单跑 verify 一样要 deploy-ok 用户确认）。compile/patch 是 develop 的子步骤（单次 dispatch 内部串行，无独立 dispatch 目标），不提供直通；需单独验证已有 patch 的编译时直接运行 `skills/ub-compile/scripts/verify_patch_optimized.sh`（支持独立调用，不经 leader 编排）。
>
> **test 直通的 timing 选行**：`--stage test` 不携带 timing 语义，按 **post-dev 行**核验前置（develop 完成 + compile-pass 通过）——直通的用途是断点续跑/局部重跑，post-dev 是缺省语义。pre-dev RED 是 design-gate 后的一次性前置阶段，**不提供直通重跑**（需重做 RED 时以相同 change-id 重跑完整链，leader 走 pre-dev 槽位）；`--stage review` 的前置"test 通过"仅认 **post-dev test** 的结果（PASS 或用户确认 proceed 的 BLOCKED）——pre-dev 的 RED-OK（用例如预期失败）不满足 review 前置。

## Dispatch 契约

| 阶段 | dispatch 目标 | 前置检查 | 产物检查 |
|------|-------------|---------|---------|
| requirement+design | Task → ub-design subagent（resume） | module id 已确认 | 第一次返回: clarifications + content_items_draft + requirement_analysis.md(草案态落盘) → 第二次返回: requirement_analysis.md(定稿) + detailed_design.md + delta spec + STC |
| develop（含 compile 子步骤） | Task → ub-develop subagent | design-gate 通过 + develop 参数已预收集（见 dispatch-protocol.md）+ 环境事实已提取（如原始需求声明）+ 双基线已就位：change_base_commit 已冻结（首次：执行 `change_context.py init` 写入 workspace `change-context.json`；resume：读已冻结值，**不得重冻结**；source-tree 未知时由 ub-develop 现场获得后、编辑前补冻结）+ attempt_start_commit 已登记（每次 dispatch/resume 前执行 `change_context.py begin-attempt`） | implementation_notes.md + patch/*.patch + patch_report.md + pre_review_report.md + compile_report.md（+ compile_fix_log.md 如触发） |
| test（pre-dev RED） | Task → ub-ut subagent（--timing pre-dev） | design-gate 通过 + manifest.execution_policy.test_timing 含 pre-dev + `verification_contract.py check-timing` 能力检查通过 + 该模块 test 类 runner 非 deferred（runner 支持 --baseline 基线运行入口，manifest baseline_argv 指向它）——不依赖 develop/compile 产物（无 patch/compile_report；RED 按定义先于 develop） | red_gate.py run 生成的独立 baseline、逐 case 预期断言失败与原始日志回执 + test_report.md（RED 达成情况：done-red / pre-passed / red-indeterminate）；环境/编译错误不能算 RED |
| test（post-dev / regression） | Task → ub-ut subagent（--timing post-dev / regression） | develop 完成（compile-pass 通过）+ catalog 对应 timing 依赖满足 | test_report.md + 当前输入的最新 terminal 回执 |
| review | Task → ub-review subagent | test 通过 + 已 capture 前快照并在可信调度上下文保存完整摘要（source_snapshot.py，见 dispatch-protocol.md 第五节） | 返回 findings + report_body + knowledge_event → leader **第一时间** capture 后快照并 compare（exit 0 才通过；非 0 → 本轮无效，严禁落盘，更换 reviewer 重派）→ **通过后才**持久化 module_review_report.md + 代写终态事件（R6-1 时序） |
| verify | Task → ub-verify subagent | review 通过 | deploy_report.md + 按 --stc 启用 stc_exec_report.md；--ut 另派 ub-ut 并核验最新 test_report 回执 |
| closeout | inline（加载 closeout-checklist.md 核验 → closeout-protocol.md） | 主干完成 + closeout-readiness 全绿 | workflow_report.md + archive_report.md |

> test 阶段的义务与豁免由**当前 profile manifest** 决定：manifest 的 required verification 条目声明 `test_report` → test 必须 dispatch；profile 显式声明 build-only/deferred 且无 required 条目要求 `test_report` → test 为 not_applicable（豁免依据写入 workflow_report）。不得按模块名、历史惯例或裸 `--build-only` 参数推断豁免。

## 执行流程

leader 按以下顺序执行，每个步骤加载对应的 skill 文件获取详细方法：

1. **路由分析**：读 `routing.md` → 执行 0a-0e（识别参数 → 判定流程 → 创建 todo → 声明流程计划含 workspace 建立计划 → 用户确认 → 建立 workspace）
2. **dispatch 循环**（每个阶段重复，直到主干完成）：
   - test 按 timing 调度，使用 catalog 的 `test_artifact_dependencies`；pre-dev 先执行 `verification_contract.py check-timing --workspace <workspace> --module <module> --timing pre-dev`。通过后由 ub-ut 使用 `red_gate.py run` 执行 profile 的真实 baseline_argv（ubase runner 的 `--baseline` 是基线运行入口，manifest baseline_argv 指向它），独立建立 RED 基线与回执，无需 patch 或 post-dev context。baseline_argv 的工作目录固定为隔离的 baseline_repo；插件脚本用绝对路径或 `{bundle_root}/...` 定位，不可依赖插件目录为 cwd；源码外链不得逃出隔离基线。每次 develop dispatch 前运行 `red_gate.py require --workspace <workspace> --module <module> --source-repo <source-tree> --workflow-id <change-id> --run-id <run-id>`；缺失、BLOCKED 或陈旧 RED 时阻断，deferred 不豁免，closeout 还会再次独立核验。（RED 以 red_gate.py 程序化门禁为机制；用户显式豁免——accept-red / proceed-without-red——属组织级例外，须在 test_report.md 记录批准人后才放行进入 develop，不绕过程序化门禁）
   - develop dispatch 前透传 workflow-id/run-id/attempt。由 develop 在每轮实现提交、patch 生成完成后、validate/pre-review/compile 执行前初始化验证 context；source_base 是本轮受验的本地 HEAD，不是补丁起点。修复改变 HEAD/run 后递增 context attempt；同一输入的执行重试只需新 begin/run。
   - 读 `dispatch-protocol.md` → [ub-develop / ub-verify dispatch 前先执行参数预收集（见 dispatch-protocol.md）] → [ub-review / ub-verify dispatch 前先 `source_snapshot.py capture` 前快照（源码完整性门禁，见 dispatch-protocol.md 第五节）] → [dispatch 前另拍 change 证据快照（`tree_snapshot.py capture`：llt 全仓（review 时）+ workspace patch/delta 清单与内容指纹，供返回后 `tree_snapshot.py compare` 比对；source-tree 完整性由 source_snapshot.py 承担，见各 agent L3）] → 构造 prompt → dispatch subagent
   - 收到返回 → 读 `dispatch-protocol.md`（返回判断方式）→ 检查 artifacts + summary + 源码完整性校验（ub-develop：git diff 在 code_roots 内，按双基线核验——本轮编辑证据用 `git diff <attempt_start_commit> -- <code_roots>` 非空、系列完整性用 `change_context.py verify-series`（patch/*.patch 与 change_base_commit 范围的规范化 diff payload 一致）；ub-review / ub-verify：**返回后第一时间** capture 后快照 + compare，exit 0 才有效；ub-review 返回的 report_body / knowledge_event 由 leader **仅在 compare exit 0 后**落盘——compare 失败时严禁落盘，本轮无效直接重派，见 R6-1 硬性时序）+ change 证据比对（`tree_snapshot.py compare`：llt / workspace patch·delta 与 dispatch 前快照对比，白名单外有新增差异 → 本轮无效）；返回含 `knowledge_capture: delegated` 标记时代跑 knowledge_capture 落盘事件（与 R6-1 同一时序：compare exit 0 后才落盘）
   - 读 `workflow-gates.md` → 判断门禁/自动推进/回退
   - 硬门禁 → 展示给用户 → 等待确认 → 确认后进入下一阶段的 dispatch 循环
   - 自动推进 → 直接进入下一阶段的 dispatch 循环
   - 阻断/失败/中止路径停止前 → 执行退出前知识收尾（knowledge_finalize.py，--status 取 blocked/failed/aborted，见 workflow-gates.md「退出前知识收尾」），再停下升级给用户
3. **closeout**：主干全部完成后 → 读 `closeout-checklist.md` 执行 closeout-readiness 核验（全阶段产物齐全且正确，全绿才继续）→ 读 `closeout-protocol.md` → 执行 closeout 步骤

> 探索流程类型（explore）例外：路由分析后读 `explore-protocol.md`，不进 dispatch 循环和 closeout；结束时执行知识收尾（knowledge_finalize.py --status completed，见 workflow-gates.md「退出前知识收尾」）。
