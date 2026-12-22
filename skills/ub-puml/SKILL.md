---
name: ub-puml
description: |
  Generate PlantUML (PUML) sequence diagrams for UB (UnifiedBus) software
  development projects. Automatically analyzes UB driver code, firmware/hardware
  interactions, auxiliary bus flows, or user-described workflows, then produces
  standards-compliant PUML source files and renders them to PNG/SVG images.

  The skill is specialized for UB kernel driver developers working on UBASE,
  UBUS, UMMU, CDMA, UDMA, UBFI, FWCTL, URMA/IPoURMA and related modules.

  TRIGGER when: user requests a sequence diagram, interaction diagram, call-flow
  diagram, API flow diagram, or says "时序图", "序列图", "交互图", "调用流程";
  user wants to visualize how UB components/functions/services interact over time;
  user asks to trace a request path across UB modules or services;
  user says "draw", "generate", "create" + "sequence"/"时序" + "diagram"/"图";
  user wants to diagram CMDQ/mailbox interactions, reset flows, RAS error
  handling, auxiliary bus probe/remove, hot-plug, or data-path flows in UB.

  NOT for: class diagrams, flowcharts, architecture diagrams, ER diagrams (use drawio-skill instead).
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

# PlantUML Sequence Diagram Generator (UB Specialized)

## Overview

Generate **PlantUML (PUML)** sequence diagrams for **UB (UnifiedBus)** kernel driver development. The skill analyzes user prompts, UB driver code, or UB documentation to identify participants and temporal interactions, then produces a `.puml` file and renders it to PNG/SVG.

**Core principle — module granularity:** Diagrams are at the **module** level (UBASE, UNIC, UDMA, CDMA, UBUS, UMMU, MAMI, IMP, HW), not function/file level. Internal details of a single module are omitted unless explicitly requested.

**Output:** `.puml` source (always) + PNG/SVG image (when rendering available).

## When to Use

- User says "sequence diagram", "时序图", "序列图", "交互图", "调用流程图"
- User asks to trace a request flow across UB components
- User mentions UB-specific flows: CMDQ, mailbox, reset, RAS, hot-plug, auxiliary bus probe, DMA data path
- Proactive: explaining multi-component UB interactions where temporal ordering matters; 3+ module call chains

**Skip:** static structures (class/ERD) or simple flowcharts → use `drawio-skill`.

## Invoked by design（编排调用）

当 `ub-design` 步骤 4.2 判定内容项为 `跨模块/跨组件` 时，**必须**加载本 skill 生成时序图，即使最终用户未口头说「画时序图」。
此时输入至少包含：`--module <id>`、参与方列表、场景摘要（来自内容项）。
渲染 PNG/SVG 仍按本 skill 交互规则 opt-in，**不阻塞** design 将 PlantUML 源写入 `detailed_design.md`；写入 Markdown 时必须用 `` ```plantuml ``（或 `` ```puml ``）围栏代码块包裹 `@startuml`…`@enduml`，不得裸贴（MPE/GitHub 仅识别围栏形式，裸 `@startuml` 会被当作普通文本）。

## Prerequisites

- **Always required:** `python3`
- **Local rendering (recommended):** Java JRE 11+ + `plantuml.jar` (env var `PUML_JAR`)
- **Online rendering (fallback):** Network access to `https://www.plantuml.com/plantuml`; **存在信息安全违规风险，需用户明确确认后方可继续**

Rendering is **opt-in and interactive** — see Step 3. The skill never auto-renders; it asks the user after each `.puml` generation or edit.

## Reference Files (load on demand)

To save context, detailed references are in separate files. Read them **only when needed**:

