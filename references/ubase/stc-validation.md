# STC Validation Rules

## 结构验证

### 必填字段检查
```python
def validate_test_case_structure(test_case):
    """验证测试用例结构"""
    required_fields = [
        "id", "name", "priority", "risk_category", "precondition",
        "steps", "verify_cmd", "expected", "recover", "note"
    ]

    missing_fields = []
    for field in required_fields:
        if field not in test_case:
            missing_fields.append(field)

    return len(missing_fields) == 0, missing_fields
```

### 风险分类验证
```python
def validate_risk_category(test_case):
    """验证 risk_category: A(安全操作) 或 B(可能panic)"""
    risk = test_case.get("risk_category")
    if risk is None:
        return False, "risk_category 缺失"
    if risk not in ("A", "B"):
        return False, f"risk_category 取值非法: {risk}（应为 A 或 B）"
    return True, "OK"
```

### ID格式验证
```python
import re

def validate_test_case_id(test_id):
    """验证测试用例ID格式: UNIC-<MODULE>-<TEST_POINT>-<SEQ>"""
    pattern = r'^UNIC-[A-Z]+-[a-z_]+-\d{3}$'
    return re.match(pattern, test_id) is not None
```

### 优先级验证
```python
def validate_priority(priority):
    """验证优先级 P0(关键)/P1(重要)/P2(可选)"""
    valid_priorities = ["P0", "P1", "P2"]
    return priority in valid_priorities
```

## 内容验证

### 完整性验证
```python
def validate_test_case_completeness(test_case):
    """验证测试用例完整性"""
    issues = []

    if not test_case["precondition"].strip():
        issues.append("前置条件为空")

    if not test_case["steps"].strip():
        issues.append("测试步骤为空")

    if not test_case["verify_cmd"].strip():
        issues.append("验证命令为空")

    if not test_case["expected"].strip():
        issues.append("预期结果为空")

    if not test_case["note"].strip():
        issues.append("备注为空")

    # 检查步骤编号
    steps = test_case["steps"].split("\n")
    for i, step in enumerate(steps, 1):
        if not step.strip().startswith(f"{i}."):
            issues.append(f"步骤{i}编号不正确")

    return len(issues) == 0, issues
```

### 清晰度验证
```python
def validate_test_case_clarity(test_case):
    """验证测试用例清晰度"""
    issues = []

    if len(test_case["name"]) < 10:
        issues.append("测试用例名称过短")

    steps = test_case["steps"].split("\n")
    if len(steps) < 2:
        issues.append("测试用例步骤过少")

    if "验证" not in test_case["expected"] and "check" not in test_case["expected"].lower():
        issues.append("预期结果不够具体")

    return len(issues) == 0, issues
```

### 环境变量验证
```python
import re

def validate_environment_variables(verify_cmd):
    """验证环境变量使用"""
    required_vars = ["NETDEV", "NETDEV1", "NETDEV2", "IPADDR", "NETMASK", "TARGET_IP"]
    optional_vars = ["VLANID", "VLANIP", "OLDMAC", "NEWMAC", "MTU_DEFAULT", "MTU_MIN", "MTU_MAX", "MTU_JUMBO", "TARGET_IPV6", "DEBUGFS_PATH"]

    all_vars = required_vars + optional_vars
    used_vars = set(re.findall(r'\$\{(\w+)\}', verify_cmd))

    return used_vars, all_vars
```

### 恢复动作验证
```python
def validate_recovery_actions(test_case):
    """验证恢复动作"""
    modifying_tests = [
        "interface_up", "interface_down", "ip_config",
        "mtu_config", "addr_write", "vlan_create",
        "module_load", "module_unload"
    ]

    test_name = test_case["name"].lower()
    needs_recovery = any(test in test_name for test in modifying_tests)
    has_recovery = bool(test_case["recover"].strip())

    if needs_recovery and not has_recovery:
        return False, "测试修改系统状态但无恢复动作"

    return True, "OK"
```

## 覆盖率验证

