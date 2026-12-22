# STC Environment Configuration

以下地址仅用于文档示例。执行前请替换为实际测试网络配置。

## 必需环境变量

```bash
# 网络接口
export NETDEV="eth0"
export NETDEV1="eth0"
export NETDEV2="eth1"

# IP地址
export IPADDR="192.0.2.100"
export NETMASK="24"
export TARGET_IP="192.0.2.1"
```

## 可选环境变量

```bash
# IPv6目标地址
export TARGET_IPV6="2001:db8::1"
# VLAN配置
export VLANID="10"
export VLANIP="198.51.100.100"

# MAC地址
export OLDMAC="00:11:22:33:44:55"
export NEWMAC="00:11:22:33:44:56"

# MTU配置
export MTU_DEFAULT="1500"
export MTU_MIN="68"
export MTU_MAX="65535"
export MTU_JUMBO="9000"

# Debugfs路径
export DEBUGFS_PATH="/sys/kernel/debug/ub"
```

## 环境变量验证

### 检查脚本
```bash
#!/bin/bash
# 验证所有必需的环境变量

required_vars=(
    "NETDEV"
    "NETDEV1"
    "NETDEV2"
    "IPADDR"
    "NETMASK"
    "TARGET_IP"
)

missing_vars=()
for var in "${required_vars[@]}"; do
    if [ -z "${!var}" ]; then
        missing_vars+=("$var")
    fi
done

if [ ${#missing_vars[@]} -gt 0 ]; then
    echo "Error: Missing required environment variables:"
    printf ' - %s\n' "${missing_vars[@]}"
    exit 1
fi

echo "All required environment variables are set"
```

### Python验证函数
```python
import os

def validate_environment_variables():
    """验证所有必需的环境变量"""
    required_vars = [
        "NETDEV",
        "NETDEV1",
        "NETDEV2",
        "IPADDR",
        "NETMASK",
        "TARGET_IP"
    ]

    missing_vars = []
    for var in required_vars:
        if var not in os.environ:
            missing_vars.append(var)

    if missing_vars:
        raise ValueError(f"Missing required environment variables: {', '.join(missing_vars)}")

    return True

def get_environment_variables():
    """获取所有环境变量"""
    return {
        "NETDEV": os.environ.get("NETDEV", "eth0"),
        "NETDEV1": os.environ.get("NETDEV1", "eth0"),
        "NETDEV2": os.environ.get("NETDEV2", "eth1"),
        "IPADDR": os.environ.get("IPADDR", "192.0.2.100"),
        "NETMASK": os.environ.get("NETMASK", "24"),
        "TARGET_IP": os.environ.get("TARGET_IP", "192.0.2.1"),
        "TARGET_IPV6": os.environ.get("TARGET_IPV6", "2001:db8::1"),
        "VLANID": os.environ.get("VLANID", "10"),
        "VLANIP": os.environ.get("VLANIP", "198.51.100.100"),
        "OLDMAC": os.environ.get("OLDMAC", "00:11:22:33:44:55"),
        "NEWMAC": os.environ.get("NEWMAC", "00:11:22:33:44:56"),
        "MTU_DEFAULT": os.environ.get("MTU_DEFAULT", "1500"),
        "MTU_MIN": os.environ.get("MTU_MIN", "68"),
        "MTU_MAX": os.environ.get("MTU_MAX", "65535"),
        "MTU_JUMBO": os.environ.get("MTU_JUMBO", "9000"),
        "DEBUGFS_PATH": os.environ.get("DEBUGFS_PATH", "/sys/kernel/debug/ub")
    }
```

## 环境变量使用示例

### 在验证命令中使用
```bash
# 正确：使用环境变量
ip link set ${NETDEV} up
ip addr add ${IPADDR}/${NETMASK} dev ${NETDEV}
ping -c 4 ${TARGET_IP}

# 错误：硬编码
ip link set eth0 up
ip addr add 192.0.2.100/24 dev eth0
ping -c 4 192.0.2.1
```

### 在Python脚本中使用
```python
import os
import subprocess

def execute_test_command():
    """执行测试命令"""
    netdev = os.environ["NETDEV"]
    ipaddr = os.environ["IPADDR"]
    netmask = os.environ["NETMASK"]

    # 使用环境变量
    cmd = f"ip link set {netdev} up"
    subprocess.run(cmd, shell=True, check=True)

    cmd = f"ip addr add {ipaddr}/{netmask} dev {netdev}"
    subprocess.run(cmd, shell=True, check=True)
```

## 环境变量文档

### NETDEV
- **说明**: 主网络接口名称
- **示例**: eth0, enp0s3
- **用途**: 指定测试的网络接口

### IPADDR
- **说明**: 测试接口的IP地址
- **示例**: 192.0.2.100
- **用途**: 配置网络接口IP地址

### NETMASK
- **说明**: 子网掩码
- **示例**: 24 (相当于255.255.255.0)
- **用途**: 配置子网掩码

### TARGET_IP
- **说明**: 目标IP地址
- **示例**: 192.0.2.1
- **用途**: 用于连通性测试

### VLANID
- **说明**: VLAN ID
- **示例**: 10
- **用途**: 配置VLAN

### MTU_DEFAULT
- **说明**: 默认MTU值
- **示例**: 1500
- **用途**: 配置网络接口MTU

## env.sh.template (部署环境变量配置模板)

```bash
#!/bin/bash
# STC 执行环境变量配置
# 使用方式: source env.sh
# 用户根据目标环境修改以下变量

# 网络接口
export NETDEV="eth0"
export NETDEV1="eth0"
export NETDEV2="eth1"

# IP地址
export IPADDR="192.0.2.100"
export NETMASK="24"
export TARGET_IP="192.0.2.1"
export TARGET_IPV6="2001:db8::1"

# VLAN配置
export VLANID="10"
export VLANIP="198.51.100.100"

# MAC地址
export OLDMAC="00:11:22:33:44:55"
export NEWMAC="00:11:22:33:44:56"

# MTU配置
export MTU_DEFAULT="1500"
export MTU_MIN="68"
export MTU_MAX="65535"
export MTU_JUMBO="9000"

# Debugfs路径
export DEBUGFS_PATH="/sys/kernel/debug/ub"

echo "STC environment variables loaded"
```