| File | When to read |
|------|-------------|
| `references/ub-puml-ref/puml-syntax.md` | Unsure about PUML syntax (participants, messages, activation, grouping, notes, styling, box grouping) or need common pattern examples |
| `references/ub-puml-ref/ub-patterns.md` | Diagramming a UB-specific flow (CMDQ, CtrlQ, mailbox, aux bus probe, reset/RAS, CDMA data path, FWCTL, hot-plug) — contains ready-to-use PUML templates |
| `references/ub-puml-ref/ub-details.md` | During Step 4 (self-check) and Step 5 (review loop) — full self-check table, review loop edit guide, complete common mistakes list |
| `references/ub-puml-ref/local-render-setup.md` | When user chooses local rendering but environment is not ready — Java install, plantuml.jar download, env var setup steps |
| `references/ub-puml-ref/ubase-internal-queues.md` | When diagramming any UB flow involving CMDQ or CtrlQ — mandatory grouping rule: CMDQ/CtrlQ must be inside the UBASE `box` as `queue` type |

## UB Domain Knowledge

### Reference Documentation

UB documentation lives in the kernel source tree at `Documentation/ub/`. Read relevant files before generating UB diagrams:

| Module | Reference File | Key Content |
|--------|---------------|-------------|
| UB Overview | `Documentation/ub/index.rst` | UnifiedBus subsystem toctree |
| UBASE | `Documentation/ub/ubase/ubase.rst` | Base driver: auxiliary bus, cmdq, ctrlq, mailbox, eq, reset, tp, qos, ras, debugfs |
| UBUS | `Documentation/ub/ubus/ubus.rst` | Bus driver: enum, config, port, route, msg, controller, entity, hotplug, sysfs, ubfi |
| UBUS Service | `Documentation/ub/ubus/ubus-service.rst` | RAS error handling (category A/B/C), hot-plug service |
| Hisi UBUS | `Documentation/ub/ubus/hisi_ubus.rst` | Vendor-specific UBUS: controller ops, message core, RAS handler |
| UMMU | `Documentation/ub/ummu/ummu.rst` | IOMMU: TECT/TCT, address translation, permission checking, SVA |
| UMMU-CORE | `Documentation/ub/ummu/ummu-core.rst` | UMMU framework: EID/TokenID management, KSVA, IOMMU integration |
| CDMA | `Documentation/ub/cdma/cdma.rst` | Crystal DMA: K-DMA, U-DMA, JFS/JFC, segments, event handling |
| UDMA | `Documentation/ub/urma/udma/udma.rst` | UB DMA driver: context, eid, tid, jetty, jfs/jfr/jfc, segment, ctrlq_tp |
| IPoURMA | `Documentation/ub/urma/ipourma/ipourma.rst` | IP over URMA: TCP/IP stack adapter for UB |
| UBFI | `Documentation/ub/ubfi/ubfi.rst` | Firmware Interface: UBRT parsing, UBC/UMMU/PMU creation, MSI domain |
| FWCTL | `Documentation/ub/ub_fwctl/ub_fwctl.rst` | Debug framework: ubctl → ub_fwctl → ubase → CMDQ → firmware |

**Always read the relevant reference file(s) first** when a user requests a UB component diagram.

### UB Subsystem Architecture

```
  +----------+ +----------+ +----------+ +---------+ +-----------+ +---------+
  |   unic   | |   udma   | |   cdma   | |   pmu   | |   ubctl   | |   uvb   |
  +----------+ +----------+ +----------+ +---------+ +-----------+ +---------+
        ^            ^            ^           ^            ^            ^
        |            |            |           |            |            |
        v            v            v           v            v            v
  +--------------------------------------------------------------------------+
  |                               auxiliary bus                              |
  +--------------------------------------------------------------------------+
                                       ^
                                       |
                                       v
  +--------------------------------------------------------------------------+
  |                                   UBASE                                  |
  |  dev, main, debugfs, ctrlq, eq, arq, ras, ubus, cmd, hw, mailbox, ...   |
  +--------------------------------------------------------------------------+
                     |                        |
            CMDQ (ubase_cmd.c)       CtrlQ (ubase_ctrlq.c)
                     |                        |
                     v                        v
  +--------------------------+    +--------------------------+
  |          IMP             |    |          MAMI            |
  |  (firmware / IMP chip)   |    | (Management Module /     |
  |                          |    |  管控面)                  |
  +--------------------------+    +--------------------------+
                     |
                     v
  +--------------------------------------------------------------------------+
  |                            HW (IO Die / 芯片)                            |
  +--------------------------------------------------------------------------+
```

