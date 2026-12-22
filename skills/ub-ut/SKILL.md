---
name: ub-ut
description: |
  Use when: 已有显式 `--module <id>`，需要按 manifest 在 `pre-dev|post-dev|regression` 时机生成/执行 **单元测试（LLT）** 等测试类验证。
  Not for: develop 阶段的 **compile 子步骤**；内核 patch apply / 模块或 RPM 构建（→ ub-develop 内 `ub-compile` skill）；硬编码模块专属 runner、跳过 required **测试类** verification、编造覆盖率、在 fix loop 里改被测源码。
  Output: `test_report.md`（仅测试）+ 测试类 artifacts + 外置状态文件。
---

> **路径解析规则（执行本 skill 前必读）**
>
> 1. 确定 BUNDLE_ROOT（本工作流 bundle 的根目录，即 skills/、agents/、
>    references/ 所在的目录）：
>    - 优先读环境变量 `UB_BUNDLE_ROOT`（安装时写入，值为 bundle 根目录绝对路径）；
>    - 若未设置：优先使用安装默认目录 ~/.ub-workflow（存在时）；源仓开发态再解析
>      本 skill 所在目录的真实物理路径后
>      向上两级即 bundle 根（bash 里 `pwd -P` 可以穿透 Windows junction）。
> 2. 本 skill 目录 = `BUNDLE_ROOT/skills/<本 skill 的名字>`。正文中不带目录的
>    裸文件名（如 routing.md）和 `scripts/` 开头的路径，都在本 skill 目录内解析；
>    执行脚本一律用 BUNDLE_ROOT 下的副本（安装到 ~/.claude/skills/ 的副本仅供
>    平台发现，不从那里执行脚本）。
> 3. `references/`、`skills/`、`agents/` 开头的路径，以及 lint.py、smoke.py，
>    一律以 BUNDLE_ROOT 为前缀解析。
> 4. `ub-workspace/` 和用户源码的路径相对当前工作目录解析，不加前缀。
> 5. closeout 归档写入 `BUNDLE_ROOT/references/<module>/behavior/`。
> 6. 读取上述文件报"不存在"时，先执行 `echo $UB_BUNDLE_ROOT` 检查第 1 步，
>    禁止凭猜测改写路径。

# ub-ut — 通用测试（仅 UT / 测试类 verification）

**仅**服务 ub-leader 的 **`test` 语义阶段**（及 deploy 后按 profile 启用的 `ut-exec`）。可在 `pre-dev`、`post-dev`、`regression` 三个时机调用。

**不服务 `compile` 子步骤。** 内核可构建性门禁由 **ub-develop subagent 的 compile 子步骤**（内部加载 ub-compile skill）执行，产物为 `compile_report.md`。禁止用本 skill 的 ctest/LLT 结果代替 compile。

ub-ut **原生 owning UT 全流程**：Master Controller 循环（选 case → 生成 → 全量**测试工程**编译运行 → 评估 → 失败修复 → 状态外置）。

统一的是两条横切铁律 + 一套骨架：① 测试类 required verification 必须通过；② **fix loop 只改测试产物，严禁改被测源码**。**模块专属**由 `references/<module>/test-conventions.md` 注入，正文零模块名词。

## 输入契约

```
--module <id>
workflow context: --workspace <path> + --change-id <slug>（编排调用时必填；standalone 可无）
--timing <pre-dev|post-dev|regression>
patch/*.patch（**post-dev/regression 必需**：来自 develop 的 compile 子步骤，最终版本含 compile-fix 修改，runner apply 到远程内核树同步源码变更；**pre-dev RED 免**——develop 尚未执行，runner 以 --baseline 模式直接用远程基线源码）
implementation_notes.md（来自 develop；pre-dev RED 时为空）
注入：references/_shared/{kernel-conventions, artifact-contracts}  # artifact-contracts: 产物契约
注入：ut-build-conventions.md（本目录）  # ut-build: mockcpp/CMakeLists/坑位
注入：references/<module>/test-conventions.md   # runner 调用契约 + 命名规则 + mock 框架 + unsafe 路径 + 状态目录
注入：references/<module>/workflow-policy.md + verification-matrix.md
manifest.verification[]          # **仅测试类** typed checks（如 remote-per-case-llt）
manifest.execution_policy        # test_timing / ut_protocol / fix_loop_max / coverage_targets / framework
```

