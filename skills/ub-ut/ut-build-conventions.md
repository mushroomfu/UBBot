<!-- lint-allow: module-terms — 本文件的职责是"哪个 UT 模式适用哪些模块"的跨模块对照
     （mockcpp+llt vs GTest 用户态 vs KUnit）+ pilot 实证记录，模块名是内容本身，非知识泄漏。 -->
# UT Build Conventions（共享）— mockcpp + GTest + llt

> UB 内核驱动 UT 的**跨模块共享构建约定**。ub-ut 公共 skill 驱动 Master Controller 循环；本文件给出 mockcpp+GTest+llt 脚手架的构建细节与坑位（pilot ubaseproxy 实测验证 + fanghaiqing llt 范本提炼）。**模块专属**（驱动路径、特定 stub 函数、runner 契约、**测试命名与用例粒度规则**——各模块口径不同，如 ubase「一函数一测试」vs ubaseproxy「一场景一 TEST_F」）在各模块 `references/<module>/test-conventions.md`；本文件只放共享部分。
>
> **适用范围**：本文件覆盖 **mockcpp+GTest+llt** 模式（ubase / ubaseproxy 共用，UT `#include` 被测 `.c`；ummu 仅轻依赖文件可复用，见"重依赖驱动"节）。**GTest 用户态独立测试**（cdma、ubus）与 **KUnit**（udma 推荐、ummu 主用）构建差异较大，见各模块 `test-conventions.md`。

## Applies-To
- 语义阶段/子步骤：test.ut-gen / test.mock / test.run / test.coverage / verify.compile
- 适用模块：所有用 mockcpp+GTest+llt 做 UT 的 UB 内核驱动（ubase/ubaseproxy；ummu 仅轻依赖文件）

## Load-When
- 建/改 llt 脚手架、配 CMakeLists、UT 编译失败进 fix loop

## 框架与依赖
- **mockcpp**：预装（服务器 `~/test_tools_backup/mockcpp_install`，按环境调整）。头 `<mockcpp/mockcpp.hpp>`（**注意是 .hpp**，不是 .h），静态库 `lib/libmockcpp.a`。提供 `MOCKER(f).stubs().will(...)`、`GlobalMockObject::verify()`、`returnValue(...)`、`invoke(...)`。
- **gtest**：系统 `/usr/lib64/libgtest.so` + `libgtest_main.so`（或 FetchContent release-1.12.1）。
- **语言**：C++17 + C11。被测驱动 `.c` 经 UT `#include` 当 C++ 编译（见坑位）。

## CMakeLists 模式
- **每个 UT 一个独立可执行**：每个 `ut_<src>.cpp` `#include` 自己测的 `.c`，单独 `add_executable`。多 UT 共享驱动源时，扫 `#include "*.c"` 从共享驱动列表剔除被 #include 的 `.c`（防 multiple definition——fanghaiqing ubase 模式）。
- **driver `.c` 列入共享驱动列表**（如 `UBASE_DRIVER_SRCS`），但被某 UT `#include` 的 `.c` 须从该列表剔除（防 multiple definition）；最终 `add_executable` 只含 `ut_*.cpp` + `stub_linux.c` + 剔除后的共享驱动源。
- **禁止源码修正版副本**：不得用 `file(READ)` + `string(REPLACE` + `file(WRITE)`、sed 或脚本复制并修补被测 `.c`；原始源码编译失败应报告 `SOURCE_COMPILE_BLOCKER`。
- `target_include_directories`: `<driver dir>` + `../stub` + `<mockcpp_install>/include`。
- `target_link_libraries`: `<mockcpp_install>/lib/libmockcpp.a` + `gtest` + `gtest_main` + `pthread` + `dl`。
- **`-fpermissive`**（C 驱动当 C++ 编译，见坑位 1）；`--coverage` 选项（gcov）。
- 范本（pilot 验证）：
  ```cmake
  function(add_ubaseproxy_ut name)
      add_executable(${name} ${name}.cpp ../stub/stub_linux.c)
      target_include_directories(${name} PRIVATE ${DRIVER_DIR} ../stub ${MOCKCPP_DIR}/include)
      target_link_libraries(${name} ${MOCKCPP_DIR}/lib/libmockcpp.a gtest gtest_main pthread dl)
      add_test(NAME ${name} COMMAND ${name})
  endfunction()
  add_ubaseproxy_ut(ut_ubaseproxy_dev)
  ```

