# 公开导入检查

本次公开提交从 GitHub 仓库初始版本创建。原合并树与历史提交保留在本地，未将带有个人联系方式的历史提交放入公开分支。

- 迁移索引保留了五个来源提交号、时间和主题。移除了姓名、个人邮箱、原始日志及内部路径样本。后续审计按数量汇总相关路径。
- 发布检查仍会拒绝原有内部标签和个人主目录。错误信息不返回被拦截的标签原文。
- 测试报告保留初始成绩、同卷复判、执行状态、耗时和用量。私有评分包、原始答卷、账号信息和工具会话未随仓库分发。

## 本次验证

公开版本通过目录严格校验、27 个技能的检查、测试记录一致性检查及 45 个针对性测试。覆盖安装器、公开元数据、补丁检查、故障排查、渠道校验和交付状态。另用本地历史规则复核了原有三类拒绝条件。

[原合并树的 232 项本地测试及七端历史记录](README.md)单独保留。未对公开提交重跑全量 232 项、在线模型实测或原生构建。

在具备同级评测工作树和公开快照的环境中，可从项目根目录执行以下命令。

```powershell
python -B engines/catalog_validator.py --strict
python -B engines/skill_validator.py skills
python -B docs/testing/verify_records.py
$env:PYTHONPATH = '.;tests'
python -B -m unittest -v test_publication test_installer_7clients test_p01_p02 test_p07_kdebug test_p08_delivery_and_u10 test_p11_evals_and_linkage.TestP11EvalsAndLinkage.test_round4_four_way_knowledge_release_pin_compliance_gate test_round12_delivery test_round13_channels test_round14_channels test_round17_delivery
```