> **源码同步方式**：runner（`ut_workflow.sh`）通过 apply develop compile 子步骤产出的 `patch/*.patch` 将源码变更同步到远程内核树（替代旧的 tar 整目录覆盖方式）。测试工程（`llt/`、mockcpp）的同步仍通过 tar/rsync（测试基础设施不是源码变更）。pre-dev RED 时 runner 以 `--baseline` 模式运行：跳过 patch apply，远程内核树保持基线状态（该模式下不要求 `--patch-dir`）。
>
> **LLT/mockcpp 获取链**：runner 自动处理 llt 和 mockcpp 的获取，pre-flight 无需手动准备：
> - **llt**：本地 `${DESKTOP}/llt` 缺失时自动 clone（`UB_LLT_REPO` 环境变量可覆盖，默认 `https://atomgit.com/UB_DEVELOP/llt`），clone 后 tar 上传到远程编译机。llt 是跨 change 共享的测试基础设施，位置固定在 `DESKTOP/llt`，**禁止**写入 `ub-workspace/changes/<change-id>/`。
> - **mockcpp**：优先用远程已有（`/home/$USER/mockcpp`）；远程无则查 `/tmp/mockcpp.tar.gz`；仍无则查本地 `${DESKTOP}/mockcpp`，本地无则 clone（`UB_MOCKCPP_REPO` 环境变量可覆盖，默认 `https://atomgit.com/UB_DEVELOP/mockcpp`）后上传。远程编译机不做 clone（网络受限）。

若 `verification[]` 中出现 `kind: shared-skill` 且 `entry: ub-compile`（或构建类 id），**本 skill 不得执行该项**——交回 develop 的 compile 子步骤。

## 可配协议（execution_policy，模块按需声明）

| 参数 | 取值 | 说明 |
|---|---|---|
| `ut_protocol` | `per-case-recompile` \| `batch` | per-case：逐 case 生成、每次全量重编运行（默认，最严）；batch：批量生成后一次编译 |
| `fix_loop_max` | 整数（默认 10） | 单 case 失败修复上限 |
| `coverage_targets` | line/branch/function 门槛 | 声明则校验门槛，未声明只收集不卡 |
| `framework` | reference 声明 | ub-ut 不绑死；由 test-conventions.md 给出（mockcpp+GTest / GTest / GTest+KUnit+kselftest 等） |

## verification runner 语义

调度前运行 `verification_contract.py check-timing --workspace <workspace> --module <module> --timing <timing>`。
pre-dev 的 required 测试入口必须真实支持 baseline，并声明 `runner.supports_baseline: true` 与 `runner.baseline_argv`；字段不能代替执行验证。使用 `skills/ub-workflow/scripts/red_gate.py run` 独立冻结开发前基线和测试输入，在基线根执行命令并保存逐用例预期断言失败。CLI 与结果 schema 见 `_shared/artifact-contracts.md` 的“独立 pre-dev RED”。
profile 声明 pre-dev 却没有 baseline 测试入口时必须 blocked；不能通过删除测试义务或接受 DEFERRED 来制造 RED。
pre-dev 的预期断言失败留在独立 RED 证据中，不补签为 post-dev PASS。RED 组合表述：`red_gate.py run` 读取 manifest 的 `runner.baseline_argv`，在隔离的基线检出根执行该命令并校验逐用例断言失败回执（`{bundle_root}`/`UB_RED_*` 定位插件工具与结果文件）；per-module runner 已实现 `--baseline`——各模块 manifest 的 `baseline_argv` 指向 `references/<module>/scripts/ut_workflow.sh --baseline`（pre-dev RED 时跳过 patch apply、直接测远程基线源码）。
Leader 在 develop 前、context init 和 closeout 都重新检查当前 RED，启动失败或重跑失败不能恢复上轮资格。post-dev 原生入口冻结 LLT/INI/补丁并校验实际内核输入；空测试或全部跳过不能生成 PASS，测试输入变化后须重跑。


