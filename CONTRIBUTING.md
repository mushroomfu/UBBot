# 贡献指南（CONTRIBUTING）

欢迎向 `openeuler/UBBot` 贡献工作流、Skills、客户端适配器、公开自检样例与文档。

## 参与社区与试用反馈

可以通过 AtomGit 的 `openeuler/UBBot` 公开议题参与讨论，也可以直接向 `wayca@openeuler.org` 发邮件。仓库入口尚未开放时请使用邮件列表。专项工作组在 `sig-WayCa` 下每两周召开公开例会，领域问题邀请 `sig-UnifiedBus` 参与。

反馈安装问题时，请提供版本、渠道、系统、客户端与最小复现步骤。反馈工作流问题时，请补充入口名称、预期行为、实际结果及未验证项。提交诊断记录前请移除本地个人路径、私有仓地址和凭据。公开协作流程见[社区治理](GOVERNANCE.md)。

## 1. 仓库边界

- **工作流、Agents、公共 Skills、模块契约与安装器**：提交至 `openeuler/UBBot`
- **Wiki、知识卡、源码证据与检索/MCP 服务**：提交至 `ub_sdk/UB-knowledge`
- **公开评测框架、评分规则与公开题**：提交至 `ub_sdk/ub-benchmark`

## 2. 提交流程与分级审核（第 8.2.1 节）

1. 所有修改采用 **个人 fork 工作分支 → 原仓 PR → 分级评审 → Committer 合入** 流程，禁止直接推送 `master`。
2. 按影响范围执行分级评审：
   - **普通变更**：对应模块或场景负责人评审；
   - **公共组件变更**：公共组件负责人与受影响调用方负责人联合评审；
   - **跨模块变更**：相关模块负责人联合评审并分别记录结论。
3. PR 描述须列明目标分支、变更目的、受影响模块与调用方、最小可复现样例、实际验证结果及未验证项。

## 3. AI 辅助贡献声明

遵循 openEuler 社区 `ai-coding-assistants.md` 规范：使用 AI 辅助生成的代码或文档提交须在 Commit Message 与 PR 说明中披露所用工具、模型与提示意图，不虚构作者或签署链（`Signed-off-by`）。

## 4. 本地准入自检

以下检查供源码仓贡献者提交 PR 前执行。离线安装包不包含完整测试目录。

```powershell
# 1. 目录清单、ID 唯一性、依赖与许可边界校验
python -B engines/catalog_validator.py --strict

# 2. Skill 格式、大小写敏感文件名与嵌套参考校验
python -B engines/skill_validator.py skills

# 3. 完整单元测试与兼容基线回归
python -B -m unittest discover -s tests -v
```

## 5. 外部通用工具说明

`skill-vetter`、`skill-creator`（Apache-2.0）、`self-improving-agent`（真实声明名 `self-improvement`）登记于 `catalog/external-tools.yaml` 作为贡献者参考指引，不复制到 UBBot 全局安装目录中，避免覆盖客户端内置工具或与本地 `.knowledge` 生命周期冲突。
