# <Module> Test Conventions

> 覆盖通用 workflow 的测试设计、生成、执行与验证。模块不适用的子步骤必须明确标记，不能用空实现伪装成功。

## Applies-To
- 阶段：test.ut-gen / test.stc / test.mock / verify.compile / verify.run / verify.coverage / verify.perf
- 任务类型：全部

## Load-When
- 测试设计、生成、执行、覆盖率或性能验证任一步骤

## Key Rules
- **test.ut-gen**：声明框架、目录、命名、场景拆分与增量验证方式；每个场景必须有可判定 oracle。
- **test.stc**：必须驱动真实 SUT，并至少包含一个可触发失败的 failure oracle。只能 PASS/SKIP、没有 SUT 或无法失败的套件标记 `not_applicable`，记录原因，不生成伪 STC。
- **test.mock**：声明 mock 机制与生命周期。面向 C 的 stub 状态必须保持 POD/可零初始化，不嵌入非平凡 C++ 标准库对象。
- **verify.compile**：声明 local 或 remote runner，并与 `_manifest.verification.runner` 一致；禁止使用 `-w` 隐藏全部告警。
- **verify.run / coverage**：声明运行命令、通过判据、失败日志和真实覆盖率产物。
- **verify.perf**：声明性能基准；不适用时标记 `not_applicable`。
- 测试必须针对原始生产源码；不得在构建阶段改写源码，也不得用静态测试库隐藏生产 `.c` 的真实编译问题。

## Source File Inventory
`test_plan.json` 使用唯一的 `source_file_inventory` 数组；不要另建 `excluded_files` 双重数据源。

```json
{
  "path": "relative/source.c",
  "disposition": "covered",
  "test_files": ["tests/ut/test_source.cpp"],
  "case_ids": ["TC001"],
  "verification_ids": ["required-check-id"],
  "evidence": ["tests/logs/test_source.txt"]
}
```

- 计划阶段允许 `planned`；最终 `--require-complete` 门禁只允许 `covered` 或 `excluded`。
- `covered` 必须提供现存 `test_files`、`case_ids`、`verification_ids` 和原始日志 `evidence`。
- `excluded` 使用 `exclusion: {code, reason, evidence}`。通用 code 为 `generated`、`hardware_only`、`heavy_dependency`、`not_applicable`、`platform_glue`、`third_party`；模块识别判据和证据要求写在模块 reference。
- `verification_ids` 必须映射到 `verification-matrix.md` 的 required 检查，不能用“存在测试文件”代替行为验证。
## Source Defects
发现生产源码缺陷时，不得在测试侧修补或保留依赖未定义行为的用例。对应 case 使用 `source_bug` 状态，并记录：
- `source_path` 与位置；
- `symptom` 与最小复现输入；
- `evidence`（编译错误、断言或运行日志）；
- `owner: develop` 与后续处理说明。

## Required Checks
- [ ] 每个 required verification 的 `expected_artifacts` 真实产出。
- [ ] 每个完成的测试都有真实编译、运行和原始日志证据。
- [ ] `source_bug` 条目字段完整，且没有被测试侧补丁掩盖。
- [ ] STC 能触发失败；否则已标记 `not_applicable`。
- [ ] 覆盖率数字来自真实工具输出。

## Pitfalls
- 本地缺少编译环境时跳过验证：必须使用声明的 remote runner。
- 用 `-w`、源码副本或静态生产源码库制造绿色构建：必须阻断。
- 在 C 兼容 stub 中使用 `std::map`、`std::mutex` 等非 POD 状态：零初始化或释放时可能产生未定义行为。

## Examples
- 提供一个独立测试场景及对应编译、运行、失败日志命令；示例不得包含模块专属地址或凭据。
