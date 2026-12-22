# UBASEPROXY Test Conventions

> ub-ut 公共 skill 在 ubaseproxy 模块的专属注入。UT 沿用 mockcpp + GTest + llt 脚手架，并通过共享远程验证适配器在编译机执行；不得因本机缺少 g++ 而降级为静态生成。脚手架模板详见 ubase `references/ubase/test-conventions.md`（"LLT 脚手架模板"章节）。

## Applies-To
- 语义阶段/子步骤：test.ut-gen / test.mock / test.run / test.coverage / verify.compile
- 任务类型：UT（ubaseproxy 当前无 STC）
- STC status: `not_applicable`。当前没有真实 SUT-driving runner，不生成只能 PASS/SKIP 的伪 STC。

## UT 协议参数（execution_policy）
- `ut_protocol`: `per-case-recompile`（逐 case 全量重编）
- `fix_loop_max`: 10
- `framework`: mockcpp + GTest；UT 直接 `#include` 被测 `.c`
- `coverage_targets`: lcov/gcov 真实输出；`-DENABLE_COVERAGE=ON` 时收集

## 工作区布局（pre-flight 必验）
ubaseproxy UT 在**独立工作目录**（与内核源码树分离），默认 `KERNEL_WORKSPACE/ubaseproxy-ut/`：
```
ubaseproxy-ut/
├── test_plan.json              # Master Controller 状态
└── llt/
    ├── CMakeLists.txt          # 顶层；ENABLE_COVERAGE 选项
    ├── stub/{stub_linux.h, stub_linux.c, linux/...}   # 自包含超头 + 最小 wrapper
    ├── ubaseproxy/{CMakeLists.txt, ut_ubaseproxy.h, ut_*.cpp}
    ├── ut_state/、ut_logs/     # 运行期临时目录，按需创建
```
被测源码经相对路径引用：`llt/ubaseproxy/ut_*.cpp` 内 `#include "../../../kernel/drivers/ub/ubaseproxy/SOURCE_FILE.c"`。
**禁止生成或编译被测源码的修正版副本**。CMake、脚本和 Fix Loop 均不得复制后
`string(REPLACE)`/sed 修改生产 `.c`；原始源码本身无法编译时，记录
`SOURCE_COMPILE_BLOCKER` 并交 develop，不得用测试构建掩盖。


**stub_linux.h 架构铁律**（防级联编译失败，同 ubase）：
- 自包含：直接 include 标准头（stdint/stddef/stdio/stdlib/string），**不** include 其他内核 stub 头
- `stub_linux.c` 实现全部 mockable 函数（默认行为；mockcpp 经 `MOCKER` 运行期覆盖）
- `llt/stub/linux/*.h` 仅 `#ifndef` guard + `#include "stub_linux.h"` + `#endif`
- ubaseproxy 当前 stub 覆盖：auxiliary_bus、device model（devm_kzalloc/dev_set_drvdata/dev_get_drvdata）、bitops（set_bit/test_and_set_bit/test_bit/clear_bit —— **static inline 不可 mock**）、msleep、dev_err/dev_info、current、module 宏、ubase_comm_dev（ubase_adev_com / ubase_adev_fault_log / ubase_update_adev_status / UBASE_ADEV_NAME）

## CMake 依赖（ubase 函数链接）
ubaseproxy 调用 ubase 函数。若被测路径调用的 ubase 函数**未被 stub_linux.c 覆盖**，`llt/ubaseproxy/CMakeLists.txt` 须引入 `UBASE_DRIVER_SRCS`（ubase 驱动 `.c` 列表）并传给 `add_executable`，否则数百 `undefined reference`；链接后须扫描 UT `#include "*.c"` 并从该列表剔除被包含的 `.c`（防 multiple definition，见 `skills/ub-ut/ut-build-conventions.md` "双包含陷阱"）。ubaseproxy 自身多 `.c` 互调可同理定义 `UBASEPROXY_DRIVER_SRCS`。
**例外**：若测试仅调用已 stub 的 ubase 接口（如 `ubase_adev_fault_log`/`ubase_update_adev_status`，见上 stub 覆盖清单），则无需链接 `UBASE_DRIVER_SRCS`——pilot（`<kernel_workspace>/ubaseproxy-ut`，3 TC）即此情形，CMake 只编 `ut_*.cpp` + `stub_linux.c`。