每个 `verification` check 是 typed 的：
```yaml
runner:
  kind: command | script | shared-skill   # 机制
  location: local | remote                # 地点
  path: <script path>                      # kind=script（lint 校验非空）
  argv: [...]                              # kind=command（lint 校验非空 list）
  entry: <typed entry>                     # kind=shared-skill，须在 catalog.shared_adapters allowlist
```
- ub-ut **原生驱动 Master Controller 循环**（选 case / 生成 / 评估 / 修复）；**编译 + 运行**委托给 manifest `runner`——按 `references/<module>/test-conventions.md` 的**调用契约**调 `runner.path`，case-id 取自 `current.json`。
- runner 脚本当前可能位于模块 skill 目录下（保留期）；ub-ut 经 `runner.path` 委托调用脚本 **≠** 路由到模块 skill 本身。
- **不得**把模块专属 ut skill 当调度目标；迁移期只能经 `_manifest.compatibility.legacy_adapter` 临时桥接。

## Master Controller 协议（模块无关，原生 owning）

### pre-flight（生成前必做，按 reference）

> **scaffold 创建是独立子步骤，必须 100% 完成后才能进入 step 4（分析源码）。** 若 Agent 无法创建某个 scaffold 文件（如 `stub_linux.h`），不得跳过该文件、不得继续生成测试用例、必须报告阻断并要求用户处理。

1. **验 scaffold 布局**：按 test-conventions.md 布局清单核对测试脚手架（测试目录、stub/mock 架构、CMake 依赖）。缺失或架构错 → 列 diff，问用户 `[create/keep/abort]`，**不得**静默 scaffold 源码/头/CMake。scaffold 创建位置固定在 `DESKTOP/llt`（由 `UB_DESKTOP` 环境变量定位），**禁止**在 `ub-workspace/changes/<change-id>/` 下创建 llt 目录。
1a. **scaffold 创建后再验证（硬门禁）**：用户选择 `[create]` 后，按 test-conventions.md 布局清单**逐项核验**所有文件是否已创建。若任一关键文件（特别是 `llt/stub/stub_linux.h`、`llt/stub/stub_linux.c`、`llt/CMakeLists.txt`、`llt/<module>/ut_*.h`）仍未创建：
    - **阻断**，不得进入 step 2（验远程配置）及后续所有步骤。
    - 向用户报告缺失文件清单和原因。
    - 提供选项：`[manual-create]`（用户手动创建后继续，完成后须再验证）/ `[abort]`（终止 test 阶段）。
    - **禁止**标记 test 阶段为 PASS。
    - **禁止**继续生成测试用例或进入分析+建计划步骤。
    - stub_linux.h/stub_linux.c 可用 test-conventions.md 中的骨架模板生成空骨架（约 10 行），后续通过 Fix Loop 编译错误驱动逐步补全——**不得以"数千行、超出会话范围"为由跳过创建**。
2. **验远程配置**：按 reference 核对编译配置（服务器、路径、key）；本地 workspace 路径须匹配；展示配置问用户 `[y/edit/abort]`。
2a. **配置缺失守卫**：配置文件不存在、值为占位符（如 `<your-username>`）或含他人路径时，**不得跳过 test 阶段**；配置查找为三级：`UB_UT_CONFIG` 环境变量 → runner 同目录 `ut_test_config.local.ini`（存在则优先校验它，gitignored，真实凭据只写这里）→ `ut_test_config.ini` 模板。必须向用户报告实际生效的配置文件路径（manifest `runner.path` 所指脚本同目录），提供 `[edit]` 选项引导用户在 `local.ini` 填写当前环境的值，填写后重新验证；**禁止引导用户把真实凭据写入 bundle 模板 `ut_test_config.ini`**。仅当用户显式选 `[abort]` 才终止 test。
3. **验连通性**：用配置值测远程可达；不通 → 回 pre-flight 问用户，**不得**继续生成 case。
3a. **验执行环境**：在 manifest `runner.location` 对应环境运行
    `python -B scripts/ut_quality_gate.py preflight --tool <required-tool>...`。
    任一编译器、构建工具、测试框架或 mock 依赖缺失 → 阻断生成；不得降级为“只生成、未验证”。