## ut_base.h
```c
#include <gtest/gtest.h>
#include <mockcpp/mockcpp.hpp>   /* .hpp，不是 .h */
#define DEF_UBASE_UT_CLASS(name) \
    class name : public ::testing::Test { \
    protected: void SetUp() override {} \
        void TearDown() override { GlobalMockObject::verify(); } \
    }
#define UBASE_TEST(suite, fn) TEST_F(suite, fn) { fn(); }
```
- `TearDown` 调 `GlobalMockObject::verify()`（每 test 末尾清 mock）。
- Fixture 测试统一使用 `TEST_F`；不得让注册宏展开为 `TEST` 绕过 `SetUp/TearDown`。

## UT .cpp include 顺序（关键，坑位 2）
mockcpp 头用 `current` 作成员名；stub 把 `current` 定义成宏。**必须**：
```cpp
#include "ut_base.h"          /* 1. mockcpp 先（current 未定义时解析） */
#ifdef current
#undef current
#endif
extern "C" {
#include "ubaseproxy_dev.h"   /* 2. → stub_linux.h（定义 current）+ 驱动头 */
#include "ubaseproxy_dev.c"   /* 3. 被测 .c（C 当 C++ 编译） */
}
```
顺序反了 → mockcpp `IncrementStub` 的 `current(startValue)` 被宏展开 → `expected '{' before '('`。

## stub_linux.h 架构（自包含超头）
- **自包含**：直接 include 标准头（stdint/stddef/stdio/stdlib/string），**不** include 其他内核 stub 头。
- `stub_linux.c` 实现 mockable 函数（默认行为；`MOCKER` 运行期覆盖）。
- `llt/stub/linux/*.h` 是**最小 wrapper**（仅 guard + `#include "stub_linux.h"`）。**`<linux/*>` wrapper 在 `stub/linux/`，`<ub/...>` wrapper 在 `stub/ub/`**（不是 `stub/linux/ub/`）——坑位 3：放错位置 `<ub/ubase/ubase_comm_dev.h>` 找不到。
- stub 只需覆盖被测代码**实际 touch** 的内核 API；缺了 fix loop 补。

### scaffold 创建时最小骨架

首次创建 `llt/` 时，`stub_linux.h`/`stub_linux.c` **不**需要一次性写完 2200 行完整版本。各模块 `references/<module>/test-conventions.md` 提供**骨架模板**，ub-ut pre-flight `[create]` 时据此生成最小可编译版本：

- **空骨架**（约 10 行）：`stub_linux.h` 仅含 `#ifndef` guard + 标准头 include（`stdint.h`/`stddef.h`/`stdio.h`/`stdlib.h`/`string`）+ 末尾 `#endif`；`stub_linux.c` 仅含 `#include "stub_linux.h"`。**不预写任何内核 API 声明或实现**（不得预写 `kmalloc`/`set_bit`/`list_add` 等）。
- **全部由 Fix Loop 编译错误驱动逐步补全**：报"宏未定义"加到 `.h`，报"unknown type name"补 `typedef` 到 `.h`，报"undefined reference"补函数声明到 `.h` + 实现到 `.c`（按 Mock 机制 4 条原则选等效/空实现），报类型重建立拦截头。参见下方坑位表。
- **不得跳过创建**：不得以"数千行、超出会话范围"为由不生成 `stub_linux.h`/`stub_linux.c`。空骨架足以启动 Fix Loop 流程，后续从 TC001 编译错误开始迭代。

## Mock 机制
- `MOCKER(f).stubs().will(returnValue(x))` / `.will(invoke(stub_fn))`：hook `stub_linux.c` 里的**常规函数**（非 static inline）。
- `GlobalMockObject::verify()`：清全部 mock。**一场景末尾调一次**；成对 init/uninit 间**不得** verify（mock 被清 → 真实依赖运行 → segfault）。
- **bitops（`set_bit`/`test_and_set_bit`/`test_bit`）static inline 不可 mock** → 用真实实现，测后查 `state` 字段。
- 复杂控制可用手写 stub 函数 + 全局计数器（fanghaiqing `g_devm_ioremap_stub` 风格），经 `invoke` 挂入。
- C 函数指针回调不得接收带捕获 lambda（`[&]`、`[=]`、`[obj]` 均不可转换）。
- 需要动态行为时，使用命名 free/static trampoline + 显式上下文，并通过 `MOCKER(driver_api).stubs().will(invoke(named_trampoline))` 挂入。

- `ut_quality_gate.py` 按声明类型识别原始 C 函数指针：函数指针接收捕获 lambda 必须失败；普通 `std::function` 不属于该编译错误。即使使用测试专用 `std::function` 状态槽，生产侧仍须由稳定 `extern "C"` 包装函数转发，并在 `SetUp/TearDown` 重置。

