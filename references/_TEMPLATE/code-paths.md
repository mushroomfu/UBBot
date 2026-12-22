# <Module> Code Paths

## Applies-To
- 语义阶段/子步骤：develop.implement
- 任务类型：feature / bugfix

## Load-When
- 开发阶段定位"改哪个文件"时

## Key-Rules（文件 → 职责）
| 文件 | 职责 | 常改场景 |
|---|---|---|
| `<path/foo.c>` | <职责> | <什么需求改这里> |
| `<path/bar.c>` | <职责> | <...> |

## Required-Checks
- [ ] 变更落在 `_manifest.code_roots` 范围内
- [ ] 新增文件已加入 Makefile/Kconfig

## Pitfalls
- <如：改了 X 必须同步改 Y，否则编译/运行不一致>

## Examples
- <一个典型需求 → 涉及哪几个文件的改动清单>