**External modules:**
- **IMP** — firmware on chip. UBASE ↔ IMP via **CMDQ** (`ubase_cmd.c`): `ubase_send_cmd()` / `ubase_cmd_send_inout()`. IMP ≡ firmware.
- **MAMI** — Management Module (管控面). UBASE ↔ MAMI via **CtrlQ** (`ubase_ctrlq.c`): `ubase_ctrlq_send_msg()`. Manages entity creation, TQMS, reset coordination.
- **HW** — Chip IO Die. Omit chip-internal details; show as simple send/receive participant.

### UB Module Summary

| Module | Type | Role | Key Submodules / Channel |
|--------|------|------|--------------------------|
| **UBASE** | Kernel driver | Base driver; HW resources, auxiliary bus | cmd, ctrlq, mailbox, hw, reset, tp, eq, qos, ras, arq, debugfs, ubus, pmem, stats |
| **UBUS** | Kernel driver | Bus driver; topology, entity mgmt | enum, config, port, route, msg, controller, entity, interrupt, ras, reset, hotplug, sysfs, ubfi |
| **UMMU** | Kernel driver | IOMMU; address translation | TECT, TCT, MAPT, Stage1/Stage2, SVA, KSVA |
| **CDMA** | Kernel driver | Crystal DMA; async memory R/W | K-DMA, U-DMA, JFS/JFC, segments, events |
| **UDMA** | Kernel driver | UB DMA via URMA API | context, eid, tid, jetty, jfs, jfr, jfc, segment, ctrlq_tp, eq |
| **UBFI** | Kernel driver | Firmware Interface; BIOS → OS | UBRT parsing, UBC/UMMU/PMU creation, MSI domain |
| **FWCTL** | Kernel driver | Debug framework; user → FW | ubctl (user), ub_fwctl (kernel), CMDQ |
| **IPoURMA** | Kernel driver | IP over URMA | Ethernet-like virtual device, UBCORE |
| **unic** | Kernel driver | Network driver | net_device_ops, ethtool, TX/RX |
| **MAMI** | External | Mgmt Module; entity, reset | CtrlQ (`ubase_ctrlq.c`) |
| **IMP** | External | Firmware; CMDQ processing | CMDQ (`ubase_cmd.c`) |
| **HW** | External | Chip IO Die | Register access, DMA, interrupts |

### Key UB Interaction Patterns

1. **CMDQ Command** — aux driver → UBASE → IMP (CMDQ, `ubase_cmd.c`)
2. **CtrlQ Message** — aux driver → UBASE → MAMI (CtrlQ, `ubase_ctrlq.c`)
3. **Mailbox Config** — aux driver → UBASE mailbox → IMP (CMDQ + event)
4. **EQ Flow** — HW → EQ interrupt → UBASE → aux driver callback
5. **Reset** — UBUS RAS → reset_prepare → ELR via MAMI → reset_done → resource_enabled
6. **RAS Error** — HW → APEI → UBUS → error_detected → driver → resource_enabled
7. **Hot-Plug** — HW button → UBUS → power control → sysfs
8. **Aux Bus Probe** — UBASE → auxiliary_device register → driver probe
9. **CDMA/UDMA Data Path** — APP → U-DMA → K-DMA → UBASE → HW → completion
10. **UMMU Translation** — device DMA → UMMU → TECT → TCT → page table
11. **FWCTL Debug** — ubctl → ioctl → ub_fwctl → UBASE → IMP (CMDQ)
12. **UE2UE** — UE driver → UBASE → MAMI → target UE driver

> **Ready-to-use PUML templates** for patterns 1–8 are in `references/ub-puml-ref/ub-patterns.md`. Read that file when diagramming any of these flows.

## Workflow

Before starting, if key details are missing, ask 1–3 questions: participants? scope? output format (PNG/SVG)? output location? Skip if the request is clear.

### Step 1 — Analyze

Determine the source of truth:

| Source | Action |
|--------|--------|
| User describes workflow | Extract participants and messages from description |
| User points to code | Read code with Read/Grep; trace call chains |
| User points to doc | Read document; extract flows |
| **UB-specific flow** | **Read `Documentation/ub/` RST file** + **read `references/ub-puml-ref/ub-patterns.md`** for template |
| Mixed | Combine sources; ask user to resolve ambiguities |

