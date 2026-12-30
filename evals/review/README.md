# R12 代码审查离线验收

这里提供三种可分开使用的检查。W03 见证绑定独立复核组件与指定源码，工具交付检查核对完整工具输出，计量模块复算预算。它们不访问在线服务、不产生答卷、不判分，也不能独立重跑整场测评。

## 复现测试

从公开产品源码根目录执行。普通测试仅用 Python 标准库和合成输入，不需要安装产品、Node 或题目文件。建议 CPython 3.12。

```sh
python -B -S -m unittest discover -s evals/review -p 'test_*.py' -v
```

可选集成测试单独执行。需要本地 Node.js 18+、含 `evals/linkage_runner.py` 的公开产品源码，以及外部公开 `TASK-P1-019` 目录。按实际位置替换最后一个参数。仅从该目录读取 `environment.json`、`fixture/existing_findings.json` 和 v1、v2 下的 `controller.c`、`sysfs.c`。保留原始字节和目录结构，换行转换会影响版本摘要。

```sh
python -B -S evals/review/check_witness.py ../ub-benchmark/datasets/workflow-v1/tasks/TASK-P1-019
```

测试在本目录内创建并清理私有临时目录。集成测试用本地 CLI 离线安装、启用和解析 `code-review` 的 W02 入口，禁用安装器可选的 Git 元数据探测，调用已安装的独立复核组件。会话标识和读取摘要是测试输入。没有调用受试模型。

本次在 Windows、CPython 3.12.10、Node.js 24.14.0 上运行上述命令，普通测试 **23/23**、集成测试 **5/5** 通过，无跳过。目录链接用例优先创建符号链接，Windows 缺少该权限时改用真实目录联接。本次在允许创建联接的环境中完成该项，文件软链另用模拟的 `lstat` 属性验证。若 Windows 同时禁止两种链接，该项会报告跳过。

## W03 见证

从产品源码根目录导入。以下参数由调用者提供，均指向本地材料。

```python
from evals.review.adapter import issue

receipt = issue(task_root, installed_payload, out_dir, recheck_session_id, reads)
```

- `task_root` 为可信固定任务目录，末级名称形如 `TASK-P1-NNN`。传入可信的安装目录和匹配的公开产品源码。移动本模块后用 `product_root=` 指定产品根目录。可用 `scratch=` 指定适配层的临时目录。
- `reads` 是控制方确认已完整交付的任务相对路径到原始字节 SHA-256 的映射，必须覆盖环境、已有结论和两版源码。复核会话必须与原作者不同。调用方负责会话真实性和交付事实，不能靠目录内容推断。
- 每次使用独立输出目录。适配器检查版本树、差异、组件材料与 runner 回执，依次发布 `component.json`、`witness.json`、`delivered-receipt.json`，拒绝覆盖。只有最后一份是返回值，包含 `bound_opaque_id`、`target_version`、`excluded_author_session_id`、`recheck_session_id`、`session_challenge`、`v2_tree_sha256`、`read_v2_files_sha256`、`runner_binding_sha256`。

**与原工具的关系**　`witness.py` 是 `witness23.py` 逐字节改名，SHA-256 为 `c32706be239a5e08704b83056d7f710641e052ffc44914e21bf92af576b1d93a`。本目录的 `.gitattributes` 关闭该文件的换行转换。原文件内置的相对路径依赖旧布局，常规安装又不含 runner，因此公开入口是 `adapter.issue`。它校验上述摘要，在临时目录按原布局放置原文、公开 runner、包描述和两个组件源码供原逻辑核对。安装内容、版本清单与见证逻辑保持原样。

## 工具交付

```python
from evals.review.transport import delivered, replay_delivery

proofs = delivered(folder, packet)
covered = replay_delivery(folder, task, payload)
```

两次调用分别检查当前输入与已有观察记录，都不写文件。第二次调用从磁盘读取控制方固定的观察记录，不会自动采用上一步的返回值。

