# puml-sequence-diagram — UB 专用 PlantUML 时序图生成技能

## 概述

`puml-sequence-diagram` 是一个面向 **UB (UnifiedBus) 内核驱动开发** 的 Claude Code Skill，用于自动生成 PlantUML (PUML) 格式的时序图。它分析用户描述、UB 驱动源码或 UB 架构文档，提取参与者及其时序交互，生成 `.puml` 源文件并渲染为 PNG/SVG 图片。

本技能专为 UB 子系统开发量身定制，覆盖 UBASE、UBUS、UMMU、CDMA、UDMA、UBFI、FWCTL、URMA/IPoURMA 等模块，内置 UB 架构领域知识、参与者命名规范和 12 种常见交互模式模板。

## 目录结构

```
ub-drv-develop/
├── references/
│   └── ub-puml-ref/                   # 按需加载的详细参考文档（共享目录）
│       ├── puml-syntax.md             # PUML 完整语法参考 + 通用模式模板
│       ├── ub-patterns.md             # UB 专用交互模式 PUML 模板（CMDQ/CtrlQ/Reset 等）
│       ├── ub-details.md              # 完整自检表、评审循环编辑指南、完整错误清单
│       ├── ubase-internal-queues.md   # CMDQ/CtrlQ 内部队列分组规则
│       └── local-render-setup.md      # 本地渲染环境配置指南
└── skills/
    └── ub-puml/
        ├── SKILL.md                   # 技能定义文件（核心工作流+规范）
        ├── README.md                  # 本文件
        └── scripts/
            └── render_puml.py         # PlantUML 渲染脚本（服务器/本地 JAR 双模式）
```

> **上下文优化：** SKILL.md 只保留每次绘图必需的核心信息。详细语法、UB 模式模板、自检/错误清单等放入 `references/ub-puml-ref/` 目录（仓库根相对路径），由 LLM 按需读取，避免每次触发技能时加载全部内容。
>
> **注意：** UB 架构参考文档（RST 格式）不内置于技能目录中，而是直接从内核源码树的 `Documentation/ub/` 路径读取，确保文档始终与项目保持同步。

## 核心设计

### 1. 三层架构

技能由三个层次组成，各层职责清晰分离：

```
┌─────────────────────────────────────────────────────────┐
│                    SKILL.md (指令层, <400行)              │
│  YAML front-matter (触发条件) + Markdown (核心工作流/规范) │
├─────────────────────────────────────────────────────────┤
│              references/ub-puml-ref/ (按需加载层)          │
│  puml-syntax.md   — PUML 完整语法 + 通用模式模板          │
│  ub-patterns.md   — UB 专用交互模式 PUML 模板             │
│  ub-details.md    — 完整自检表/评审指南/错误清单          │
├─────────────────────────────────────────────────────────┤
│     Documentation/ub/ (领域知识层，来自内核源码树)         │
│  UB 架构参考文档，按模块组织的 RST 文件                    │
├─────────────────────────────────────────────────────────┤
│            scripts/render_puml.py (工具层)                │
│  PlantUML 编码 + 渲染脚本（服务器/本地 JAR）               │
└─────────────────────────────────────────────────────────┘
```

| 层次 | 文件 | 职责 | 加载时机 |
|------|------|------|----------|
| **指令层** | `SKILL.md` | 触发条件、6 步工作流核心逻辑、UB 架构概览/模块摘要、参与者约定、风格规范、关键错误清单 | 每次触发技能时自动加载 |
| **按需加载层** | `../references/ub-puml-ref/*.md` | PUML 完整语法参考、UB 交互模式 PUML 模板、完整自检表/评审编辑指南/错误清单 | LLM 按需读取（不确定语法时、绘制 UB 流程时、自检/评审阶段） |
| **领域知识层** | `Documentation/ub/**/*.rst` | 内核源码树中的 UB 架构文档，包含各模块的功能描述、架构图、交互通道说明 | 生成 UB 相关时序图前，LLM 读取对应模块文档 |
| **工具层** | `scripts/render_puml.py` | 将 `.puml` 文本编码为 PlantUML 服务器格式（deflate + 自定义 base64），通过 HTTP 请求渲染为 PNG/SVG，或使用本地 `plantuml.jar` 渲染 | Step 3 渲染阶段调用 |

### 2. 模块粒度原则