## 测试有效性门禁
- 每个测试场景必须包含可判定 oracle：`EXPECT_*` / `ASSERT_*`、状态/输出检查，或带调用次数/参数约束的 mock expectation。
- 单纯调用函数并声称“未崩溃即通过”不是测试；`stubs()` 本身也不是 oracle。
- 禁止为了覆盖率调用已知越界、非法指针或其他未定义行为。发现生产源码边界缺陷时，删除该测试场景并报告源码问题。
- 每个 case 生成后、编译前运行 `ut_quality_gate.py scan`；生成、编译和 Fix Loop 后运行 `ut_quality_gate.py check-source`。

## 质量门禁命令
```bash
python -B skills/ub-ut/scripts/ut_quality_gate.py preflight --tool cmake --tool ctest --tool g++
python -B skills/ub-ut/scripts/ut_quality_gate.py snapshot --source-root <code_root> --output <state>/source-snapshot.json
python -B skills/ub-ut/scripts/ut_quality_gate.py scan --test-root <test_root>
python -B skills/ub-ut/scripts/ut_quality_gate.py check-source --snapshot <state>/source-snapshot.json
```


## C 当 C++ 编译的坑（fix loop 提炼）

| # | 坑 | 修 |
|---|---|---|
| 1 | C 驱动 `void*→T*` 隐式转换，C++ 报 `invalid conversion` | CMake 加 `-fpermissive`（降级为 warning） |
| 2 | mockcpp `current` 成员名 vs stub `current` 宏 | include 顺序：ut_base.h 先 → `#undef current` → stub+driver（见上） |
| 3 | `<ub/ubase/...>` wrapper 放 `stub/linux/ub/` 找不到 | `<ub/...>` wrapper 放 `stub/ub/`（`<linux/...>` 才放 `stub/linux/`） |
| 4 | `MODULE_*`/`module_init`/`MODULE_DEVICE_TABLE` 宏用 `((void)0)` → 文件作用域表达式语句非法 | 改**空展开**（`#define MODULE_LICENSE(x)`）；`MODULE_X(...);` → `;`（C++ namespace 合法空声明） |
| 5 | `auxiliary_driver` 缺 `driver`/`id_table` 成员；`pr_err` 未声明 | stub 补 `struct device_driver { int probe_type; }` + `auxiliary_driver.driver`/`.id_table`；加 `pr_err`/`pr_info` no-op 宏 |
| 6 | `__init`/`__exit` 节段属性未定义 | stub 加 `#define __init` / `#define __exit`（空） |
| 7 | **stub 了 `<linux/errno.h>`** → glibc `<errno.h>` 经 `<bits/errno.h>` 内部 `#include <linux/errno.h>` 被 stub 拦截（stub 只 `#include <errno.h>` 循环、不定义常量）→ C++ `<system_error>` 找不到 `EAFNOSUPPORT`/`ERANGE` 等 | **不要 stub `<linux/errno.h>`**，让它走系统头（`/usr/include/linux/errno.h`→`<asm/errno.h>` 全常量）。ubaseproxy 没 stub 它所以通过；ummu stub 了所以挂（pilot 实证） |
| 8 | 驱动 `.h` 自包含但用 `u64` 等类型却没 `#include <linux/types.h>`（靠 `.c` 前置 include 提供）→ UT 里 `#include ".h"` 在 `#include ".c"` 前 → 类型未定义 | **只 `#include ".c"`**（它自带 linux 头定义类型 + 再 include `.h`）；勿单独先 include `.h` |
| 9 | 遍历静态数组填充 buffer 时，buffer 太小 → 栈溢出 → 死循环 | **预先计算**: `required_size = ARRAY_SIZE(static_array) * max_iterations * entry_size`，如 `u8 data[ETH_GSTRING_LEN * 50]` |
| 10 | lcov 2.0 参数格式变更 → 覆盖率收集静默失败 | lcov 2.0 用 `--branch-coverage`（非旧 `--rc branch_coverage=1`）；先 `lcov --help` 验证 |

> 通用法则：stub 的内核 struct（`auxiliary_driver`/`device`/`device_driver`…）要含被测代码 touch 的**全部字段**；缺字段 → `no member` 错，fix loop 补。`dev_err`/`dev_info`/`pr_err`/`pr_warn` 用 `((void)0)`（函数作用域合法）。`current` 用宏 → `__stub_current`（struct task_struct*，供 `dev_fmt` 的 `current->pid`）。

## C/C++ 混合编译陷阱代码参考（fix loop 查阅）