3b. **冻结被测源码**：生成任何测试前运行：
    ```bash
    python -B scripts/ut_quality_gate.py snapshot --source-root <code_root> --output <state_dir>/source-snapshot.json
    ```
    snapshot 覆盖 manifest 的全部 `code_roots`；后续只允许修改测试目录、mock、stub 和测试构建文件。


### 分析 + 建计划
4. 读目标源码及依赖头，识别函数 / 分支 / 错误路径 / 外部依赖。
4a. **建立源码文件清单**：枚举 manifest 全部 `code_roots` 下的 `.c`，在 `test_plan.json.source_file_inventory` 中逐一登记为 `planned` 或带结构化依据的 `excluded`，然后运行：
    ```bash
    python -B scripts/ut_quality_gate.py inventory \
      --workspace <workspace> --source-root <code_root>... \
      --test-plan <test_plan.json> \
      --required-verification-id <required_verification_id>... \
      [--require-delta-scenario]  # pre-dev RED：每个 case 必填 delta_scenario
    ```
    缺失、重复、越界路径或无依据排除立即阻断。具体重依赖识别规则由模块 reference 提供，公共 Skill 不写模块类型名。
5. 建 `test_plan.json`，所有 case 标 `pending`（ID 如 TC001）；每个 planned 源文件预先关联预期 `case_ids` 与 `verification_ids`。**pre-dev（RED）模式**：每个 case 必填 `delta_scenario` 字段（关联 delta spec 的 Scenario/Requirement id，无关联 = 断点，该 case 不得生成——RED 判定依赖它区分"预期新行为断言失败"与无关失败），随后在 4a 的 inventory 命令追加 `--require-delta-scenario` 复验。

### 字段透传用例

涉及原样透传时，按接口契约分别规划完整映射、各合法单字段、其他合法部分组合、未提供、显式空值和空映射。包含零值和非默认值，交叉覆盖相关可选参数有无。逐例重置下游记录，核对返回结果和调用次数。提前拒绝时断言下游未调用。

成功时从调用前的输入独立深拷贝预期映射，仅在契约指定的缺省分支取独立的缺省预期。比较下游实际记录的完整键集合和每个值，禁止过滤额外键、用默认值填平差异或拿调用后的输入作预期。原生测试使用等价断言。Python 测试从 `skills/ub-workflow/scripts/field_passthrough.py` 导入 `assert_passthrough(expected, observed)`。若各字段可独立省略，可用 `check_field_subsets(sample, observe)` 补测完整、单键和逐键省略的非空组合，`observe` 每次调用被测接口并返回下游记录的映射。缺省和拒绝分支单测，保留原有 runner 和回执要求。

### Master Controller Loop（per-case 模式严格逐个；batch 模式按 `ut_protocol`）
重复至无 `pending`：
6. **选一个 pending** → 标 `in_progress` → 写 `current.json`（per-case）；batch 模式可成批。
7. **校验命名**：按 reference 命名规则（UT 函数名 / UT 文件名 / 测试类名）校验后再生成；不合规先改计划或既有文件。
8. **生成 case**：按 reference 框架生成**一个场景**（per-case），注册为独立 `TEST_F`；同一源函数的其他分支使用其他 case id。公共构造逻辑提取 helper，不得把多个 Path 塞进同一测试。**per-case 模式不得批量生成**。
8a. **生成后质量门禁**：每生成一个 case，先运行：
    ```bash
    python -B scripts/ut_quality_gate.py scan --test-root <test_root>
    python -B scripts/ut_quality_gate.py check-source --snapshot <state_dir>/source-snapshot.json
    ```
    捕获 lambda 赋给原始 C 函数指针、无 oracle、显式依赖 UB、Fixture 绕过、源码重写，
    或四类弱断言——恒真断言（`EXPECT_TRUE(true)`）、自比较断言（`EXPECT_EQ(x, x)`）、
    仅存在于注释/字符串中的伪断言、Mock 掉被断言函数本身（sut-mocked）——任一命中 → 当前 case 失败，先修测试产物。
    扫描解析会排除注释/字符串误判；合法的依赖 Mock（Mock 依赖 + 断言被测函数）不受影响。