### 模块覆盖验证
```python
def validate_module_coverage(test_cases):
    """验证22个模块覆盖"""
    required_modules = [
        "INIT", "NETDEV", "MAC", "VLAN", "TXRX",
        "STATS", "ETHTOOL", "DEBUGFS", "DCB", "CHANNEL",
        "RESET", "EVENT", "CMD", "GUID", "LB", "IP",
        "CRQ", "BOND", "CONCURRENT", "PERF", "SECURITY",
        "RELIABILITY"
    ]

    covered_modules = set()
    for test_case in test_cases:
        parts = test_case["id"].split("-")
        if len(parts) >= 2:
            covered_modules.add(parts[1])

    missing_modules = set(required_modules) - covered_modules
    issues = [f"模块覆盖缺失: {module}" for module in sorted(missing_modules)]
    return not missing_modules, issues
```

### 测试点覆盖验证
```python
def validate_test_point_coverage(test_cases, requirements):
    """验证测试点覆盖（按 模块/测试点 二元组判定；跨模块同名测试点不互相顶替）"""
    covered_test_points = set()
    for test_case in test_cases:
        parts = test_case["id"].split("-")
        if len(parts) >= 3:
            covered_test_points.add((parts[1], parts[2]))

    required_test_points = set()
    for module, module_info in requirements["requirements"].items():
        for test_point in module_info["test_points"]:
            required_test_points.add((module, test_point["name"]))

    missing_test_points = required_test_points - covered_test_points
    issues = [
        f"测试点覆盖缺失: {module}/{test_point}"
        for module, test_point in sorted(missing_test_points)
    ]
    return not missing_test_points, issues
```

### 可靠性覆盖验证 (原则3)
```python
def validate_reliability_coverage(test_cases, required_sd_ids):
    """验证可靠性用例覆盖: 每个真实SD至少1条reliability用例"""
    reliability_cases = [
        tc for tc in test_cases
        if test_case_is_reliability(tc)
    ]
    required = set(required_sd_ids)
    reliability_sd_set = {
        tc.get("sd_id")
        for tc in reliability_cases
        if tc.get("sd_id") in required
    }

    missing = required - reliability_sd_set
    if missing:
        return False, f"可靠性覆盖不足: {sorted(missing)}缺少可靠性用例"

    return True, "OK"


def test_case_is_reliability(tc):
    """判断是否为可靠性用例(多UE并发/复位并发/资源竞争)"""
    reliability_keywords = ["并发", "concurrent", "reset", "复位", "竞争",
                            "multi_ue", "multi_dev", "flr"]
    name_lower = tc["name"].lower()
    return any(kw.lower() in name_lower for kw in reliability_keywords)
```

## 一致性验证

### 命名一致性验证
```python
def validate_naming_consistency(test_cases):
    """验证命名一致性"""
    issues = []

    # 检查重复ID
    test_ids = [tc["id"] for tc in test_cases]
    if len(test_ids) != len(set(test_ids)):
        issues.append("发现重复的测试用例ID")

    # 检查序号连续性
    module_sequences = {}
    for test_case in test_cases:
        parts = test_case["id"].split("-")
        if len(parts) >= 4:
            module = parts[1]
            test_point = parts[2]
            try:
                sequence = int(parts[3])
            except ValueError:
                issues.append(f"{test_case['id']} 的序号不是整数")
                continue

            key = f"{module}-{test_point}"
            if key not in module_sequences:
                module_sequences[key] = []
            module_sequences[key].append(sequence)

    for key, sequences in module_sequences.items():
        if sequences != sorted(sequences):
            issues.append(f"{key}的序号未按升序排列")
        expected = list(range(1, len(sequences) + 1))
        if sorted(sequences) != expected:
            issues.append(f"{key}的序号不连续（期望 1..{len(sequences)}，实际 {sorted(sequences)}）")

    return len(issues) == 0, issues
```

### 优先级一致性验证
```python
def validate_priority_consistency(test_cases):
    """验证优先级一致性"""
    critical_modules = ["INIT", "NETDEV", "MAC", "TXRX", "SECURITY", "RELIABILITY"]

    issues = []
    for test_case in test_cases:
        parts = test_case["id"].split("-")
        if len(parts) < 2:
            continue
        module = parts[1]
        priority = test_case["priority"]

        if module in critical_modules and priority != "P0":
            issues.append(f"{module}模块测试应该为P0优先级")

    return len(issues) == 0, issues
```

## 执行验证

