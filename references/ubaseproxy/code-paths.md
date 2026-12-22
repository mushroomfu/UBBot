# UBASEPROXY Code Paths

## Applies-To
- develop.implement / review

| 文件 | 职责 | 联动要求 |
|---|---|---|
| `drivers/ub/ubaseproxy/ubaseproxy_main.c` | module init/exit、probe/remove、driver id表 | 修改生命周期时同步测试 |
| `drivers/ub/ubaseproxy/Kconfig` | 模块配置和依赖 | 父级Kconfig必须source |
| `drivers/ub/ubaseproxy/Makefile` | 对象和include规则 | 父级Makefile必须加入目录 |
| `drivers/ub/Kconfig` | 父级配置入口 | 新模块可被配置系统发现 |
| `drivers/ub/Makefile` | 父级编译入口 | CONFIG开关与子目录一致 |

## Required-Checks
- [ ] 修改位于manifest声明的code root
- [ ] Kconfig和Makefile上下级联动完整
- [ ] include路径不使用跨模块相对路径