9. **编译 + 跑全量**：按 reference 调用契约调 `runner.path`（含 case-id flag，值取自 `current.json`），编译并运行**所有**已有 case；读结果（结构化摘要）。
10. **评估**：
    - 质量门禁通过、源码 hash 不变、编译过且全测过 → case 标 `done`；同步把对应源码记录更新为 `covered`，写入真实 `test_files`、`case_ids`、`verification_ids` 和日志 `evidence`，存档后回 6。
    - 编译挂或测挂 → `fix_attempt=1`，写 `fix_attempt.json`，进 Fix Loop。
    - **pre-dev RED 特例（三分类）**：仅当失败为**断言失败**（ASSERT/EXPECT FAIL）且该 case 关联预期新行为（delta_scenario）时 = RED 达成，case 标 `done-red`，**不进 Fix Loop**（RED 阶段不修测试也不修源码）；case 通过 = 预警记录（测试未触达预期新行为或该行为已存在），标 `pre-passed` 记入 test_report.md，同样不进 Fix Loop；**segfault/超时/环境或脚手架崩溃** = `red-indeterminate`（可能是测试自身缺陷或环境问题，**不得自动计入 RED**），记入 test_report.md 由 17a 门禁处置；与关联场景无关的失败同记 `red-indeterminate`。测试代码编译失败照常进 Fix Loop（只修测试产物）。

### Fix Loop（max `fix_loop_max`，默认 10）
11. **先读输出原文**（日志/`.txt`），再读结构化摘要（`.json`）；二者冲突以**原文为准**——解析器 bug 会掩盖失败，segfault 可能无 `[ FAILED ]` 行，须 grep 两者。
12. **3 类分类**：① 测试用例问题（断言/逻辑/数据/Mock 配置）→ 可自动修；② Mock 问题（返回值/行为/状态）→ 可自动修；③ **被测源码问题**（功能缺陷/边界/错误处理）→ **只出修复建议报告，不改被测源码**。
    runner 返回后再次运行 `ut_quality_gate.py check-source`；生产源码新增、删除或内容变化均标
    `SOURCE_MUTATION_DETECTED` 并立即阻断。
13. **查已知模式**（按 reference 已知模式表）：如 segfault 多为 mock 中途被清、`undefined reference` 多为缺 stub/缺 `#include .c`、`multiple definition` 多为双包含。
14. **只改测试产物**：测试代码 / mock / stub / 测试用 CMakeLists。**严禁改被测源码**——源码 bug 出报告交 develop（走 design→develop 链路，不经 test skill 私改）。
15. **结构化源码缺陷**：对应 case 标记 `source_bug`，至少记录 `source_path`、位置、`symptom`、最小复现输入、`evidence` 和 `owner: develop`；不得用测试侧补丁或无断言场景制造绿色结果。
16. **重跑质量门禁 + 重编 + 重跑全量**；全部通过且源码 hash 不变 → case `done`，出循环回 6；否则 `fix_attempt++`，重复。
17. `fix_attempt > max` → case 标 `failed`，问用户 `[skip/manual/abort]`。

17a. **test 阶段完成门禁**：MC 循环结束后（无 pending case），检查 `test_plan.json` 中所有 case 的最终状态。
    - 若 **全部为 `done`** → 自动继续 step 18，test_report.md 标 **PASS**。
    - 若 **存在 `failed`/`skipped`/`source_bug`** → 展示汇总给用户：
      ```
      Test 阶段完成，但有未通过的 case：
      total: N, passed: P, failed: F, skipped: S

      [proceed]       以当前结果继续（残留风险和失败原因记入 test_report.md，标 BLOCKED）
      [retry-failed]  重置所有 failed case 为 pending，重新进入 MC 循环（最多重试 1 轮）
      [abort]         终止 test 阶段，不进入后续 compile
      ```
    - 用户选 `[proceed]` → 标 BLOCKED，继续 step 18，残留风险写入 test_report.md。
    - 用户选 `[retry-failed]` → 重置所有 failed case（不含 skipped/source_bug）为 pending，重新进入 MC 循环（最多执行 1 次 retry，重试后仍 failed 不再问 retry）。
    - 用户选 `[abort]` → 终止 test 阶段，test_report.md 标 ABORTED，不进入 compile。
    - 用户未明确选择 → 默认按 BLOCKED + `[proceed]` 处理，但**必须在 test_report.md 中显式记录"用户未确认，按默认 proceed"**。
    - **pre-dev（RED）完成门禁**：MC 循环结束后，test_report.md 记录 RED 达成情况（done-red / pre-passed / red-indeterminate 数量与清单）。**RED-OK 当且仅当**：全部 case ∈ {done-red, pre-passed} 且有效 done-red ≥ 1 且 red-indeterminate = 0；pre-passed 列残留风险清单（该行为在实现前已通过），不阻断。存在 red-indeterminate 或全部 pre-passed 时，ub-ut **不向用户问询、不自行放行**——把清单与计数写入 test_report.md 随返回，由 **leader 在 red-ok 门禁**问用户并记录批准人（选项与放行规则见 workflow-gates.md red-ok 门禁及用户决策分支）。

