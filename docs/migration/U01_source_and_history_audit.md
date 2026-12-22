# U01 来源、唯一 ID、许可与两仓历史核查报告

- 候选总数：`36`（全部 36 项唯一 ID 核对通过）
- 来源入口总数：`54`（全部 54 个入口 Git Blob Object ID 与锁仓提交 100% 一致）
- 许可台账更新：`UBBot_Migration_License_Inventory.csv`（54 行全部完成逐项核查、责任人、原仓补齐项、迁移批次与去向登记）

## UB-SDK 两仓历史核查结论（第 4.3 节）

| 仓库 | 锁定提交 | 历史提交数 | 判定开放方式 | 核查依据 |
|---|---|---:|---|---|
| `ub_sdk/UB-knowledge` | `6e43cc1ed1d9` | 85 | `filtered_public_snapshot` | 历史提交包含后置脱敏提交（如 6113418、1a4d181）及内部 logic 流程卡/内部部署配置，按第 4.3 节不直接公开原始历史，改为从筛选后的快照建立 UB-knowledge-public 公开仓，原历史内部留存。 |
| `ub_sdk/ub-benchmark` | `8019f77d41d9` | 3 | `filtered_public_snapshot` | 仓库 v1.1 历史仅 3 个提交且已将判分包与题面分离（evaluator/ 仅含 README.md），但一期新增 workflow-v1 需严格隔离 15 道隐藏题、phase1_authoring.csv、phase1_subset_50.json 与判分包，因此按第 4.3 节通过受控公开快照导出 dist-public/ub-benchmark-public，并保留 v1.1 完整公开资产。 |

## 一期六仓跟踪分支映射（第 4.5 节）

| 社区仓 | 逻辑分支 | 实际 Git 分支 | 目标仓许可基线（第 5.7 节） |
|---|---|---|---|
| `openeuler/kernel` | `OLK-6.6` | `OLK-6.6` | 驱动 `GPL-2.0+`，`include/uapi/**` `GPL-2.0+ WITH Linux-syscall-note` |
| `openeuler/umdk` | `24.03-LTS-Next` | `master` | 核心库 `MIT`，`src/usock/ums/kmod/**` `GPL-2.0` |
| `openeuler/libcdma` | `24.03-LTS-Next` | `openEuler-24.03-LTS-Next` | 根许可 `MIT`，`kernel_headers/**` 保留 `GPL-2.0+ WITH Linux-syscall-note` |
| `openeuler/libummu` | `24.03-LTS-Next` | `openEuler-24.03-LTS-Next` | 根许可 `MIT`，`kernel_headers/**` 保留 `GPL-2.0+ WITH Linux-syscall-note` |
| `openeuler/ubctl` | `24.03-LTS-Next` | `openEuler-24.03-LTS-Next` | 根许可 `MIT`，`kernel_headers/**` 保留 `GPL-2.0 WITH Linux-syscall-note` |
| `openeuler/ubutils` | `24.03-LTS-Next` | `openEuler-24.03-LTS-Next` | 根许可 `MIT`，`setub/kernel_headers/**` 保留 `GPL-2.0+ WITH Linux-syscall-note` |
