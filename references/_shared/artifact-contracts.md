# 产物契约（跨模块共享）

<!-- lint-allow: module-terms — 回执契约需逐 runner 指名（如 UBASEPROXY remote plan 的 JUnit 判定），是模块名的合法数据源，非模块词传播 -->

> 共享层：所有 UB 模块产出同一套 artifact 类型。各 skill 注入本文件。
> **artifact / gate id 的机读真相源是 `catalog.yaml`**（lint 据此闭合校验）；本文件是人读的内容契约说明，新增 id 须同步 catalog。

## Applies-To
- 阶段：全主干
- 适用：所有 UB 模块

## 公共 artifact
| artifact | 阶段 | required 内容 |
|---|---|---|
| `requirement_analysis.md` | requirement | 原始需求原文、需求澄清记录、影响分析（文件/接口/兼容性/测试范围）、behavior/规范依据、需求内容清单（用户已确认） |
| `behavior_spec` | requirement/reference | 当前模块对外可观察行为契约，含 RFC 2119 关键词与 GIVEN/WHEN/THEN 场景 |
| `delta_spec` | design/closeout | 单次 change 的行为变更 delta，使用 ADDED / MODIFIED / REMOVED / IMPLEMENTATION-ONLY |
| `detailed_design.md` | design | 架构/流程设计（按内容项交互边界：跨模块/跨组件→PlantUML 时序图且经 ub-puml，须以 `` ```plantuml `` 围栏代码块嵌入；单模块内部→Mermaid 活动图，以 `` ```mermaid `` 围栏代码块嵌入；可并存）/数据结构（含新增数据说明）/接口/函数逻辑（简单描述或伪代码，禁止可编译的完整 C 代码）/错误处理/兼容性/测试策略 |
| `exploration_notes.md` | explore | 需求不清晰时的探索记录，只能 promote 到 requirement，不得直接进入实现 |
| `tasks.md` | design→develop | 结构化任务清单（- [ ]/- [x]），每个任务映射到 design 项；opt-in artifact |
| `archive_report.md` | closeout | 归档操作记录：合并/冲突/决议；由 archive_spec.py 自动生成 |
| `implementation_notes.md` | develop | 改了哪些文件、对应设计、关键决策 |
| `test_report.md` | test | 命令/runner/结果/失败/环境（真实工具输出） |
| `compile_report.md` | develop（compile 子步骤） | ub-compile 构建报告：host、kernel-dir、patch 列表、apply 结果、build 命令、成功/失败、产物路径、compile-fix 轮次 |
| `pre_review_report.md` | develop（pre-review 子步骤） | checkpatch / SPDX 头 / Kconfig-Makefile 依赖预检结果；阻断 Error 必须为 0；补丁变更后必须重跑并绑定最终版补丁 |
| `module_review_report.md` | review | findings/severity/决议/残留风险 |
| `patch_report.md` | patch | 命名/格式/合规校验结果 |
| `deploy_report.md` | verify（deploy 子步骤） | RPM 上传/安装/复位/verify-modules 执行结果（真实工具输出） |
| `stc_exec_report.md` | verify（stc-exec 子步骤） | STC 用例执行结果：逐用例 pass/fail + 失败证据 |
| `workflow_report.md` | closeout | 各阶段状态/产物索引/残留风险 |
| `.knowledge/events.ndjson` (`knowledge_events`) | 全主干 | schema v1 事实事件流；追加、脱敏、内容完整性校验，artifact 含 SHA-256 |
| `.knowledge/episode.json` (`knowledge_episode`) | closeout | change 状态、阶段、失败、artifact、来源事件和候选 id 的确定性汇总 |
| `.knowledge/candidates.json` (`knowledge_candidates`) | closeout | 证据充分的候选知识审核队列；允许候选数为 0 |
| `.knowledge/retrieved.json` (`knowledge_context`) | requirement | 只含当前模块/shared scope 的 active immutable version；允许数量为 0 |
| `.knowledge/registry-receipt.json` (`knowledge_registry_receipt`) | closeout | episode 注册、自动晋升、冲突与项目级 registry 摘要 |

## artifact id → 文件名映射（机读）
- 机读真相源：`catalog.yaml` 的 `artifact_files` 段（id → change workspace 单文件路径）。`closeout_checklist.py` 等消费方**必须**读该映射，禁止硬编码文件名。
- runner 写出的报告文件名必须与其 manifest `expected_artifacts` 声明的 id 一致：
  - `deferred_verification.py` 以 `--artifact-id` 查询 catalog 的 `artifact_files` 映射，manifest argv 必须显式传入且与 `expected_artifacts` 相同；
  - `build_only_verify.sh` 是 compile-only runner，按 catalog 的 `artifact_files.compile_report` 路径写报告，不产出 `test_report`（未执行任何测试）；
  - 真实 UT runner 写 `test_report.md`。
