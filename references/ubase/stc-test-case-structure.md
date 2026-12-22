# STC Test Case Structure

## 基础结构
```json
{
    "id": "UNIC-<MODULE>-<TEST_POINT>-<SEQ>",
    "name": "Test case description",
    "priority": "P0|P1|P2",
    "risk_category": "A|B",
    "precondition": "Preconditions for test execution",
    "steps": "Detailed test steps",
    "verify_cmd": "Command to verify results (with env vars)",
    "expected": "Expected results",
    "recover": "Recovery actions to clean up",
    "note": "Additional notes"
}
```

## 字段说明

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| id | string | 是 | 测试用例唯一标识 |
| name | string | 是 | 测试用例名称 |
| priority | string | 是 | 优先级（P0/P1/P2） |
| risk_category | string | 是 | A(安全操作) 或 B(可能panic) |
| precondition | string | 是 | 前置条件 |
| steps | string | 是 | 测试步骤 |
| verify_cmd | string | 是 | 验证命令（B类末尾必须echo ALIVE） |
| expected | string | 是 | 预期结果（B类仅描述存活条件） |
| recover | string | 键必填（B类允许空值） | 恢复动作（B类失败时系统可能不可用） |
| note | string | 是 | 备注 |

## Excel列定义

| 列名 | 宽度 | 说明 |
|------|------|------|
| ID | 45 | 测试用例ID |
| Name | 32 | 测试用例名称 |
| Priority | 10 | P0/P1/P2（P0红色粗体） |
| Risk | 8 | A(绿色底色)/B(红色底色) |
| Precondition | 40 | 测试前置条件 |
| Steps | 35 | 详细测试步骤 |
| Verify CMD | 55 | 验证命令 |
| Expected | 40 | 预期结果 |
| Recover | 30 | 恢复动作 |
| Note | 45 | 附加说明 |

Excel 文件包含两个 Sheet：
- **`<NAME>_STC`**: 测试用例明细页，含自动筛选和冻结首行，A类绿底/B类红底
- **Summary**: 统计页，含总数/P0-P2/A-B/模块分布

## 生成规则

### 步骤编号
- 步骤必须编号
- 格式: "1. xxx", "2. xxx", "3. xxx"
- 步骤序号必须连续

### 环境变量使用
- 验证命令必须使用环境变量
- 格式: `${VARIABLE_NAME}`
- 不能硬编码设备名、IP地址等

### 恢复动作
- 修改系统状态的测试必须有恢复动作
- 恢复动作应该能将系统恢复到测试前状态
- 恢复动作应该与测试步骤对应
- B 类测试（可能 panic）恢复动作可为空——系统可能已不可用

### 风险分类 (P9)

**A 类（安全操作）**：
- 操作不会导致内核 panic/挂死
- verify_cmd 标准格式，验证具体结果
- expected 描述具体预期输出
- 例：insmod/rmmod 正常路径、dmesg 检查、sysfs 读取

**B 类（可能 panic）**：
- 操作涉及并发竞争、快速加载卸载、异常路径
- verify_cmd 末尾必须包含 `echo ALIVE`
- expected 仅描述存活条件："循环全部完成，echo ALIVE 输出"
- recover 可为空（失败时系统可能不可用）
- 判定规则：ALIVE → PASS；无输出/挂死 → FAIL
- run_stc.sh 中 B 类用例之间需 sleep 2s 缓冲

**ALIVE 模式**：
```bash
# B 类用例标准末尾
<risky_operation> && echo ALIVE || echo ALIVE
# 无论操作成功与否，只要能执行到 echo 就证明内核未死
```