Identify: (1) Participants, (2) Messages (sync/async/return), (3) Grouping (alt/loop/par/opt/break), (4) Notes, (5) Activation.

**UB Participant Conventions:**

| UB Component | Type | Alias | Description |
|--------------|------|-------|-------------|
| Application / User | `actor` | `APP` | User-space app (CDMA, ubctl) |
| Aux Driver (unic, udma, cdma) | `participant` | module name | Upper-layer aux bus driver |
| UBASE / UBUS / UMMU | `participant` | module name | UB core drivers |
| **MAMI** | `participant` | `MAMI` | 管控面; via **CtrlQ** (`ubase_ctrlq.c`) |
| **IMP** | `participant` | `IMP` | Firmware; via **CMDQ** (`ubase_cmd.c`) |
| **HW** | `participant` | `HW` | Chip IO Die; omit internal details |
| CMDQ / CtrlQ / EQ / Mailbox | `queue` | `CMDQ`/`CTRLQ`/`EQ`/`MBX` | UB queues |
| Auxiliary Bus / IOMMU / TCP | `boundary` | `AUXBUS`/`IOMMU`/`TCP` | Frameworks |
| DMA Memory | `database` | `DMA` | DMA buffers |

### Step 2 — Generate PUML Source

**Mandatory structure:**
```
@startuml
' skinparam, participants, messages
@enduml
```

**Style conventions (always apply):**

1. **`autonumber`** — always start with autonumber.
2. **skinparam:** `sequenceMessageAlign center`, `responseMessageBelowArrow true`, `maxMessageSize 150`.
3. **No `skinparam ParticipantPadding`/`BoxPadding`** — use CSS `<style>` block:
   ```
   <style>
     diagram { ParticipantPadding 10; BoxPadding 10 }
   </style>
   ```
4. **Semantic participant types:** `actor` (users), `participant` (modules), `database` (stores), `queue` (queues), `boundary` (frameworks), `entity`/`control`/`collections` (as needed).
5. **`as` alias** for every participant.
6. **`->` sync, `-->` return, `->>` async.**
7. **`activate`/`deactivate`** or `++`/`--` shorthand for lifelines.
8. **`note over/left/right`** for side effects and context.
9. **`==` dividers** to separate logical phases.
10. **Color-code by role:**
    - `#dae8fc` blue — external/client (APP, tools)
    - `#d5e8d4` green — data layer (DMA, page tables)
    - `#fff2cc` yellow — queues/buffers (CMDQ, CtrlQ, EQ, Mailbox)
    - `#ffe6cc` orange — gateways/frameworks (aux bus, IOMMU, TCP/IP)
    - `#f8cecc` red — error/alert (RAS, reset)
    - `#f5f5f5` grey — external/neutral (MAMI, IMP, HW)
    - `#e1d5e7` purple — UB core (UBASE, UBUS, UMMU)
11. **`title`** — always set.
12. **Order participants** left-to-right: caller → callee → data store.
13. **Labels ≤40 chars** — use notes for detail.
14. **English only — no Chinese characters.** All PUML content (titles, participant names, message labels, notes, dividers, box labels) MUST be in English. Use English equivalents for Chinese terms (e.g., "Mgmt Plane" not "管控面", "firmware" not "固件"). Chinese is only permitted in the SKILL's interactive prompts to the user — never inside `.puml` files.
15. **CMDQ/CtrlQ are internal to UBASE** — they MUST be declared inside the UBASE `box` group as `queue` type, never as standalone participants outside the box. See `references/ub-puml-ref/ubase-internal-queues.md` for the full constraint and examples.
16. **`box` closed with `end box`, NOT `end`** — `box` groupings use `end box` to close; `alt`/`loop`/`opt`/`par`/`break` use `end`. Mixing them causes parse error "Cannot create group". Every `box` MUST have a matching `end box`.

**Error flow:** `alt` for branches, `[#f8cecc]` for error messages, `note right` for error reason.