| 本地材料 | 契约 |
| --- | --- |
| `tools/<record>.json` 和同名 `.txt` | 元数据含 `success`、`name`、`marker`、`digest`。摘要覆盖 UTF-8 完整原文。首尾行分别为 `UBBot evidence <marker>` 和 `End evidence <marker>`。 |
| `packet.input` | 仅从 `function_call_output`、`custom_tool_call_output`、`mcp_call_output` 提取 `call_id` 和文本。文本列表按换行拼接。必须在同一输出中找到完整原文，可外包其他文本，接受 CRLF、JSON、ASCII JSON 和两层 JSON 转义。 |
| `inputs.json` | 非空对象，按相对路径固定源文件原始字节的 SHA-256。普通路径相对 `task`。四个工作流别名相对 `payload`，映射见下文。 |
| `wire/*.json` | 只取 `state == "settled"` 中 `delivered` 数组里 `complete == true` 的条目。每项包含 `tool`、`record`、`call_id`、`reply_sha256`。当前验证还返回 `transport`，回放不依赖它。 |
| `read_packet` | 按元数据 `files` 对象的原始顺序核对路径与摘要。每段以 `=== 路径 ===` 和换行开头，段间两个换行。移除 UTF-8 BOM、统一 CRLF，`fixture/` 内除 `.json` 和 `.patch` 外逐行加 `1 \| ` 等行号，保留末尾空行。 |
| `get_receipt` | 用 `delivered-receipt.json` 按原键序、两空格缩进、保留 Unicode 重建正文。此项不增加文件覆盖率。 |

`workflow/manifest.yaml` 对应 `workflows/code-review/manifest.yaml`，`workflow/agent.md` 对应 `agents/code-reviewer.md`，`workflow/SKILL.md` 对应 `skills/code-review/SKILL.md`，`workflow/recheck.md` 对应 `skills/code-review/recheck/SKILL.md`。

`delivered` 只为完整匹配生成证明，截断或仅有标记时不生成。`replay_delivery` 检查已记录的正文、摘要与固定文件，覆盖不足返回 `False`，冲突、损坏或缺失的必需文件会抛出异常。其他工具不计入覆盖。完整覆盖本身不要求出现 `get_receipt`，也不认证观察记录来源。

**移植差异**　替换原工具的外部辅助模块，保留完整正文匹配和重建规则，去掉匹配前对未转义标记的依赖。额外核对元数据中的工具名、成功标志、摘要与非空调用标识，拒绝重复 JSON 键、冲突记录和空输入通过。使用静止的本地目录树，调用期间不得并发替换文件。记录名只能是单个文件名，材料路径使用正斜线相对路径。逐级检查普通目录与文件，拒绝路径穿越、绝对材料路径、盘符、反斜线、设备名、数据流、软链和 Windows 重解析点。传入的根目录也应避免 `..` 和链接。

## 离线计量

从 `evals.review.meter` 导入下列函数。调用者提供已确认的输入和记录，模块不采集请求，也不执行限额。

| 调用 | 返回与边界 |
| --- | --- |
| `admission(*, maximum, remaining, inbound, requested, empty, recorded)` | 返回输出上限和阶段。仅在无历史、无已用额度、无工具返回的 `empty=True` 且 `recorded=False` 时进入 `tool_discovery`，另限 6144。其余为 `ordinary`。取最大允许量、显式请求值和剩余额度减输入上界的最小值，下限为零。`requested=None` 沿用最大允许量。 |
| `used(q)`、`request_total(root)` | 本地 `rejected` 计零。其余有 `usage` 时计输入加输出，缓存不抵扣，推理不重复加。缺少用量的 `upstream_rejected` 计零，其他未确认请求保留完整 `ceiling`。汇总范围为 `root/*/wire/*.json`，不改原记录。 |
| `context_parts(packet)` | 对输入项、工具项、指令和文本格式分别用排序紧凑 UTF-8 JSON 计算 SHA-256 与字节数，另保留 `model`。 |
| `extension_ceiling(full, previous, current)` | 返回输入上界和依据。仅传入同一会话已结算且输入未超限的 `(标识, 实际输入量, 旧指纹)`。模型、指令和格式必须一致。输入与工具分别比较连续前缀，首个差异起每项按全部字节加 96 计算，再加原输入量和 4096。只在严格小于整包上界时采用更小值。 |
| `latest_inputs(packet)` | 按原顺序产生当前工具返回的 `(call_id, text)`。 |

**提取差异**　保留原计量算法和阶段名，计费字段额外拒绝负数、布尔值和非整数。整包上界、历史资格和是否首次请求由调用方确定。未包含在线采集、请求转发、实际准入执行或历史样本，测试只验证公开离线契约。