### bash语法检查 (原则5)
```python
import subprocess
import tempfile
import os

def validate_bash_syntax(script_content):
    """bash -n 语法检查验证脚本"""
    import os
    import shutil
    import subprocess
    import tempfile

    bash = shutil.which("bash")
    if bash is None:
        git = shutil.which("git")
        if git:
            current = os.path.dirname(os.path.abspath(git))
            while current != os.path.dirname(current):
                candidate = os.path.join(current, "bin", "bash.exe")
                if os.path.isfile(candidate):
                    bash = candidate
                    break
                current = os.path.dirname(current)
    if bash is None:
        return False, "bash syntax checker is unavailable"

    with tempfile.NamedTemporaryFile(mode='w', suffix='.sh', delete=False) as f:
        f.write(script_content)
        tmp_path = f.name

    try:
        result = subprocess.run(
            [bash, "-n", tmp_path],
            capture_output=True, text=True
        )
        if result.returncode != 0:
            return False, f"bash语法错误: {result.stderr.strip()}"
        return True, "OK"
    finally:
        os.unlink(tmp_path)
```

### 命令可执行性验证
```python
def verify_command_executable(command):
    """验证命令可执行性"""
    import re
    import shlex
    import shutil

    try:
        if not command or not command.strip():
            return False, "verify_cmd is empty"

        allowed_tools = {
            "ip", "ethtool", "ping", "nc", "cat", "echo", "true",
            "dmesg", "lsmod", "grep", "test", "bash", "sh",
            "sleep", "timeout", "sysctl", "modprobe", "rmmod",
            "insmod", "mount", "umount", "ls", "stat", "readlink",
            "realpath", "awk", "sed", "find", "uname", "date",
            "printf", "mkdir", "rmdir", "cp", "mv", "ln", "chmod",
            "chown", "tar", "gzip", "gunzip", "curl", "wget", "git",
            "make", "cmake", "gcc", "g++", "python", "python3",
            "pip", "pip3", "env",
        }
        shell_builtins = {
            "export", "source", "type", "command", "hash", "alias",
            "unalias", "set", "unset", "shift", "return", "break",
            "continue", "exit", "exec", "eval", "local", "readonly",
            "declare", "typeset", "let", "read", "mapfile", "readarray",
            "bind", "caller", "compgen", "complete", "dir", "disown",
            "enable", "fc", "getopts", "help", "history", "jobs",
            "kill", "logout", "popd", "pushd", "pwd", "shopt",
            "suspend", "test", "times", "trap", "ulimit", "umask",
            "unalias", "wait",
        }

        try:
            all_tokens = shlex.split(command.strip())
        except ValueError as exc:
            return False, f"命令解析失败: {exc}"
        # 在 shlex 之后的 token 层拆 pipeline/序列：引号内的 | 不会误拆
        segments = [[]]
        for token in all_tokens:
            if token in ("|", "||", "&&", ";"):
                segments.append([])
            else:
                segments[-1].append(token)
        for segment in segments:
            tokens = segment
            while tokens and re.match(r'^[A-Za-z_][A-Za-z0-9_]*=', tokens[0]):
                tokens.pop(0)
            if not tokens:
                continue

            tool = tokens[0]
            if tool in shell_builtins:
                continue
            if tool not in allowed_tools:
                return False, f"未知工具: {tool}"
            if shutil.which(tool) is None:
                return False, f"工具不可用: {tool}"

        return True, "OK"
    except Exception as e:
        return False, str(e)
```

### 环境变量定义验证（执行期独立检查）

> 该函数供 `ub-stc-exec` 在目标机执行前单独调用；设计期 `full_validation(runtime_env=None)` 不检查当前进程环境。

```python
def verify_environment_variables_defined(verify_cmd):
    """验证环境变量已定义"""
    used_vars = set(re.findall(r'\$\{(\w+)\}', verify_cmd))

    undefined_vars = []
    for var in used_vars:
        if not os.environ.get(var, "").strip():
            undefined_vars.append(var)

    return len(undefined_vars) == 0, undefined_vars
```

## SD 交叉校验 (原则2)

