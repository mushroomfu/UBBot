# UBBot

UBBot for UnifiedBus design and development

[预览版工作流更新](docs/releases/preview-workflows.md) · [W01 七端验收](docs/testing/w01.md) · [W02 与 W03 联合评审](docs/testing/review-r12/README.md) · [集成测试与七端测评记录](docs/testing/README.md) · [贡献指南](CONTRIBUTING.md) · [许可说明](LICENSES/README.md)

本仓保留 [mushroomfu/UBBot 的初始 MIT 声明](LICENSES/MIT-mushroomfu.txt)。导入的 UBBot 源码沿用[原项目许可证](LICENSE)及各组件已有的许可声明。

**Unified Bus (UB) AI 协作研发平台** · 目标项目 `openeuler/UBBot`（`sig-WayCa` 专项工作组独立运营，联合 `sig-UnifiedBus` 领域技术评审）

UBBot 面向社区开发者与 UB 内核驱动、用户态组件贡献者，将研发、代码质量评审、故障排查与补丁社区交付组织为可安装、可复现、可追溯的工作流场景包。社区开发者在**无需 UB-SDK 私仓权限、无需内部知识服务、无需实验室板卡、无需安装 Magpie** 的公开环境中即可独立完成并复核公开任务。

## 四个对外工作流入口与五个评测专项

| 入口编号 | 工作流 ID | 职责 | 评测专项 |
|---|---|---|---|
| W01 | `ub-workflow` | 驱动研发：跨仓影响分析、设计、实现、补丁、编译与测试回执 | W01 驱动研发 |
| W02 | `code-review` | 通用代码质量评审（支持普通 Git 项目与 UB 专项规范，只读）；按需调用独立复核 | W02 代码质量评审 + W03 独立复核（按需，无独立顶层入口） |
| W04 | `kdebug` | 故障排查：渐进式证据收集、代码/环境/性能分诊与修复交接 | W04 故障排查 |
| W05 | `community-delivery` | 补丁与社区交付：模板化提交转换、干净基线回放、许可核验、个人 fork→原仓 PR 预览与平台状态判定 | W05 补丁与社区交付 |

## 三渠道安装与七端适配

- **npm 在线安装**：拟定独立组织包 `@ubbot/cli`（组织注册与发布权限确认前，预览版通过 Git 与 Release 离线包交付；首个稳定版 `1.0.0` 必须完成三渠道 21 项验收）
- **Git 源码安装**：`node bin/ubbot.js install --channel git`
- **Release 离线包安装**：`node bin/ubbot.js install --from-release <bundle> --offline`
- **一期支持七个客户端**：
  - 核心全量端（4）：OpenCode、DSH、Codex、Claude Code
  - 兼容端（3）：Zcode、Kimi Code、`agy`

## 试用项目级代码评审

`1.0.0-preview.1` 是预览候选版。四个入口均为 Community，首次安装后需要手动启用。W03 通过代码评审按需触发。客户端适配范围与实际完成的模型测评分别记录，安装或诊断成功不能证明七端行为测评通过。

需要 Node.js 18 或更新版本，解压离线包还需要 `tar`。以下 PowerShell 示例假设当前目录是 Git 源码根目录，目标 Git 项目位于相邻的 `kernel` 目录。将 `$project` 改成实际项目目录。指定临时用户目录可在独立环境检查入口，实际使用时应让客户端与安装器采用同一用户目录。

```powershell
$project = (Resolve-Path ../kernel).Path
node bin/ubbot.js install --channel git --platform all
node bin/ubbot.js enable code-review --project "$project"
node bin/ubbot.js doctor --project "$project"
node bin/ubbot.js catalog --project "$project" --all
node bin/ubbot.js resolve-entry code-review --project "$project" --json
```

最后一条命令检查工作流是否启用，并返回生效版本、工作流清单、Agent 和所需 Skills 的路径。省略 `--project` 时，入口在当前目录向上查找最近的 `.ubbot/project.json`。项目停用了该入口或指定的版本尚未安装时，先解决阻断原因再试。

使用离线包时，在归档所在目录解压，进入解压目录中的 `payload`，将上述安装命令替换为以下命令。启用和诊断时仍使用目标项目的绝对路径。

```powershell
node bin/ubbot.js install --from-release ../../ubbot-release-1.0.0-preview.1-offline.tar.gz --offline --platform all
```

打开目标项目后，尝试让客户端用 `ubbot-code-review` 只读评审最近一次提交，列出依据、影响和未验证项。其他项目应保持自己的设置。要撤销此项目的启用，运行 `node bin/ubbot.js disable code-review --project "$project"`。需要真实编译、模型服务或板卡的操作仍取决于本地环境。

## 目录结构（第 3.2 节）

- `catalog/`：场景索引、稳定 ID、别名、六仓分支配置与版本锁
- `workflows/`：四条工作流清单、阶段协议、模板与样例
- `agents/`：角色定义与最小权限约束
- `skills/`：可复用技能、通用化工具与贡献校验器
- `references/`：UB 模块契约、跨仓 ABI 映射与验证边界
- `engines/`：目录校验、执行回执、跨仓分析、代码审查、排障、交付预览、按需复核与知识客户端
- `installer/`：统一三渠道安装器、七端适配器、版本生命周期与回退
- 源码仓的 `evals/` 包含公开自检夹具、跨流程联动测试与 `U22` 公共接口兼容性基线。
- 源码仓的 `docs/` 包含迁移交接记录、社区治理、例会与版本说明。

## 许可边界

UBBot 主仓新增原创框架、安装器、工具、Agents、工作流定义、通用化 Skills 与文档采用 **MulanPSL-2.0**（见根目录 [LICENSE](LICENSE)）。内核态与用户态业务代码沿用所属社区目标仓及文件路径的既有许可，迁入与第三方内容保留原有许可与署名。详情见 [LICENSES/README.md](LICENSES/README.md) 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 社区协作与反馈

- 公开议题与 PR：AtomGit `openeuler/UBBot`（归属 `sig-WayCa`，详见 [GOVERNANCE.md](GOVERNANCE.md)）
- 邮件列表：`wayca@openeuler.org`
- 公开例会每两周召开，与 `sig-WayCa` 错周安排。详见随包提供的[参与社区与试用反馈](CONTRIBUTING.md#参与社区与试用反馈)。