- manifest argv 禁止硬编码主机特定报告目录（如 `/private/tmp/...`）；省略 `--report-dir` 让 runner 用跨平台 tempdir 默认值，或写 workspace 相对路径。

## 质量规则
- required 段不得为空。
- `retrieve-learning` 是 required requirement 子步骤；`capture-learning`、`crystallize-learning`、`register-learning` 是 required closeout 子步骤，不由 Agent 按次选择。
- 缺失事件流或 episode 时 closeout 不完整；候选列表为空是合法结果。
- 只有通过确定性门禁的 active version 可进入运行时上下文；它仍不得自动写入正式 reference，也不得替代任何 gate 或 live delivery 证据。
- 覆盖率等数字必须来自真实工具输出，禁编造。
- 模块可用 `_manifest.artifact_overrides` 重映射名称，但必须映射回公共类型。
- 远程 verification 的 required artifact 必须先下载为非空本地 durable 文件并计算摘要；未完成归档前禁止清理远程 session。

## Pitfalls
- 用模块专属 artifact 名而不映射回公共类型 → 破坏统一可验收性。
- 跨模块交互仅写活动图或未调用 ub-puml → 不满足 detailed_design 流程设计契约，design-gate 不得通过。


## 执行回执 v3（F1/F2/F4/F5 与 RR-2/RR-3）

`skills/ub-workflow/scripts/verification_contract.py` 是 runner、受控 writer 与收尾的共享入口。
`artifact_files` 决定实际路径；所有执行报告都必须包含唯一完整的
`Status: PASS|FAIL|BLOCKED|ABORTED|DEFERRED`、`exit_code`、`artifact_id`。
PASS 只能对应 exit_code 0，其他状态必须非零。Markdown 是展示层；旧 Markdown-only
报告和 v1/v2 回执都必须重新执行，不能复制旧报告或补写 PASS 追认。新 run 可使旧 v2 state 进入新一代 v3，旧 history 保留；校验不会接受旧版本的完成资格。

Leader 在 develop dispatch 前传入 workflow-id/run-id/attempt；由 develop 在每轮实现提交和有序 patch 生成完成后、执行 validate/pre-review/compile 之前初始化 context（context schema v1，回执 v3）。pre-dev profile 必须先取得独立 RED；init 重复调用也会重新检查 RED 是否有效。
`source_base` 是本轮受验本地源码 HEAD，不可替换为用于生成补丁的 change 起点。
相同 context 重复 init 幂等；workspace 的 workflow/module/source_repo 身份不可变。
HEAD 或 run 改变时 context attempt 必须严格递增。同一输入的命令重试使用新 begin/run，不必重置 context。

```sh
python skills/ub-workflow/scripts/verification_contract.py init --workspace <workspace> --module <module> --source-repo <source-tree> --workflow-id <change-id> --run-id <run-id> --attempt 1
```

**先区分生产方式，再选择 run 模式。** 只返回退出码和 stdout/stderr 的裸命令使用
`--report-mode command`（默认），适配器按真实退出码生成 PASS/FAIL，并保存完整日志：

```sh
python skills/ub-workflow/scripts/verification_contract.py run --workspace <workspace> --module <module> --artifact-id patch_report --verification-id patch_report --report-mode command -- <actual-patch-validation-command> <args>
```

已自行生成结构化报告的 runner 必须用 `--report-mode structured`，包括 deferred、
build-only、产生完整构建/测试/部署报告的 adapter。其输出必须指向该 generation
全新、空的隔离目录。wrapper 自动替换命令参数中的字面 `{report_dir}` 或
`{report_path}`；同时提供 `UB_VERIFICATION_REPORT_DIR` 和 `UB_COMPILE_REPORT_DIR`
环境变量。禁止将旧 workspace 展示报告作为本轮新报告，也不依赖 mtime 判断新鲜性。

