# 独立核验接口

该接口执行只读计算。输入沿用 `ubbot-facts/v1`，如需复核，请同时提供真实材料、初次检查的完整 ticket 和模型实际提交的 proposal。它不代写模型结论、引用、报告或补丁。标准输出仅包含核验状态、输入和计算绑定摘要、冲突字段名及范围说明。delivery 始终为空。程序成功退出只表示检查运行完成。

1. 从可信采集源读取 request，包括 subject、revision、operation、records。每份材料有 id、role、revision、source。当前版本每个必需角色仅有一份。默认解析 source 中的 JSON。需另传 value 时，应先独立验证转写，supplied_count 只统计转写记录，不证明内容正确。
2. 以原材料调用 `ubbot verify-facts code-review --project <项目> --json`，从标准输入读取 JSON。保存返回的 metadata.ticket。对照复核时从原始采集端重新读取 request，连同 ticket、proposal 提交。proposal 为模型已给出的 fields 和 evidence。初次检查不接收提案，材料或回执变化时阻断。
3. 查看 metadata.audit.rechecked、compared、conflicts 和 requires_review。冲突不得自动修正。原文、执行器反馈、客户端终稿、正式判分各自保存。计算过程只使用公开输入，禁止将私有检查、参考答案或判分结果交给受试进程。

| 入口 | 操作 | 必需材料 |
|---|---|---|
| code-review | compare | change |
| code-review | recheck、observations | implementation、observations |
| kdebug | recovery | policy、trials |
| ub-workflow | candidates | change |
| community-delivery | gate | transitions、events |

整数子集是有界有符号 32 位运算，最多六轴、131072 个输入点。无法证明完整规格、范围越界及歧义输入不得作为业务通过。复核子进程不具有评审授权。排障试验记录来自显式输入或真实取回的观测。W04 的公开预检只检查实验描述，不执行命令。W02、W03、W04 沿用原提交字段，不得把 self_check 复制为作答内容。程序不返回隐藏评分结果。