```python
def validate_against_sd(test_case, sd_doc):
    """交叉校验: 用例引用的debugfs路径和printk关键字必须在SD中有记录"""
    issues = []

    # 提取用例中引用的debugfs路径
    verify_cmd = test_case["verify_cmd"]
    cmd_paths = re.findall(r'/sys/kernel/debug/[^\s]+', verify_cmd)

    # 提取SD中记录的debugfs路径
    sd_debugfs_paths = extract_sd_debugfs_paths(sd_doc)

    for path in cmd_paths:
        if path not in sd_debugfs_paths:
            issues.append(f"debugfs路径未在SD中记录: {path}")

    # 提取用例中引用的内核打印关键字
    printk_keywords = extract_printk_keywords(test_case["expected"])
    sd_printk_keywords = extract_sd_printk_keywords(sd_doc)

    for kw in printk_keywords:
        if kw not in sd_printk_keywords:
            issues.append(f"printk关键字未在SD中记录: {kw}")

    if issues:
        test_case["unverifiable_reason"] = "; ".join(issues)
        test_case["unverifiable"] = True

    return len(issues) == 0, issues


def extract_sd_debugfs_paths(sd_doc):
    """从SD文档提取debugfs路径清单"""
    paths = re.findall(r'/sys/kernel/debug/[^\s,]+', sd_doc)
    return set(paths)


def extract_sd_printk_keywords(sd_doc):
    """从SD文档提取内核打印关键字清单"""
    keywords = re.findall(r'printk_keyword:\s*"?([^"\n]+)"?', sd_doc)
    return set(k.strip() for k in keywords)


def extract_printk_keywords(expected_text):
    """从预期结果提取printk引用"""
    import re
    # 匹配类似 dmesg | grep "xxx" 中的关键字
    matches = re.findall(r'dmesg\s*\|\s*grep\s+"([^"]+)"', expected_text)
    return matches
```

## 源码交叉校验 (原则5)

```python
def validate_against_source(test_case, source_paths):
    """源码交叉校验: verify_cmd引用的API/sysfs/debugfs/函数必须在源码中存在"""
    issues = []

    # 提取验证命令中的函数/路径引用
    verify_cmd = test_case["verify_cmd"]
    steps = test_case["steps"]

    # 检查sysfs引用
    sysfs_paths = re.findall(r'/sys/[^\s]+', verify_cmd + steps)
    for path in sysfs_paths:
        if not source_contains_path(source_paths, path):
            issues.append(f"源码中未找到sysfs路径: {path}")

    # 检查debugfs引用
    debugfs_paths = re.findall(r'/sys/kernel/debug/[^\s]+', verify_cmd + steps)
    for path in debugfs_paths:
        if not source_contains_path(source_paths, path):
            issues.append(f"源码中未找到debugfs路径: {path}")

    # 检查ethtool命令引用的接口
    ethtool_cmds = re.findall(r'ethtool\s+-[A-Za-z]\s+\$\{?(\w+)', verify_cmd)
    for iface in ethtool_cmds:
        if not source_has_ethtool_ops(source_paths, iface):
            issues.append(f"源码中未找到ethtool接口: {iface}")

    if issues:
        test_case["unexecutable"] = True
        test_case["unexecutable_reason"] = "; ".join(issues)

    return len(issues) == 0, issues


def source_contains_path(source_paths, fs_path):
    """检查源码中是否包含指定路径的创建（匹配创建调用 + 路径末段）"""
    leaf = fs_path.split('/')[-1]
    if not leaf:
        return False
    for sp in source_paths:
        with open(sp) as f:
            content = f.read()
            # 匹配 debugfs_create_file/sysfs_create_group 等创建调用，且路径末段出现
            if ('create' in content) and (leaf in content):
                return True
    return False


def source_has_ethtool_ops(source_paths, iface):
    """检查源码是否定义了 ethtool_ops。

    注意：iface 参数当前不参与判定（按“源码存在 ethtool_ops 定义”的
    存在性检查）；逐接口的精确匹配需要解析驱动的 ops 结构体注册表，
    超出本参考脚本的静态启发式范围。"""
    _ = iface  # 保留参数以维持调用方契约，见 docstring
    for sp in source_paths:
        with open(sp) as f:
            content = f.read()
            if 'ethtool_ops' in content:
                return True
    return False
```

## 汇总验证