本技能的核心设计原则是 **模块粒度** — 时序图中的每个参与者代表一个**模块**或**外部系统边界**（如 UBASE、UNIC、UDMA、MAMI、IMP、HW），而非单个函数或文件。当用户请求某个模块的时序图时，图聚焦于**该模块与其他模块之间的交互**，模块内部细节默认省略，除非用户明确要求。

### 3. UB 专用参与者约定

SKILL.md 中定义了 UB 组件到 PlantUML 参与者类型的映射规范：

| UB 组件 | 参与者类型 | 别名 | 说明 |
|---------|-----------|------|------|
| 应用/用户 | `actor` | `APP` | 用户态应用 |
| 辅助驱动 (unic, udma, cdma) | `participant` | 模块名 | 上层辅助总线设备驱动 |
| UBASE / UBUS / UMMU | `participant` | 模块名 | UB 核心驱动 |
| MAMI (管控面) | `participant` | `MAMI` | 经 **CtrlQ** 通道交互 |
| IMP (固件) | `participant` | `IMP` | 经 **CMDQ** 通道交互 |
| HW (芯片) | `participant` | `HW` | 芯片内部细节省略 |
| CMDQ / CtrlQ / EQ | `queue` | 队列名 | UB 中的各类队列 |

### 4. UB 交互模式模板

SKILL.md 内置 12 种 UB 常见交互模式列表，其中 8 种（CMDQ、CtrlQ、Aux Bus Probe、Reset/RAS、CDMA、FWCTL、Hot-Plug）的完整 PUML 模板存放在 `../references/ub-puml-ref/ub-patterns.md` 中按需加载：

1. CMDQ 命令流 — 辅助驱动 → UBASE → IMP
2. CtrlQ 消息流 — 辅助驱动 → UBASE → MAMI
3. Mailbox 配置 — 辅助驱动 → UBASE mailbox → IMP
4. 事件队列 (EQ) 流 — HW → EQ 中断 → UBASE → 辅助驱动回调
5. Reset 流程 — UBUS RAS → ub_error_handlers (prepare → ELR → done → enabled)
6. RAS 错误处理 — HW → APEI → UBUS → 驱动 → 恢复
7. 热插拔流程 — HW button → UBUS → 电源控制 → sysfs
8. 辅助总线 Probe — UBASE → auxiliary_device register → driver probe
9. CDMA/UDMA 数据通路 — APP → U-DMA → K-DMA → UBASE → HW → 完成事件
10. UMMU 地址翻译 — 设备 DMA → UMMU → TECT → TCT → 页表
11. FWCTL 调试查询 — ubctl → ioctl → ub_fwctl → UBASE → IMP
12. UE2UE 通信 — UE 驱动 → UBASE → MAMI → 目标 UE 驱动

### 5. 颜色编码规范

| 颜色 | 色值 | 语义 |
|------|------|------|
| 蓝色 | `#dae8fc` | 外部/客户端（APP、用户工具） |
| 绿色 | `#d5e8d4` | 数据层（DMA 内存、页表） |
| 黄色 | `#fff2cc` | 队列/缓冲区（CMDQ、CtrlQ、EQ、Mailbox） |
| 橙色 | `#ffe6cc` | 网关/框架（辅助总线、IOMMU、TCP/IP） |
| 红色 | `#f8cecc` | 错误/告警路径（RAS、reset） |
| 灰色 | `#f5f5f5` | 外部/中立系统（MAMI、IMP、HW） |
| 紫色 | `#e1d5e7` | UB 核心驱动（UBASE、UBUS、UMMU） |

## 渲染脚本设计

`scripts/render_puml.py` 支持两种渲染模式：

### 服务器模式（默认，零安装）

将 PUML 文本经 deflate 压缩 + PlantUML 自定义 base64 编码后，拼接为 URL 发送 HTTP GET 请求，将返回的图片二进制写入文件。

```
.puml 文本 → UTF-8 编码 → deflate 压缩 → PlantUML base64 → HTTP GET → PNG/SVG
```

### 本地 JAR 模式（离线/敏感项目）

调用 `java -jar plantuml.jar` 本地渲染，适用于内网或敏感代码环境。

### 命令行接口