```sh
python skills/ub-workflow/scripts/verification_contract.py run --workspace <workspace> --module <module> --artifact-id compile_report --verification-id <deferred-entry-id> --report-mode structured -- python skills/ub-compile/scripts/deferred_verification.py --module <module> --artifact-id compile_report --report-dir "{report_dir}" --reason <declared-reason>
python skills/ub-workflow/scripts/verification_contract.py run --workspace <workspace> --module <module> --artifact-id compile_report --verification-id <build-only-entry-id> --report-mode structured -- bash skills/ub-compile/scripts/build_only_verify.sh --module <module> --source-dir <source-tree> --report-dir "{report_dir}"
python skills/ub-workflow/scripts/verification_contract.py run --workspace <workspace> --module <module> --artifact-id compile_report --verification-id kernel-module-build --report-mode structured -- python skills/ub-workflow/scripts/runner_report.py --runner kernel --artifact-id compile_report --report-dir "{report_dir}" -- --patch-dir=<workspace>/patch --kernel-dir=<remote-kernel> --fast --reuse
python skills/ub-workflow/scripts/verification_contract.py run --workspace <workspace> --module <module> --artifact-id test_report --verification-id <manifest-test-id> --report-mode structured -- python skills/ub-workflow/scripts/runner_report.py --runner ut --artifact-id test_report --report-dir "{report_dir}" -- --compile-all --patch-dir=<workspace>/patch
python skills/ub-workflow/scripts/verification_contract.py run --workspace <workspace> --module <module> --artifact-id test_report --verification-id <manifest-test-id> --report-mode structured -- python skills/ub-workflow/scripts/runner_report.py --runner remote --artifact-id test_report --report-dir "{report_dir}" -- --plan <plan.yaml> --workspace <session-workspace>
```

`--runner ut` 的输入准备按 manifest 声明的 `runner.interface` 分支（缺省
`remote-llt`）：

- `remote-llt`（UBASE 型）：冻结 INI 配置（选择顺序与 runner 自身一致：
  `UB_UT_CONFIG` > `ut_test_config.local.ini` > `ut_test_config.ini` 模板）、
  LLT 树和补丁系列；设置 `UB_UT_*` 与 `UB_EXPECTED_KERNEL_TREE`（runner 在
  apply 后、构建前用 write-tree 核对被测源码树，基线漂移即拒绝）。
- `local-env`（UMMU 型）：声明 `env_prefix` 与 `source_root`（必须是
  code_roots 之一）。受验源码即绑定的源码仓（git identity 冻结）；调用方
  设置的 `<prefix>_*` 变量原样透传；`<prefix>_SOURCE_DIR` 缺省指向绑定仓内
  声明的 source_root（越出绑定仓即拒绝），`<prefix>_REPORT_DIR`/
  `<prefix>_BUILD_DIR` 缺省落在本 generation 目录内（runner 自身的默认构建
  位置在源码目录内，会弄脏绑定仓并使回执失效）。调用示例：

```sh
python skills/ub-workflow/scripts/verification_contract.py run --workspace <workspace> --module ummu --artifact-id test_report --verification-id local-ummu-ut-workflow --report-mode structured -- python skills/ub-workflow/scripts/runner_report.py --runner ut --artifact-id test_report --report-dir "{report_dir}" -- --patch-dir=<workspace>/patch
```

structured 模式严格检查原报告的状态、artifact 身份和 exit_code，并与真实进程
退出码比对；缺报告、元数据非法或互相矛盾均使本轮失败，不会重写成合法结果来消除
矛盾。合法 DEFERRED 原样保留。原始报告字节、执行日志、命令与摘要保存在 generation
历史目录，再原样发布到 catalog 展示路径；后一次展示不覆盖前一 entry 的执行证据。
原生 deferred runner 仅产报告，封存由 wrapper 唯一负责。manifest 的 runner.argv 是
待包装的内部命令；单独执行原生报告脚本不能产生 closeout 所需的 v3 完成资格。

`verification-id` 必须采用 manifest required entry 的 id；没有 manifest entry 的
patch/pre-review/review/deploy/STC 报告使用 artifact id。build-only 与
`kernel-module-build` 是两个独立义务，显式延期 entry 也不能豁免完整编译。

**每 entry 的生命周期。** `begin` 和 `run` 都在 dispatch/启动子进程之前，先持久化
新 `generation`（唯一 token）、递增的 entry attempt 与 pending/running 状态。
此时旧 PASS 即失去“当前执行已完成”资格，不要求调用方额外增加全局 context attempt。
closeout 只接受该 entry 最新 generation 的 terminal 回执；启动失败、取消、异常或
包装器被强制终止后，failed/running/pending 均不能回落旧 PASS。重试需新 begin/run。
每一代的 `state.json`、`result.json`、`report.md`、`execution.log` 保留在
`.verification/results/<artifact-id>/<entry-id>.history/<generation>/`。
当前 `.state` 是机读执行状态，当前 `.json/.md` 是最新完成结果投影；后者存在不代表
最新执行已经完成。OS 文件锁保护状态与报告发布，进程退出会自动释放锁。