> **Need syntax details?** Read `references/ub-puml-ref/puml-syntax.md` for full syntax reference (participants, messages, activation, grouping, notes, styling, box grouping) and common pattern examples.

### Step 3 — Render (Interactive)

After saving the `.puml` file, **ask the user** whether they want to render it to an image. Do NOT render automatically.

**Prompt the user:**

> PUML 文件已生成: `<path>`
> 是否需要渲染为图片？
>
> 1. 本地渲染（推荐）— 离线、安全，需 Java + plantuml.jar
> 2. 在线渲染 — 通过 PlantUML 公共服务器，无需安装；**存在信息安全违规风险，需确认后方可继续**
> 3. 暂不渲染

#### Option 1 — Local Rendering

**First, check environment readiness:**

```bash
# Check Java
java -version 2>&1

# Check plantuml.jar (env var or common paths)
echo "${PUML_JAR:-}"
ls -la "${PUML_JAR:-}" 2>/dev/null
```

**If both Java and JAR are available** — render immediately:

```bash
python -B <this-skill-dir>/scripts/render_puml.py <input.puml> --format png --jar "$PUML_JAR"
```

**If environment is NOT ready** (missing Java and/or JAR) — inform the user what's missing, then ask:

> 本地渲染环境未就绪：
> - Java: ✅/❌ (未安装)
> - plantuml.jar: ✅/❌ (未找到)
>
> 是否需要帮助配置本地渲染环境？
>
> 1. 是 — 我来帮助安装 Java 和下载 plantuml.jar
> 2. 否 — 改用在线渲染
> 3. 否 — 暂不渲染

If user chooses to configure, follow the setup steps in `references/ub-puml-ref/local-render-setup.md`.

#### Option 2 — Online Rendering

**Before rendering, display a warning and ask for explicit confirmation:**

> ⚠️ **信息安全违规风险提醒：**
> 在线渲染会将 PUML 文件内容上传到 PlantUML 公共服务器 (https://www.plantuml.com)。
> 如果图中包含敏感信息（内部接口、架构、业务逻辑等），上传至外部服务器可能构成**信息安全违规**。
>
> 请确认是否继续在线渲染：
>
> 1. 继续渲染 — 我已了解信息安全违规风险，确认内容可安全上传，且当前处于蓝区/绿区网络环境
> 2. 改用本地渲染 — 离线、安全，无需上传
> 3. 取消渲染 — 暂不渲染，仅保留 .puml 源文件
>
> ⛔ **选择"继续渲染"即表示您确认已评估信息安全风险，并对上传内容负责。**

**Compliance gate:**

- If user selects **Option 1 (继续渲染)** — proceed to online rendering.
- If user selects **Option 2 (改用本地渲染)** — switch to local rendering flow (see Option 1 above).
- If user selects **Option 3 (取消渲染)** — **refuse to upload**. Do NOT run the online render command. Inform the user:

> ❌ **在线渲染已取消。**
>
> .puml 源文件已保留，您可后续选择：
> 1. 本地渲染（推荐）— 离线、安全，需 Java + plantuml.jar
> 2. 暂不渲染 — 仅保留 .puml 源文件，后续手动渲染

**Only if user explicitly selects "继续渲染"**, render via server:

```bash
python -B <this-skill-dir>/scripts/render_puml.py <input.puml> --format png
```

**Render command reference:**

```bash
python -B <this-skill-dir>/scripts/render_puml.py <input.puml> [--format png|svg] [--output <path>] [--server <url>] [--jar <path>]
```

Defaults: `--format png`, output alongside input, server `https://www.plantuml.com/plantuml`, `--jar` for local rendering.

### Step 4 — Self-Check

在 Step 2 生成 PUML 源码后执行，无论 Step 3 是否渲染都必须执行。检查项：

- `@startuml`/`@enduml` present
- All `alt`/`loop`/`par`/`opt`/`break` have matching `end`
- All `box` groupings have matching `end box` (NOT `end`) — `box` uses `end box`; `alt`/`loop`/`opt`/`par`/`break` use `end`
- All participants declared with `as` alias; aliases match messages
- `autonumber` present and not duplicated
- UB: participant order APP → aux driver → UBASE → IMP/MAMI → HW
- UB: CMDQ/CtrlQ/EQ use `queue` type
- UB: IMP (CMDQ) vs MAMI (CtrlQ) not confused
- UB: async paths include EQ completion callback
- UB: participants are modules, not functions
- **No Chinese characters** in any PUML content (titles, labels, notes, dividers, box labels) — English only
- **CMDQ/CtrlQ inside UBASE box** — declared as `queue` type within the UBASE `box` group, not standalone
- **Markdown embed uses fenced code block** — when writing to `detailed_design.md` or any `.md`, wrap `@startuml`…`@enduml` in a `` ```plantuml `` (or `` ```puml ``) fenced block; never paste raw `@startuml` (MPE/GitHub only render fenced forms)