## 命名规则（生成前必校验）
> **与 ubase 命名规则有意不同**：ubase 用「`ut_`+源函数名、`ut_*.cpp`、一函数一测试（场景间 `verify()` 分隔）」；本模块用「场景后缀、`test_*.cpp`、一场景一 `TEST_F`」。两模块共用 mockcpp+GTest+llt 脚手架与构建约定（ubase 篇"LLT 脚手架模板"），但**命名与用例粒度以各自模块的 test-conventions.md 为准**，不得混用。
- 测试函数名：`ut_` + 源函数名 + `_` + 场景名（如 `ut_ubaseproxy_dev_init_success`）
- UT 文件名：`test_` + `{source}.cpp`（如 `test_ubaseproxy_main.cpp`、`test_ubaseproxy_eq.cpp`）
- 测试类名（`DEF_UBASEPROXY_UT_CLASS` 参数）：`{source}_test`（如 `ubaseproxy_dev_test`），`_test` 后缀防 C++ 类名与内核 `struct` 同名冲突
- **一场景一 `TEST_F`**：每条独立路径单独注册，公共构造逻辑放 helper；不得把多个 Path 塞进同一用例，确保 Fixture 每次重置且失败可直接定位。

## ut_ubaseproxy.h

> ⚠️ 本模板待 ubaseproxy 开源后补全 include guard 与 `#include "stub_linux.h"`。

```c
#include <gtest/gtest.h>
#include <mockcpp/mockcpp.hpp>   /* .hpp，不是 .h */
#define DEF_UBASEPROXY_UT_CLASS(name) \
    class name : public ::testing::Test { \
    protected: void SetUp() override {} \
        void TearDown() override { GlobalMockObject::verify(); } \
    }
#define UBASEPROXY_TEST(suite, fn) TEST_F(suite, fn) { fn(); }
```
- `TearDown` 调 `GlobalMockObject::verify()`（每 test 末尾清 mock）。
- `UBASEPROXY_TEST` **必须**展开为 `TEST_F`（见下"测试 oracle"小节），不得展开为 `TEST` 绕过 `SetUp/TearDown`。
- 命名与 `#include` 顺序见 `skills/ub-ut/ut-build-conventions.md`（ubaseproxy 用本头替代 ubase 的 `ut_base.h`）。

## Mock 生命周期（mockcpp）
- `static inline`（bitops 等）不可直接 mock → 用真实 static inline 实现，测后检查 `state` 字段
- `GlobalMockObject::verify()` 清全部 mock：成对 setup/teardown 间不得 verify()；verify() 统一放每场景末尾
- 需要控制的内核 API（devm_kzalloc/msleep/ubase_adev_fault_log/ubase_update_adev_status/auxiliary_driver_register 等）用 `MOCKER(f).stubs().will(...)`；不 mock 时走 stub_linux.c 默认实现
- 原始 C 函数指针不得赋值带捕获 lambda。需要按场景传递数据时，使用
  free/static `trampoline` + 显式全局/fixture context，或
  `MOCKER(function).stubs().will(invoke(trampoline))`。测试专用 `std::function` 状态槽只有在生产侧仍由稳定 `extern "C"` 包装函数转发且每个 Fixture 重置时才安全。

## Unsafe-Stub 路径（不测，mock 前置跳过）
零初化 stub 环境下，下列 ubaseproxy 路径在到达可 mock 边界**前**越界或解引用 → segfault/UB，**不要**为其写测试（pilot 实证）：
- `ubaseproxy_get_ue_ctx`：`mbx_ue_id=0` 时访问 `ue_ctxs[-1]`（越界）
- `ubaseproxy_err`/`ubaseproxy_dbg`/`ubaseproxy_info` 宏：解引用 `proxy_dev->comdev.adev->dev.parent`

处理：① 块注释说明路径为何移除；② mock 前置检查返 false 跳过 unsafe 路径；③ 只测安全路径（风格同 `ubase/test-conventions.md` "Unsafe-Stub 路径"）。

## 测试 oracle 与安全边界
- **每个测试场景必须包含可判定 oracle**：返回值、状态变化、输出数据，或受约束的 mock 调用。
- “只要不崩溃”不是 oracle；禁止保留无 `EXPECT_*`/`ASSERT_*`、无状态检查且无 mock expectation 的场景。
- 禁止主动执行已知数组下溢/越界、非法地址计算等未定义行为；将对应源码缺陷记录为 blocker。
- `UBASEPROXY_TEST(suite, fn)` 必须展开为 `TEST_F(suite, fn)`，确保 Fixture 的
  `SetUp/TearDown` 生效；不得兼容展开为 `TEST` 的旧宏。
- 每个 case 生成后必须运行共享 `ut_quality_gate.py scan`，并在生成、编译、Fix Loop 后复验源码 snapshot。


## runner 调用契约（共享远程验证适配器）