### 覆盖 + 报告 + 清理
18. **覆盖收集**：按 reference 框架（lcov/gcov/kcov 等）收真实覆盖；声明了 `coverage_targets` 则校验门槛；未启用 coverage 报"未收集"，**不得编造数字**。
18a. **源码文件最终门禁**：运行 `ut_quality_gate.py inventory` 的相同参数并追加 `--require-complete`。不得残留 `planned`；每个 `.c` 必须是具有完整证据链的 `covered`，或具有允许 reason code、具体原因和证据的 `excluded`。
19. **终报**：total/passed/failed/skipped + 覆盖 + 失败 case 摘要 → `test_report.md`。
20. **清理**：按 runner 契约清中间态（保留源码改动 + 报告 + 覆盖产物）。

## 状态文件（ub-ut 原生管理，状态目录按 reference）

| 文件 | 写入者 | 用途 |
|---|---|---|
| `test_plan.json` | ub-ut | 用例状态（pending/in_progress/done/done-red/pre-passed/red-indeterminate/failed/skipped/source_bug）及 `source_file_inventory`；pre-dev 模式每个 case 必填 `delta_scenario`（关联 delta spec 场景 id） |
| `current.json` | ub-ut | 当前执行 case |
| `fix_attempt.json` | ub-ut | 当前修复尝试计数 |
| `compile_result.json`（或等效） | runner | 最近一次编译+运行结果（路径见 reference 调用契约） |
| 编译/测试日志 | runner | 详细日志 |
| `source-snapshot.json` | ub-ut | 被测源码生成前 SHA-256 基线；每轮生成、编译、修复后复验 |

> 状态外置以最小化 context：Master Controller 只保留进度摘要，Generator 单 case，Fixer 单轮。

## 使用边界
- **Use when**：TDD RED、开发后 **test 阶段** 验证、回归基线对比、`ut-exec` 已声明路径。
- **Not for**：
  - develop 的 **compile 子步骤**（→ ub-develop 内 ub-compile skill + `compile_report.md`）
  - 内核 patch apply、完整内核构建、RPM、半截树 scp 强编
  - 用本地假跑代替测试类 manifest runner；把 capability 当执行授权；在 fix loop 改被测源码
## 子步骤（覆盖通用并集 — 均属 test，不属 compile）
- **UT 生成**（必做）/ **Mock 生成**（reference 声明）
- **测试工程编译 + 运行 + 覆盖**（必做；此处「编译」指 gtest/CMake 等 **测试二进制**，不是内核模块）
- **回归**（按 test_timing）

> 内核模块构建不在本 skill。子步骤与五模块来源映射见 `references/_shared/catalog.yaml` 的 `substeps` 词表。

## 输出契约
若存在 workflow context，本 skill 在返回前 MUST 按 `_shared/knowledge-lifecycle.md` 自动写 `verification.passed`、`verification.failed` 或 `verification.blocked` 终态事件，并绑定 `test_report.md` 与本轮真实 expected artifacts。失败与后续修复共用 `correlation-id`；诊断只写真实 runner 证据。不得询问是否学习，也不得直接修改正式 reference。

standalone 调用缺少 workflow context 时不得虚构 workspace/change-id；明确返回 `knowledge_capture: not_applicable`。