UT 代码用 C++ 编译，被测内核代码用 C 编译。以下是坑位表中需代码级参考的陷阱修复方案。

### 1. `typeof` → `__typeof__`（C++ 模式不可用）

GCC 的 `typeof` 在 C++ 模式下**不可用**，必须使用 `__typeof__`。`stub_linux.h` 中的 `min`/`max` 宏、`container_of` 宏若使用 `typeof`，会导致 C++ 标准库头文件被污染时编译失败。

```c
/* 错误：在 C++ 编译的 .cpp 文件中扩展时失败 */
#define min(a, b) min_t(typeof(a), a, b)

/* 正确：兼容 C 和 C++ */
#define min(a, b) min_t(__typeof__(a), a, b)
#define max(a, b) max_t(__typeof__(a), a, b)
```

### 2. `min`/`max` 宏与 C++ 标准库冲突（`extern "C++"` template 方案）

C++ 标准头文件（如 `<chrono>`）内部使用 `std::min()`/`std::max()`。如果 `stub_linux.h` 定义了 `#define min(a,b) ...`，会展开标准库中的调用，导致编译错误。此外，`stub_linux.h` 可能通过 `linux/types.h` interceptor 链（如 `sys/stat.h` → `linux/stat.h` → `linux/types.h`）被间接包含在系统的 `extern "C"` 块中。

**解决方案**（在 `stub_linux.h` 中，用条件编译区分 C 和 C++ 模式）：

```c
#define max_t(type, a, b) ({ type __a = (a); type __b = (b); __a > __b ? __a : __b; })
#define min_t(type, a, b) ({ type __a = (a); type __b = (b); __a < __b ? __a : __b; })

#ifdef __cplusplus
extern "C++" {
    template<typename T, typename U>
    static inline auto min(T a, U b) -> decltype(a < b ? a : b) {
        return a < b ? a : b;
    }
    template<typename T, typename U>
    static inline auto max(T a, U b) -> decltype(a > b ? a : b) {
        return a > b ? a : b;
    }
}
#else
#define min(a, b) min_t(__typeof__(a), a, b)
#define max(a, b) max_t(__typeof__(a), a, b)
#endif
```

- C++ 模式使用函数模板替代宏，C++ 标准库头文件不会被污染。
- C 模式保留传统宏，供 C 编译器编译的 kernel 代码使用。
- `min_t`/`max_t` 在两种模式下都保留为宏（不与标准库冲突）。
- `extern "C++"` 用于避免在嵌套的 `extern "C"` 块中出现 "template has C linkage" 错误。

### 3. `static inline` 与 `.c` 实现冲突

CMake 使用 `-include stub_linux.h` 将头文件注入到每个 `.c` 文件顶部。如果 `stub_linux.h` 中定义了 `static inline` 函数，而 `stub_linux.c` 也实现了同名函数，会产生**重定义错误**。

```c
/* 错误：同一 TU 内 static inline 与 .c 实现冲突 */
/* stub_linux.h */
static inline void set_bit(int nr, unsigned long *addr) { ... }

/* 正确：stub_linux.h 仅声明，stub_linux.c 实现 */
/* stub_linux.h — 仅声明 */
void set_bit(unsigned int nr, volatile unsigned long *addr);

/* stub_linux.c — 实现 */
void set_bit(unsigned int nr, volatile unsigned long *addr)
{
    addr[nr / BITS_PER_LONG] |= (1UL << (nr % BITS_PER_LONG));
}
```

### 4. C++ 关键字冲突（`private`）

`private` 是 C++ 关键字。如果 `struct seq_file` 等结构体包含 `private` 字段名，C++ 编译会失败。

```c
struct seq_file {
#ifdef __cplusplus
    void *private_data;
#else
    void *private;
#endif
};
```

### 5. DMA_BIDIRECTIONAL 枚举冲突

`stub_linux.h` 定义 `#define DMA_BIDIRECTIONAL 0`，但系统头文件定义 `enum dma_data_direction { DMA_BIDIRECTIONAL, ... }`。系统头文件被 include 后 enum 展开为 `{ 0, ... }` → 编译错误。

```c
/* 错误 */
#define DMA_BIDIRECTIONAL 0

/* 正确：用 enum 替代 #define */
enum dma_data_direction {
    DMA_BIDIRECTIONAL = 0,
    DMA_TO_DEVICE = 1,
    DMA_FROM_DEVICE = 2,
    DMA_NONE = 3,
};

/* 同时创建拦截头 llt/stub/linux/dma-direction.h */
#ifndef STUB_LINUX_DMA_DIRECTION_H
#define STUB_LINUX_DMA_DIRECTION_H
#include "stub_linux.h"
#endif
```