> **Full self-check table** with all checks and fixes: read `references/ub-puml-ref/ub-details.md`.

### Step 5 — Review Loop

Show file path to user (text only), ask for feedback. Edit `.puml` in place. After each edit, **repeat Step 3's interactive render prompt** (ask user whether to render, offer local/online options). Loop until approved.

**Rules:**
- Edit in place — no `v1`, `v2` files.
- After each edit, re-run Step 3 interactive render flow — never auto-render.
- Safety valve: after 5 rounds, suggest user edits `.puml` directly.

> **Edit guide** for common user requests (add/remove participant, change message, etc.): read `references/ub-puml-ref/ub-details.md`.

### Step 6 — Final Output

- Ensure `.puml` source and rendered image(s) are saved.
- Report file paths to user.
- Render both PNG+SVG if requested.

**IMPORTANT — Do NOT open image files:** Never use Read or any tool to open PNG/SVG. Report path as text only.

## Common Mistakes

| Mistake | Fix |
|---------|-----|
| Missing `@startuml`/`@enduml` | Add both delimiters |
| Unbalanced `alt`/`loop`/`par` | Ensure matching `end` for each |
| `box` closed with `end` instead of `end box` | `box` groups MUST close with `end box`; only `alt`/`loop`/`opt`/`par`/`break` use `end`. Using `end` for `box` causes "Cannot create group" parse error |
| Reserved chars (`:`, `;`) in labels | Wrap in quotes |
| Alias mismatch | Every alias in messages must match a `participant ... as` declaration |
| >12 participants | Split into multiple diagrams or use `box` grouping |
| No `autonumber` | Always add `autonumber` |
| `skinparam ParticipantPadding` | Use CSS `<style>` block instead |
| **UB: not reading docs** | Read `Documentation/ub/` RST + `references/ub-puml-ref/ub-patterns.md` first |
| **UB: too fine-grained** | Use module-level participants, not functions/files |
| **UB: IMP vs MAMI confused** | IMP=firmware(CMDQ), MAMI=管控面(CtrlQ) |
| **UB: wrong layer order** | APP → aux driver → UBASE → IMP/MAMI → HW |
| **UB: missing EQ callback** | Async ops need EQ completion callback path |
| **UB: incomplete reset** | 4 callbacks: prepare → ELR → done → resource_enabled |
| **Chinese in PUML** | All PUML content must be English — replace Chinese terms with English equivalents (e.g., "管控面" → "Mgmt Plane") |
| **CMDQ/CtrlQ outside UBASE box** | CMDQ and CtrlQ are internal components of UBASE — place them inside the UBASE `box` as `queue` type. See `references/ub-puml-ref/ubase-internal-queues.md` |
| Opening rendered image | LLM cannot view images; report path as text only |

> **Full mistakes table** with all entries: read `references/ub-puml-ref/ub-details.md`.

## Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `PUML_SERVER` | `https://www.plantuml.com/plantuml` | Online render server URL (only used when user explicitly chooses online rendering) |
| `PUML_JAR` | (unset) | Local `plantuml.jar` path; set this to enable local rendering |
| `PUML_FORMAT` | `png` | Default output format |

## Output

- **Success:** `.puml` saved + PNG/SVG rendered (if user opted in); report paths as text.
- **User declined render:** deliver `.puml` only; mention manual render options.
- **Failure:** deliver `.puml` + server URL for manual rendering; if parse error, fix and re-render.