`test_report.md`（**仅**测试 runner/结果/失败/环境/覆盖）+ 各 check `expected_artifacts`（真实工具输出）+ 状态文件。**不得**产出或冒充 `compile_report.md`。

## Acceptance
- [ ] 所有 **测试类** `required: true` verification 通过（phase=test 或明显为 LLT runner）。
- [ ] **未**执行 ub-compile / 内核模块构建并写入本报告冒充 compile。
- [ ] `test_timing` / `ut_protocol` / `fix_loop_max` 按 manifest 执行。
- [ ] Fix Loop 只改测试产物，**未改被测源码**；源码 bug 已出报告交 develop。
- [ ] 覆盖率等数字来自真实工具输出。
- [ ] 状态文件持续外置；runner 用 manifest 声明的脚本/共享能力。
- [ ] `source_bug` 条目字段完整，已移交 develop，且没有被测试侧补丁掩盖。
- [ ] `source_file_inventory` 最终门禁通过：无遗漏、重复、越界或残留 `planned`；covered/excluded 证据完整。
- [ ] `ut_quality_gate.py scan` 无问题；每个场景有可判定 oracle，且不依赖未定义行为；无恒真/自比较/注释伪断言/Mock 自测（sut-mocked）弱断言。
- [ ] `source-snapshot.json` 复验无新增、删除或修改；未生成/编译被测源码修正版副本。
- [ ] runner 执行环境 preflight 通过，且每个 `done` case 都有真实编译、全量运行和原始日志证据。
- [ ] **test 阶段不得在以下任一条件满足时标 PASS**：① scaffold 关键文件缺失（`stub_linux.h`/`stub_linux.c`/`CMakeLists.txt`/`ut_base.h` 等）；② 远程编译未执行；③ 0 个 case 通过编译+运行；④ 配置缺失或无效时擅自跳过 test（未向用户提供 `[edit]` 选项）。若任一条件满足，须标 **BLOCKED** 并向 workflow 报告阻断原因，不得自行降级为 PASS 继续推进。

## Common Mistakes
- 被 workflow 调去「做 compile」→ 拒绝，提示交回 ub-develop 的 compile 子步骤（ub-compile skill）。
- per-case 模式批量生成后只跑新增 case → 必须逐 case、每次全量重编运行。
- 只信结构化摘要不读输出原文 → 原文为准，解析器 bug 会掩盖 segfault。
- Fix Loop 改被测源码 → 越权；源码 bug 出报告交 develop，不经 test skill 私改。
- 跳过 RED 直接实现 → pre-dev 模块须先确认预期失败。
- 报告写估算覆盖率 → 只记真实工具输出。
- 远程不可达却继续生成 case → pre-flight 须先验连通性。
- 用 ctest 通过代替内核模块编译门禁 → 构建门禁只在 develop 的 compile 子步骤（ub-compile skill）。
- 工具链缺失仍批量生成 UT → preflight 必须先阻断，不能把静态产物标为完成。
- 为通过编译而复制并修补被测 `.c` → 这是源码变异；报 `SOURCE_COMPILE_BLOCKER`，不得伪造绿色测试。
- “只要不崩溃”或调用已知 UB 路径 → 无有效 oracle，删除该场景并报告源码缺陷。
- 只为已生成测试的文件写计划 → 会静默漏掉整个源码文件；先枚举全部 `.c`，再逐项 covered/excluded。
- scaffold 部分创建后继续生成测试用例 → 必须全部创建完成后再继续；无法创建的文件（如 `stub_linux.h`/`stub_linux.c`）须阻断报告，不得以"数千行、超出会话范围"为由跳过。生成无法编译的测试用例无验证价值。
- 远程编译未执行或 0 case 通过却标 PASS → 须标 BLOCKED 并报告阻断原因；不得自行降级验收标准继续推进。

### 静态门禁与执行边界

必需 UT 用例必须实际执行；部分 skipped/disabled 与全部跳过一样不能算 PASS。静态弱断言检查对同文件 helper 调用及当前 TEST_F/TEST_P fixture 的 SetUp 追踪 mock，不代替编译器的 C++ 名称解析；跨文件、继承或动态 mock 仍须在独立审查中核验。别名传播只传递 mock 身份集合，成员字段不视为同名局部变量。