### 6. `__attribute__((weak))` 属性位置（仅 `stub_linux.c`）

在 `stub_linux.c` 中使用 `__attribute__((weak))` 时，属性放在声明之前才可靠。**不要在 UT `.cpp` 文件中使用 weak 属性**。

```c
/* 正确 — 在 stub_linux.c 中 */
__attribute__((weak)) int ubase_qos_init(void *udev);

/* 错误（可能被忽略） */
int ubase_qos_init(void *udev) __attribute__((weak));
```

### 7. `DEFINE_IDA` duplicate `static`

内核代码有 `static DEFINE_IDA(ubase_adev_ida);`。如果 stub 宏也包含 `static`，会展开为 `static static struct ida ...`。

```c
/* 错误 */
#define DEFINE_IDA(name) static struct ida name = {0}

/* 正确：移除宏中的 static */
#define DEFINE_IDA(name) struct ida name = {0}
```

## 重依赖驱动（ubcore/ummu 按值嵌入 → 用户态 mockcpp 不实际）

若驱动头**按值嵌入**大型子系统结构（如 udma `struct udma_dev { struct ubcore_device ub_dev; ... }` + `struct ubase_adev_com comdev` + ~40 成员；udma_context 嵌 `struct ubcore_ucontext`），`#include ".c"` 经头链（seg_tree.h→udma_ctx.h→udma_dev.h）强制 stub 整个 `ubcore_device` 等大结构 → stub 工作量与测试价值严重失衡，**纯逻辑文件也逃不掉**（头链拉到 `udma_dev`）。

- **判据**：grep `struct (ubcore_|ummu_|iommu_)[a-z_]+ [a-z_]+;`（按值成员）在驱动头里 → 重依赖。
- **对策**：这类模块（如 udma）用 **KUnit**（内核原生，真实结构可用，免 stub）；或重构驱动头解耦（纯逻辑文件不拉 `udma_dev`）。mockcpp+llt 只适用**轻依赖**文件（ubaseproxy、ummu seg_tree）。
- **pilot 实证（2026-06-26）**：udma `udma_seg_tree.c`（纯 segment tree 逻辑）被 `udma_dev` 的 `ubcore_device` 按值墙挡死，无法用户态 mockcpp；ummu `seg_tree.c`（maple_tree wrapper，seg_tree.h 自包含）用户态 mockcpp 成功（mock maple_tree，3 tests passed）。

## Generated-test safety gates
- C-compatible stub state must remain POD and safely zero-initializable; do not embed `std::map`, `std::mutex`, `std::vector`, or `std::string` in stub structs.
- Do not use global `-w`; keep diagnostics visible and suppress only a justified warning class.
- Do not place production `.c` files behind a static test library. Compile the original source through the module's declared UT pattern so type and diagnostic failures remain observable.
## 构建运行
```bash
cd <workspace>/<module>-ut/llt
mkdir -p build && cd build
cmake .. [-DENABLE_COVERAGE=ON] && make -j$(nproc)
ctest --output-on-failure          # 或直接 ./<module>/ut_<src>
# 覆盖率（若启用）
lcov --capture --directory . --output-file coverage.info
genhtml coverage.info --output-directory coverage_report
```

## 服务器环境（pilot ubaseproxy 实测，2026-06-25）
- 编译机地址由 SSH 配置指定。
- mockcpp 预装 `~/test_tools_backup/mockcpp_install`（`<mockcpp/mockcpp.hpp>` + `libmockcpp.a`）。
- 系统 gtest `/usr/lib64/libgtest.so`（1.14.0）、cmake/make/g++ 12.3.1。
- UT 部署 `/home/user/<module>-ut/`（driver/ 本地源码 + llt/ 脚手架）。
- 路径按实际环境调整（mockcpp_install 位置、kernel 源码路径）。

## 铁律
- **fix loop 只改测试产物**（stub_linux.h/.c、CMakeLists、ut_*.cpp、ut_base.h），**绝不改被测源码**。被测代码 bug → 出报告交 develop。
- per-case-recompile：一 case 一编译，全量重编+全量跑，过才下一个。

## 参考
- pilot 验证：`<kernel_workspace>/ubaseproxy-ut/`（3 TC 全过，fix loop 6 轮）。
- fanghaiqing llt 范本：`~/code/ub_develop/llt/`（ubase/unic，mockcpp 从源码构建版）。
- 模块专属：`references/<module>/test-conventions.md`。