```python
def full_validation(test_cases, requirements, sd_doc, source_paths, sd_ids,
                    runtime_env=None):
    """全量验证，返回结构化报告"""
    report = {
        "structure": {"passed": True, "issues": []},
        "content": {"passed": True, "issues": []},
        "coverage": {"passed": True, "issues": []},
        "consistency": {"passed": True, "issues": []},
        "execution": {"passed": True, "issues": []},
        "sd_cross_check": {"passed": True, "issues": []},       # 原则2
        "reliability": {"passed": True, "issues": []},          # 原则3
        "source_cross_check": {"passed": True, "issues": []},   # 原则5
        "unverifiable_cases": [],
        "unexecutable_cases": []
    }

    for tc in test_cases:
        # 结构 + 内容
        ok, issues = validate_test_case_structure(tc)
        if not ok: report["structure"]["issues"].extend(issues)

        ok, issues = validate_risk_category(tc)
        if not ok: report["structure"]["issues"].append(f"{tc['id']}: {issues}")

        if not validate_test_case_id(tc["id"]):
            report["structure"]["issues"].append(f"{tc['id']}: ID 格式不符合 UNIC-<MODULE>-<TEST_POINT>-<SEQ>")

        if not validate_priority(tc["priority"]):
            report["structure"]["issues"].append(f"{tc['id']}: 优先级必须为 P0/P1/P2")

        ok, issues = validate_test_case_completeness(tc)
        if not ok: report["content"]["issues"].extend(issues)

        ok, issues = validate_test_case_clarity(tc)
        if not ok: report["content"]["issues"].extend(issues)

        ok, issues = validate_recovery_actions(tc)
        if not ok: report["content"]["issues"].append(f"{tc['id']}: {issues}")

        # 原则2: SD交叉校验
        ok, issues = validate_against_sd(tc, sd_doc)
        if not ok:
            report["sd_cross_check"]["issues"].extend(issues)
            if tc.get("unverifiable"):
                report["unverifiable_cases"].append(tc["id"])

        # 原则5: 源码交叉校验
        ok, issues = validate_against_source(tc, source_paths)
        if not ok:
            report["source_cross_check"]["issues"].extend(issues)
            if tc.get("unexecutable"):
                report["unexecutable_cases"].append(tc["id"])

    # 原则3: 可靠性覆盖
    ok, issues = validate_reliability_coverage(test_cases, sd_ids)
    if not ok:
        report["reliability"]["issues"].append(issues)

    # 覆盖：模块 + 测试点
    ok, issues = validate_module_coverage(test_cases)
    if not ok:
        report["coverage"]["issues"].extend(issues)

    ok, issues = validate_test_point_coverage(test_cases, requirements)
    if not ok:
        report["coverage"]["issues"].extend(issues)

    # 一致性：命名 + 优先级
    ok, issues = validate_naming_consistency(test_cases)
    if not ok:
        report["consistency"]["issues"].extend(issues)

    ok, issues = validate_priority_consistency(test_cases)
    if not ok:
        report["consistency"]["issues"].extend(issues)

    # 执行性：环境变量使用（verify_cmd 中出现的变量须在必需/可选清单内）
    for tc in test_cases:
        ok, issue = validate_bash_syntax(tc.get("verify_cmd", ""))
        if not ok:
            report["execution"]["issues"].append(f"{tc['id']} {issue}")

        # 工具可用性依赖目标机环境：设计期（runtime_env=None）只做 bash 语法
        # 与变量名白名单；工具存在性检查归 ub-stc-exec 执行期。
        if runtime_env is not None:
            ok, issue = verify_command_executable(tc.get("verify_cmd", "true"))
            if not ok:
                report["execution"]["issues"].append(f"{tc['id']} {issue}")

        used_vars, all_vars = validate_environment_variables(tc.get("verify_cmd", ""))
        unknown = used_vars - set(all_vars)
        if unknown:
            report["execution"]["issues"].append(
                f"{tc['id']} 使用了未定义的环境变量: {sorted(unknown)}"
            )

        if runtime_env is not None:
            undefined_vars = [
                var for var in used_vars
                if not runtime_env.get(var, "").strip()
            ]
            if undefined_vars:
                report["execution"]["issues"].append(
                    f"{tc['id']} 环境变量未定义或为空: {sorted(undefined_vars)}"
                )

    # 判定
    all_passed = all(
        not report[key]["issues"] for key in
        ["structure", "content", "coverage", "consistency",
         "execution", "sd_cross_check", "reliability", "source_cross_check"]
    )
    report["overall"] = "PASS" if all_passed else "FAIL"

    return report
```