reviewer 与远程结果由 Leader 使用两阶段 writer：dispatch 前调用 `begin`（同样传
workspace/module/artifact-id/verification-id），记录 stdout 返回的 generation token，
再 capture before。返回后先 capture after + compare；只有完整性成功，才调用：

```sh
python skills/ub-workflow/scripts/verification_contract.py complete --workspace <workspace> --module <module> --artifact-id module_review_report --verification-id module_review_report --generation <token-returned-by-this-begin> --body-file <returned-body> --status <actual-status> --exit-code <actual-code> --evidence <execution-or-review-reference>
```

body 不重复顶层元数据；evidence 可重复。缺 token、旧 token、迟到 complete、重复
complete 都被拒绝，且不得覆盖新一代展示结果。reviewer 自身不调用 writer。verify
回执同样在 compare 后由 Leader complete，begin 在前快照之前执行。失败的当前
complete 不能恢复旧资格；迟到旧 complete 不会破坏已完成的新一代结果。

所有回执继续绑定有序 patch 名称/SHA256（`patch/series` 存在时必须完整逐行列出，
否则按文件名排序）、source HEAD、workflow/run/attempt、profile/catalog 原始字节
SHA256 和 receipt version。回执是受控执行记录，不是密码学签名；context、状态与
历史文件由 Leader 保管，不用于对抗有同等工作区写权限的恶意进程。

## 生产者与时序清单

| 报告 | 生产者与可执行路径 | 封存时点 |
|---|---|---|
| patch_report | develop 的 ub-patch：单命令检查可 run/command；组合校验在开始前 begin，正文列出各项实际命令、结果和日志 | patch 修复循环结束且完整校验完成后 complete；若校验改变 patch，旧 generation 作废，先开始新一轮再验证 |
| pre_review_report | develop 内联预检：begin → checkpatch/SPDX/Kconfig/语法等实际检查 → 生成含逐项结果的 body | 检查结束且输入未变时 complete；不可仅用最后一条命令的退出码替代所有检查 |
| compile_report | run/structured → runner_report kernel → verify_patch_optimized.sh；完整有序系列用 --patch-dir | 子进程结束后保存原始输出与输入记录；wrapper 校验并发布 |
| test_report | run/structured → runner_report ut 或 remote → 实际 manifest 入口 | 按每个 required entry 分别封存；remote 原始下载产物校验摘要后复制进本 generation，文本报告全文并入正文 |
| module_review_report | Leader begin → reviewer → capture/compare → Leader 原样写入 report_body | compare 成功且输入仍匹配后 complete |

组合校验的两阶段 writer 示例（pre-review 同理替换 artifact/id）：

```sh
python skills/ub-workflow/scripts/verification_contract.py begin --workspace <workspace> --module <module> --artifact-id patch_report --verification-id patch_report
# 保存返回的 generation；随后实际执行全部校验，形成正文和原始日志。
python skills/ub-workflow/scripts/verification_contract.py complete --workspace <workspace> --module <module> --artifact-id patch_report --verification-id patch_report --generation <token> --body-file <new-body.md> --status <actual-status> --exit-code <actual-code> --evidence <command-log-reference>
```

`runner_report.py` 是真实旧入口的报告适配层，不能单独签发回执；help/dry-run/cleanup 不可作为执行证据。
它保留完整 stdout/stderr；remote 下载文件按摘要校验并复制进 generation 的 native 目录，防止续跑覆盖历史证据。`UB_VERIFICATION_INPUTS` 指向 wrapper 在启动前保存的绑定，实际输入由 `runner_inputs.py` 校验并冻结；`execution_inputs.json` 被封入 v3 回执的 `native_inputs`，封存和消费时再次核对。