```bash
python -B render_puml.py <input.puml> [options]

选项：
  --format png|svg      输出格式（默认: png）
  --output PATH         输出路径（默认: 与输入同名换扩展名）
  --server URL          服务器地址（默认: https://www.plantuml.com/plantuml）
  --jar PATH            本地 JAR 路径，启用本地渲染

环境变量（优先级低于 CLI 参数）：
  PUML_SERVER           服务器地址
  PUML_JAR              本地 JAR 路径
  PUML_FORMAT           默认输出格式
```

## 工作流

SKILL.md 定义了标准的 6 步工作流：

```
Step 1: 分析     — 确定信息来源（用户描述/代码/文档/UB流程），提取参与者、消息、分组、注释
                   ↓ 若涉及 UB 组件，先读取 Documentation/ub/ 对应 RST 文档
Step 2: 生成     — 按规范编写 .puml 文件（autonumber + skinparam + 语义参与者 + 颜色编码）
Step 3: 渲染     — 调用 render_puml.py 生成 PNG/SVG
Step 4: 自检     — 检查 PUML 语法（@startuml/enduml 配对、alt/end 配对、别名一致性等）
Step 5: 评审循环  — 报告文件路径，按用户反馈迭代修改并重新渲染
Step 6: 交付     — 确认 .puml 源文件和图片均已保存
```

## 关键设计决策

| 决策 | 理由 |
|------|------|
| 使用 PlantUML 公共服务器作为默认渲染方式 | 零安装，仅需 python + curl，降低使用门槛 |
| 内置 UB 架构文档而非运行时搜索 | ~~已改为从内核源码树 `Documentation/ub/` 读取~~，确保 LLM 在生成时能获取准确的模块名、交互通道、调用顺序，避免臆测。文档随项目更新，无需手动同步 |
| 模块粒度原则 | 避免函数级时序图过于繁杂，保持图的可读性；符合 UB 架构的分层设计 |
| CMDQ 用 `queue` 类型，IMP 用 `participant` | 语义区分：CMDQ 是消息队列通道，IMP 是处理消息的固件实体 |
| 不使用 `skinparam ParticipantPadding` | 新版 PlantUML 会发出 deprecation 警告，改用 CSS `<style>` 块 |
| LLM 不读取渲染后的图片 | LLM 无法查看图片内容，仅报告文件路径由用户自行打开 |
| 5 轮迭代安全阀 | 防止无限修改循环，5 轮后建议用户直接编辑 .puml 文件 |
| SKILL.md 控制在 400 行 + ../references/ub-puml-ref/ 按需加载 | 节省上下文窗口：核心工作流和 UB 架构概览始终加载，详细语法/模板/自检表仅在需要时读取 |

## 环境变量配置

```bash
# ~/.bashrc 或项目 .env
export PUML_SERVER="https://www.plantuml.com/plantuml"    # 渲染服务器
# export PUML_JAR="/opt/plantuml/plantuml.jar"             # 本地 JAR（可选）
# export PUML_FORMAT="svg"                                  # 默认输出格式
```

## 依赖

| 依赖 | 用途 | 必需 |
|------|------|------|
| `python3` | 运行渲染脚本 | 是 |
| `curl` / `urllib` | 服务器模式 HTTP 请求 | 是（服务器模式） |
| `java` | 本地 JAR 渲染 | 否（本地模式） |
| `plantuml.jar` | 本地渲染 | 否（本地模式） |

## 维护指南

### 添加新的 UB 模块文档

UB 架构文档已迁移至内核源码树的 `Documentation/ub/` 路径，新增模块文档请直接在内核源码中维护：

1. 在 `Documentation/ub/<module>/` 下创建 `index.rst` 和 `<module>.rst`
2. 在 `Documentation/ub/index.rst` 的 toctree 中添加条目
3. 在 `SKILL.md` 的 "Reference Documentation" 表格中添加一行

### 添加新的 UB 交互模式模板

1. 在 `../references/ub-puml-ref/ub-patterns.md` 末尾添加新的 PUML 代码块
2. 在 `SKILL.md` 的 "Key UB Interaction Patterns" 列表中添加条目
3. 确保模板遵循模块粒度原则和参与者命名规范

### 更新渲染脚本

`render_puml.py` 是自包含的 Python 3 脚本，仅使用标准库（`argparse`、`zlib`、`urllib`、`subprocess`），无第三方依赖。修改时保持零依赖原则。
