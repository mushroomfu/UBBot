# Mermaid Flowchart 语法参考（活动图）

> 活动图（单模块内部流程/状态转换）使用 **Mermaid flowchart** 语法，直接以 ` ```mermaid ` 代码块嵌入 Markdown。
> GitHub / GitLab / VS Code 原生渲染，无需 Java、无需 plantuml.jar、无需外部工具。
>
> 本文件是活动图的**唯一语法参考**。生成活动图前**必须先读取本文件**，直接套用模板，只替换文字。

## Applies-To
- Skill: `ub-design`（阶段 4 内联活动图生成）
- 图表类型：活动图 / 流程图（flowchart）

## 与时序图的边界

| 维度 | 活动图 | 时序图 |
|------|--------|--------|
| 用途 | 单模块内部流程/状态转换（交互边界=单模块内部） | 跨模块/跨组件交互（必须 ub-puml） |
| 语法 | **Mermaid flowchart**（本文件） | PlantUML sequence（由 `ub-puml` skill 生成） |
| 渲染 | Markdown 原生（GitHub/VS Code） | 需 Java + plantuml.jar 或在线渲染 |
| 生成方式 | agent 内联，不调用 skill | 必须调用 `ub-puml` skill |

## 禁止用法

- 不得用本文件中的 Mermaid 活动图表达 **跨模块/跨组件** 消息时序（判定见 `design-protocol.md` 步骤 4.2.0）。
- 若内容项边界为 `跨模块/跨组件`，agent **必须**改走 `ub-puml`，而不是「先画一张活动图凑合」。

## 基本语法

### 方向

```
flowchart TD    -- 自上而下（常用）
flowchart LR    -- 从左到右
```

### 节点形状

| 写法 | 形状 | 用途 |
|------|------|------|
| `A[文本]` | 矩形 | 动作/步骤 |
| `A{文本}` | 菱形 | 判断/条件 |
| `A([文本])` | 圆角矩形 | 起止（可选，也可直接用矩形） |
| `A((文本))` | 圆形 | 连接点/交叉点 |

### 连线

| 写法 | 含义 |
|------|------|
| `A --> B` | 无标签连线 |
| `A -->|标签| B` | 带标签连线 |
| `A -.-> B` | 虚线连线 |

### 子图（可选，用于分组）

```
subgraph Group Name
    A[Step 1]
    B[Step 2]
end
```

## 标准模板（直接套用，仅替换文字）

### 模板 A：二分支

```mermaid
flowchart TD
    A[Step 1] --> B{Condition?}
    B -->|yes| C[Action A]
    B -->|no| D[Action B]
    C --> E[Final step]
    D --> E
```

### 模板 B：三分支

```mermaid
flowchart TD
    A[Step 1] --> B{Condition A?}
    B -->|yes| C[Action A]
    B -->|no| D{Condition B?}
    D -->|yes| E[Action B]
    D -->|no| F[Action C]
    C --> G[Final step]
    E --> G
    F --> G
```

### 模板 C：提前返回（天然支持，无需反转条件）

```mermaid
flowchart TD
    A[Receive data] --> B{data valid?}
    B -->|no| C[Return -EINVAL]
    B -->|yes| D[Process data]
    D --> E[Return 0]
```

### 模板 D：带循环

```mermaid
flowchart TD
    A[Start] --> B{Has next item?}
    B -->|yes| C[Process item]
    C --> B
    B -->|no| D[Done]
```

## Self-Check

生成活动图后检查以下 3 项：

| Check | What to look for | Fix |
|-------|-----------------|-----|
| 节点 ID 重复 | 同一个 ID 被用于多个节点 | 每个节点用唯一字母/数字（A, B, C...） |
| 连线指向不存在的节点 | `-->` 目标 ID 未定义 | 检查所有连线目标，确保已声明 |
| 节点文本含 `]` 未转义 | 文本中的 `]` 会提前闭合节点 | 用引号包裹：`A["text with ] bracket"]` |

## 常见问题

| 问题 | 原因 | 解决 |
|------|------|------|
| 图不显示 | 用了 `@startuml`/`@enduml` | 活动图用 ` ```mermaid ` 代码块，不用 PlantUML 语法 |
| 连线标签丢失 | `-->` 和 `|` 之间有空格 | 写法：`A -->|label| B`（`|` 紧贴） |
| 节点文本被截断 | 文本含特殊字符（`[`, `]`, `{`, `}`, `"`) | 用引号包裹：`A["text with special chars"]` |
