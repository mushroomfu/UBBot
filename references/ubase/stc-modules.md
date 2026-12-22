# STC Modules Reference

## UNIC 模块定义

本文件定义所有 UNIC 模块及其元数据，供所有子技能引用。

### 模块列表

| 模块ID | 模块名称 | 描述 | 优先级 | 源文件 |
|--------|----------|------|--------|--------|
| INIT | 初始化 | 驱动初始化和资源管理 | P0 | unic_main.c, unic_dev.c |
| NETDEV | 网络设备 | 网络设备管理和配置 | P0 | unic_netdev.c |
| MAC | MAC地址 | MAC地址管理 | P0 | unic_mac.c |
| VLAN | VLAN | VLAN功能 | P1 | unic_vlan.c |
| TXRX | 收发路径 | 数据传输和接收 | P0 | unic_tx.c, unic_rx.c |
| STATS | 统计 | 统计信息 | P1 | unic_stats.c |
| ETHTOOL | Ethtool | Ethtool接口 | P1 | unic_ethtool.c |
| DEBUGFS | Debugfs | Debugfs接口 | P2 | unic_debugfs.c |
| DCB | DCB | 数据中心桥接 | P2 | unic_dcbnl.c |
| CHANNEL | 通道 | 通道管理 | P0 | unic_channel.c |
| RESET | 复位 | 复位功能 | P0 | unic_reset.c |
| EVENT | 事件 | 事件处理 | P1 | unic_event.c |
| CMD | 命令 | 命令通信 | P0 | unic_cmd.c |
| GUID | GUID | GUID功能 | P2 | unic_guid.c |
| LB | 环回 | 环回功能 | P1 | unic_lb.c |
| IP | IP功能 | IP相关功能 | P1 | unic_ip.c |
| CRQ | CRQ | CRQ功能 | P1 | unic_crq.c |
| BOND | 绑定 | 绑定功能 | P2 | unic_bond.c |
| CONCURRENT | 并发 | 并发测试 | P1 | - (跨模块) |
| PERF | 性能 | 性能测试 | P1 | - (跨模块) |
| SECURITY | 安全 | 安全测试 | P0 | - (跨模块) |
| RELIABILITY | 可靠性 | 可靠性测试 | P0 | - (跨模块) |

### 模块依赖关系

```
INIT -> 无依赖
NETDEV -> INIT
MAC -> INIT
VLAN -> NETDEV, MAC
TXRX -> NETDEV, MAC, CHANNEL
STATS -> TXRX
ETHTOOL -> NETDEV, STATS
DEBUGFS -> INIT
DCB -> NETDEV
CHANNEL -> INIT
RESET -> INIT
EVENT -> INIT
CMD -> INIT
GUID -> INIT
LB -> NETDEV
IP -> NETDEV
CRQ -> INIT
BOND -> NETDEV, IP
CONCURRENT -> NETDEV, MAC, VLAN
PERF -> TXRX
SECURITY -> NETDEV, MAC, VLAN
RELIABILITY -> INIT, NETDEV, TXRX
```

### Python 依赖定义

```python
MODULE_DEPENDENCIES = {
    "INIT": [],
    "NETDEV": ["INIT"],
    "MAC": ["INIT"],
    "VLAN": ["NETDEV", "MAC"],
    "TXRX": ["NETDEV", "MAC", "CHANNEL"],
    "STATS": ["TXRX"],
    "ETHTOOL": ["NETDEV", "STATS"],
    "DEBUGFS": ["INIT"],
    "DCB": ["NETDEV"],
    "CHANNEL": ["INIT"],
    "RESET": ["INIT"],
    "EVENT": ["INIT"],
    "CMD": ["INIT"],
    "GUID": ["INIT"],
    "LB": ["NETDEV"],
    "IP": ["NETDEV"],
    "CRQ": ["INIT"],
    "BOND": ["NETDEV", "IP"],
    "CONCURRENT": ["NETDEV", "MAC", "VLAN"],
    "PERF": ["TXRX"],
    "SECURITY": ["NETDEV", "MAC", "VLAN"],
    "RELIABILITY": ["INIT", "NETDEV", "TXRX"]
}

MODULE_SOURCE_FILES = {
    "INIT": ["unic_main.c", "unic_dev.c"],
    "NETDEV": ["unic_netdev.c"],
    "MAC": ["unic_mac.c"],
    "VLAN": ["unic_vlan.c"],
    "TXRX": ["unic_tx.c", "unic_rx.c"],
    "STATS": ["unic_stats.c"],
    "ETHTOOL": ["unic_ethtool.c"],
    "DEBUGFS": ["unic_debugfs.c"],
    "DCB": ["unic_dcbnl.c"],
    "CHANNEL": ["unic_channel.c"],
    "RESET": ["unic_reset.c"],
    "EVENT": ["unic_event.c"],
    "CMD": ["unic_cmd.c"],
    "GUID": ["unic_guid.c"],
    "LB": ["unic_lb.c"],
    "IP": ["unic_ip.c"],
    "CRQ": ["unic_crq.c"],
    "BOND": ["unic_bond.c"],
    "CONCURRENT": [],
    "PERF": [],
    "SECURITY": [],
    "RELIABILITY": []
}

CRITICAL_MODULES = ["INIT", "NETDEV", "MAC", "TXRX", "SECURITY", "RELIABILITY"]
REQUIRED_MODULES = [
    "INIT", "NETDEV", "MAC", "VLAN", "TXRX", "STATS", "ETHTOOL",
    "DEBUGFS", "DCB", "CHANNEL", "RESET", "EVENT", "CMD", "GUID",
    "LB", "IP", "CRQ", "BOND", "CONCURRENT", "PERF", "SECURITY", "RELIABILITY"
]
```

### 模块分类

#### 核心模块 (P0)
- INIT, NETDEV, MAC, TXRX, CHANNEL, RESET, CMD, SECURITY, RELIABILITY

#### 功能模块 (P1)
- VLAN, STATS, ETHTOOL, EVENT, LB, IP, CRQ, CONCURRENT, PERF

#### 扩展模块 (P2)
- DEBUGFS, DCB, GUID, BOND