- kernel/UT 实际传入的补丁名称、顺序和内容必须等于绑定系列；校验后改用冻结副本。远端应用补丁后以临时 Git index 计算完整源码树并核对受验 HEAD，不改变真实 index。
- UT 本地 kernel 路径须对应 `source_repo` 的 kernel 根；LLT 和 INI 冻结到本轮目录。远端使用 `原remote_ut_path.runs/<generation>/llt`，独占父目录，不删除真实 kernel 目录。回执模式的日志/状态在本 generation 的 `output/ut_logs`、`output/ut_state`，并行执行互不串写；standalone 保留原控制主机目录。本轮开始先清除旧成功状态。
- remote 只接受该 manifest entry 声明的 plan，核对上传源码与绑定仓库，再冻结计划和上传树。报告中的 Status/exit_code/artifact_id 须完整且与进程一致；UBASEPROXY 用 JUnit 拒绝空测试、全跳过和实际失败。
- 已完成原生回执同时绑定源仓库、原始/冻结补丁、LLT、INI、plan 与实际上传输入。测试输入或执行权限变化后需重跑；受控工作区产物按 catalog 精确排除于未跟踪源码检查之外，已跟踪源码不豁免。
- 适配器向 shell 传递自身 `sys.executable`，Windows 使用共享 Git Bash 发现函数；standalone shell 尊重 `PYTHON`，否则依次探测 `python3`、`python`。

原生脚本不要求新增 `--report-dir`；适配层负责报告目录及执行输入路径。fast 的资格限于既有 UB `.c` 修改，必须证明对应对象确实重建；无法判定影响范围的变更使用先清理再构建的 full-build，只接收本轮 RPM。

所有报告使用当前 patch 系列：绑定和真实 shell runner 共享 `patch_series.py` 的排序、完整性与符号链接检查。
compile-fix 后按现行 WF-11 重新执行整套预检，再重跑构建及后续测试/审查；本轮没有实现增量结果复用协议。
workspace 无必需回执或当前执行未完成时，delivery-report 只能报告 blocked/deferred，不能通过风险说明变成正常 completed。

## 独立 pre-dev RED

`red_gate.py` 的 RED schema v1 与普通回执版本独立。required 测试 entry 的 runner 必须同时声明 `supports_baseline: true` 和实际 `baseline_argv`；无真实入口保持 BLOCKED。RED 的 expected failure 不转换成 post-dev PASS，deferred 不能豁免 RED。

工作区 `.verification/red/plan.json` 声明完整测试输入与预期断言用例（源码树内工作区的自定义输入放入受控 `.verification/red/`，不会把任意未跟踪源码豁免）：

```json
{"version":1,"entries":[{"verification_id":"baseline-ut","test_inputs":[".verification/red/test_feature.py"],"expected_cases":["missing-feature"]}]}
```

```sh
python skills/ub-workflow/scripts/red_gate.py run --workspace <workspace> --module <module> --source-repo <source-tree> --workflow-id <change-id> --run-id <run-id> --plan .verification/red/plan.json
python skills/ub-workflow/scripts/red_gate.py require --workspace <workspace> --module <module> --source-repo <source-tree> --workflow-id <change-id> --run-id <run-id>
```

首次 run 固定开发前 HEAD，独立 checkout 后从该基线根目录执行 baseline_argv；后续 run 继续使用原基线。插件工具路径可用 `{bundle_root}`；runner 通过 `{baseline_repo}`、`{baseline_commit}`、`{result_json}`、`{test_inputs_json}`、`{expected_cases_json}`（或同名 `UB_RED_` 大写环境变量）取得本轮输入。基线外链被拒绝；runner 不得改动基线与冻结测试输入。

runner 须真实非零退出并在 result_json 输出：

```json
{"version":1,"baseline_commit":"实际基线提交","cases":[{"id":"missing-feature","outcome":"assertion_failed","evidence":"原始stdout/stderr中的实际断言失败片段"}]}
```

每个预期用例都需证据。成功退出、信号终止、环境故障或缺失用例均不能成为 RED。新 run 先使旧 RED 失效；只有最新 terminal 且设计、测试、plan、profile、catalog、workflow/run 与历史摘要仍匹配才可推进。普通实现提交可从该基线继续前进，但不能借新 HEAD 重新指定 RED 起点。Leader develop 前、context init 和 closeout 独立消费该门禁。

### 原生证据的宿主边界

源码快照 v5 和原生输入/RED 指纹包含文件系统模式，执行、复检与消费须在同一宿主环境完成。跨操作系统迁移工作流时重新执行验证，不复用旧回执。快照 compare 必须传入 Leader 派发前保留的完整 `--expected-before-digest`；可写 before 文件内的自签摘要不能充当可信锚点。

命令回执的 `run` 必须用 `--` 分隔 wrapper 参数与被测命令，避免同名选项被 wrapper 吞掉。多补丁如数字自然序与文件名字典序不同，必须提供显式 `patch/series`；所有 runner 与回执共同消费该顺序。