> ⚠️ ubaseproxy 源码未开源，runner 暂保留 `remote_verify.py`；待开源后按模块自有 runner 约定迁移至 `references/ubaseproxy/scripts/`。

manifest 使用 `shared-remote-verification-adapter`，计划文件为
`references/ubaseproxy/remote-verify-plan.yaml`。从内核 workspace 根调用：
```bash
python skills/ub-compile/scripts/remote_verify.py \
  --plan ub-drv-develop/references/ubaseproxy/remote-verify-plan.yaml \
  --workspace KERNEL_WORKSPACE
```
适配器上传原始 `kernel/drivers/ub/ubaseproxy` 与 `ubaseproxy-ut`，在隔离 session
中执行工具链/MockCPP preflight、CMake、全量 ctest，并下载非空
`ubaseproxy-ut/test_report.md`。SSH 配置只从 `UB_REMOTE_VERIFY_SSH_*` 获取；
编译机 mockcpp 安装路径默认 `~/test_tools_backup/mockcpp_install`，可用编译机
环境变量 `UB_MOCKCPP_ROOT` 覆盖（见 plan 中 preflight 与 `-DMOCKCPP_ROOT`）。
`remote.compile.available` 仍表示整包交付编译能力，与本 LLT runner 分离。

## Key-Rules（逐子步骤）
- **test.ut-gen**：per-case-recompile——一次只新增一个 case；每 case 后在编译机编译并运行全部已有 case；通过后才生成下一个。
- **test.mock**：mockcpp + stub_linux.h；bitops static inline 不可 mock，测后查 state 字段。
- **test.run**：共享远程适配器执行 cmake/build/ctest，并回收原始日志和报告。
- **test.coverage**：lcov/gcov 真实输出；未启用报"未收集"，不得编造数字。

## Required-Checks
- [ ] 每次只新增一个 case（per-case 模式）
- [ ] 每轮重编并运行全部 case
- [ ] `test_plan.json` 状态持续外置（pending/in_progress/done/failed/skipped）
- [ ] fix loop 只改测试产物 + stub，**不改被测源码**
- [ ] stub_linux.h 自包含架构正确（pre-flight 已验）
- [ ] runner 工具链 preflight 通过；缺工具时在生成第一个 case 前停止
- [ ] `ut_quality_gate.py scan` 无 finding，所有测试场景均有 oracle 且不依赖 UB
- [ ] `source-snapshot.json` 复验无生产源码新增、删除或修改
- [ ] UT 直接编译原始 `.c`，未生成 patched source；源码缺陷用 `SOURCE_COMPILE_BLOCKER` 报告


## Pitfalls
1. **stub 完整性**：stub 只覆盖 ubaseproxy 当前依赖；首次编译若 `undefined reference` → fix loop 把缺的内核 API 补进 stub_linux.h/.c（不改被测源码）。
2. **bitops 不可 mock**：`set_bit`/`test_and_set_bit` 是 static inline 真实实现；测 probe/remove 的状态转移要检查 `udev->state` 字段，不能 mock bitop。
3. **verify() 清 mock**：成对 init/uninit 间不得 verify()，否则真实依赖运行 → segfault。
4. **禁止 batch 生成**：per-case 模式批量生成会让单编译错阻塞全部 case。
5. **被测源码 bug 不私改**：fix loop 发现的是被测代码问题 → 出报告交 develop，不在 test skill 内改源码。
6. **捕获 lambda**：带捕获 lambda 不能转换成 C 函数指针；改用 trampoline/MockCPP `invoke`。若测试侧用 `std::function` 保存状态，必须由稳定 C 包装函数转发。
7. **无 oracle**：只调用函数或只验证“不崩溃”的 case 必须删除或补充可观测断言。
8. **源码修正版副本**：禁止在 build 目录复制修补 `.c`；这会隐藏生产源码编译缺陷。
9. **Fixture 绕过**：定义了 Fixture 却用 `TEST` 注册会跳过 `TearDown`；统一使用 `TEST_F`。
## Source-file inventory policy
- 枚举 manifest `code_roots` 下全部 `.c`；`code-paths.md` 和 `verification-matrix.md` 明确列出的生命周期、probe/remove、init/exit 路径默认必须 `covered`。
- 使用 `heavy_dependency` 排除时，`exclusion.evidence` 必须指向可复核的 include 链、按值嵌入结构定义或编译诊断；“依赖内核基础设施”“太难 mock”等模糊描述无效。
- 每个 `covered` 文件的 `verification_ids` 必须对应本模块 verification matrix 的 required 项，且日志 evidence 来自声明的 runner。
