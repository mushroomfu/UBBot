# UBASE/UNIC Test Conventions

> ub-ut 公共 skill 在 UBASE/UNIC 模块的专属注入：scaffold 布局、mockcpp 生命周期、命名规则、unsafe-stub 路径、`ut_workflow.sh` 调用契约、远程配置、完整脚手架模板。ub-ut 原生驱动 Master Controller 循环；本文件提供 UBASE 专属细节。

## Applies-To
- 语义阶段/子步骤：test.ut-gen / test.mock / test.run / test.coverage
- 任务类型：全部

## Load-When
- 测试计划、LLT 生成、远程编译、STC、覆盖率或性能验证

## UT 协议参数（execution_policy）
- `ut_protocol`: `per-case-recompile`（UBASE 默认，逐 case 全量重编）
- `fix_loop_max`: 10
- `framework`: mockcpp + GTest（LLT），内核态 UT 直接 `#include` 被测 `.c`
- `coverage_targets`: lcov/gcov 真实输出；未启用报"未收集"

## LLT Scaffold 布局（pre-flight 必验）
关键路径（缺失则问用户 `[create/keep/abort]`，不得静默 scaffold）：
- `llt/` 根 + `llt/CMakeLists.txt`
- `llt/ubase/CMakeLists.txt`、`llt/ubase/ut_base.h`
- `llt/unic/CMakeLists.txt`、`llt/unic/ut_unic.h`
- `llt/stub/stub_linux.h`（自包含超头）+ `llt/stub/stub_linux.c`（全实现）
- `llt/stub/linux/*.h`（最小 wrapper：仅 `#ifndef` guard + `#include "stub_linux.h"` + `#endif`，不得额外声明）
- `llt/ut_state/`、`llt/ut_logs/`（运行期临时目录，按需创建、用后清理）

**stub_linux.h / stub_linux.c 创建策略**：
- pre-flight `[create]` 时生成**空骨架**：`stub_linux.h` 仅含 `#ifndef` guard + 标准头 include（`stdint.h`/`stddef.h`/`stdio.h`/`stdlib.h`/`string`）+ 末尾 `#endif`；`stub_linux.c` 仅含 `#include "stub_linux.h"`。**不预写任何内核 API 声明或实现**。
- charlist、类型、宏、函数声明/实现**全部由 Fix Loop 编译错误驱动逐步补全**（参见下方"Stub 实现原则"4 条 + ut-build-conventions.md 坑位表）：
  - 编译报"宏未定义"（如 `GFP_KERNEL`/`BIT`）→ 加到 `stub_linux.h`
  - 编译报"unknown type name"（如 `u32`/`spinlock_t`）→ 补对应 `typedef` 到 `stub_linux.h`
  - 编译报"undefined reference" → 补函数声明到 `.h` + 实现到 `.c`（按 4 条原则选等效/空实现）
  - 编译报"类型重定义 / expected identifier before numeric constant" → 在 `llt/stub/linux/` 或 `llt/stub/net/` 建拦截头
- **禁止生成完整模板**：不得一次性写 2200 行"完整版" stub，也不得在第一次创建时就预写 `kmalloc`/`set_bit`/`list_add` 等常见 API。每个 stub 必须由真实编译错误触发，避免：
  - stub 与被测代码实际依赖不匹配（参数类型/返回值/语义）
  - stub 接口签名错误（kernel 真实签名为 `set_bit(int nr, unsigned long *addr)`，被测代码可能 touch 的变体不止一种）
  - 引入未被任何被测代码使用的死代码
- **不得跳过创建**：不得以"数千行、超出会话范围"为由不生成 `stub_linux.h`/`stub_linux.c`。空骨架（约 10 行）足以启动 Fix Loop 流程，后续从 TC001 编译错误开始迭代。

**.gitignore 配置**：项目根目录须含 `.gitignore` 掵踪临时文件：
```
# LLT test temporary files
llt/ut_state/
llt/ut_logs/
test_plan.json
coverage.info
```

**stub_linux.h 架构铁律**（防级联编译失败）：
- 自包含：直接 include 标准头（`stdint.h`/`stddef.h` 等），**不** include 其他内核 stub 头
- `stub_linux.c` 必须实现 `stub_linux.h` 声明的全部函数（无不带实现的声明）
- 子 stub 头只能 wrapper `stub_linux.h`，超声明须清理

**unic CMakeLists 依赖**：`llt/unic/CMakeLists.txt` 须包含 `UBASE_DRIVER_SRCS` 并传给 `add_executable`，否则 ubase_* 符号数百 `undefined reference`。

## 命名规则（生成前必校验）
- `function`/`name` 字段必须是**源函数原名**（如 `ubase_arq_init`）；**拒绝**场景后缀（`_normal`/`_success`/`_fail`/`_null`/`_busy`/`_timeout`/`_valid`/`_invalid` 等）
- 测试函数名：`ut_` + 源函数名（如 `ut_ubase_arq_init`）
- UT 文件名：`ut_` + `{source}.cpp`，`{source}` 为源文件去 `.c`（如 `ubase_arq.c` → `ut_ubase_arq.cpp`）
- 测试类名（`DEF_UBASE_UT_CLASS` / `DEF_UNIC_UT_CLASS` 参数）：`{source}_test`（如 `ubase_arq_test`）。`_test` 后缀防 C++ 类名与内核 `struct` 同名冲突（如 `struct unic_mac`、`struct ubase_dev`）
- **一函数一测试**：一个测试函数覆盖该源函数全部场景，场景间用 `GlobalMockObject::verify()` 分隔；禁止 `ut_xxx_success` + `ut_xxx_fail` 拆多函数

## Mock 生命周期（mockcpp）
- `static inline` 不能直接 mock，须条件编译暴露接口或调整结构
- **`GlobalMockObject::verify()` 清全部 mock**：同一测试函数内若 init/uninit（或任何成对 setup/teardown）共用一个 mock，**不得在两者之间调 `verify()`**——否则真实依赖运行 → segfault。verify 统一放在测试末尾；若必须中途 verify 重置 expect 计数，须立刻重建全部 mock

## Unsafe-Stub 路径（不测，mock 前置跳过）
零初化 stub 环境下，下列路径在到达可 mock 边界**前**解引用 `udev->dev` → segfault，**不要**为其写测试：
- `ubase_wq_init`（`alloc_workqueue` 前解引用 `udev->dev`）
- `ubase_dev_urma_supported`（经 `container_of` 解引用 `udev->dev`）
- `unic_init_netdev_priv`（调多个不可 mock 的 static teardown）

处理：① 块注释说明路径为何移除；② mock 前置检查（如 `ubase_dev_urma_supported`）返 false 跳过 unsafe 路径；③ 只测安全路径。

## runner 调用契约（`ut_workflow.sh`）
manifest `verification.runner`: `kind: script`、`path: references/ubase/scripts/ut_workflow.sh`。

调用方式（ub-ut 按 case-id 调）：
```bash
bash references/ubase/scripts/ut_workflow.sh --compile-all --case-id=<current_case_id> --patch-dir=<workspace>/patch
bash references/ubase/scripts/ut_workflow.sh --cleanup   # 终态清理（完成后必须执行）
```
脚本行为：
1. **同步内核基线并 apply patch**：先以 `git status --porcelain` 检查远端树，默认脏树即失败（只有显式 `--allow-reset`/`UB_UT_ALLOW_RESET=1` 才 `git reset --hard HEAD && git clean -fd`，用于丢弃**外部**留下的脏状态）；随后 `git fetch --depth 1 <kernel_repo_url> <kernel_branch>` 并 `git reset --hard FETCH_HEAD`——测试基线永远来自远程 AtomGit，不信任编译机本地树的状态（ini 的 `kernel_repo_url`/`kernel_branch` 可配，环境变量 `UB_KERNEL_REPO`/`UB_KERNEL_BRANCH` 可覆盖）；然后 `git apply --check -` 逐个校验后 `git apply -`（拒绝已应用/不干净 patch）。**测试结束后脚本逆序 `git apply -R` 恢复基线**（per-case 循环重跑无需 `--allow-reset`）。**此步骤为硬性前置，不可跳过**；`--patch-dir` 缺失或目录无 `.patch` 文件时脚本 `die`。patch 目录路径也可通过 `UB_PATCH_DIR` 环境变量传入。`remote_code_path` / `remote_ut_path` 必须是非空、绝对、无 `..` 和 shell 元字符的远端路径。
2. 部署 mockcpp 到远程——CMakeLists 通过 `add_subdirectory(${CMAKE_SOURCE_DIR}/../mockcpp)` 引入。脚本获取链（远程优先，远程不 clone）：① 检查远端 `/home/$USER/mockcpp/include/mockcpp/mockcpp.hpp`，已有则跳过；② 检查远端 `/tmp/mockcpp.tar.gz`，有则解压；③ 检查本地 `${DESKTOP}/mockcpp`，有则 tar 上传到远端 `/tmp/mockcpp.tar.gz` 后解压；④ 本地无则从 `UB_MOCKCPP_REPO`（默认 `https://atomgit.com/UB_DEVELOP/mockcpp`）clone 到本地后上传。解压后 symlink 到 `${REMOTE_UT}/../mockcpp` 供 CMake 使用。
3. 部署测试工程到远程服务器（llt 获取链：本地 `${DESKTOP}/llt` 缺失时自动从 `UB_LLT_REPO`（默认 `https://atomgit.com/UB_DEVELOP/llt`）clone，clone 后 tar 上传到远程。llt 是跨 change 共享的测试基础设施，位置固定在 `DESKTOP/llt`，不在 change-id workspace 下。按 `ut_test_config.ini`，经 `load_ini()` 解析 `ip`/`username`/`port`/`private_key_path`/`remote_code_path`/`remote_ut_path`）
4. 远程编译：`cmake .. -DCMAKE_BUILD_TYPE=Debug && make -j$(nproc)`
5. 远程运行全部用例（`ctest --output-on-failure`）
6. 写 `llt/ut_state/compile_result.json`（success/case_id/summary{total,passed,failed,duration}/log_path；失败时 error_type=compile_error|test_failure + errors[]）

**输出原文为准**：`compile_result.json` 由解析 `llt/ut_state/test_output.txt` 生成，解析器 bug 可能掩盖失败。`test_output.txt` 与 `compile_result.json` 冲突时信 `test_output.txt`；segfault 在 `test_output.txt` 显 `Segmentation fault` 但可能无 `[ FAILED ]` 行，须 grep 两者。

## 远程配置（`ut_test_config.ini`）
查找顺序：`UB_UT_CONFIG` 环境变量（首选）→ `${SCRIPT_DIR}/ut_test_config.local.ini`（本地覆盖，已被 gitignore，真实凭据只写这里）→ `${SCRIPT_DIR}/ut_test_config.ini`（bundle 默认模板，占位符，即 `references/ubase/scripts/ut_test_config.ini`，与 runner 同目录）。字段：
- `[server]`: ip / username / port / private_key_path
- `[paths]`: `remote_code_path`（远程内核源码 git pull）、`remote_ut_path`（llt/ 部署到远程的位置）；`local_repo_path` 不被 `load_ini()` 读取，本地内核源码根由 `DESKTOP`/`UB_DESKTOP` 环境变量定位

pre-flight 须向用户展示配置并获明确确认；`--patch-dir` 缺失或目录无 `.patch` 文件是"测试部署却看不到改动"的头号根因。`ut_workflow.sh` 的 `load_ini()` 解析 `ip`/`username`/`port`/`private_key_path`/`remote_code_path`/`remote_ut_path`；patch 目录路径由 `--patch-dir=PATH` 参数或 `UB_PATCH_DIR` 环境变量传入（指向 compile 阶段产出的 `patch/` 目录；pre-dev RED 时改传 `--baseline`，跳过 patch apply 直接测远程基线源码）；本地内核源码路径由 `DESKTOP="${UB_DESKTOP:-$(cd "${ROOT}/.." && pwd)}"` 推导（`ROOT` = 仓库根，用于定位 `llt/` 目录）；llt/mockcpp 仓库地址由 `UB_LLT_REPO`/`UB_MOCKCPP_REPO` 环境变量覆盖（默认 `https://atomgit.com/UB_DEVELOP/llt` 和 `https://atomgit.com/UB_DEVELOP/mockcpp`）。

## Key-Rules（逐子步骤）
- **test.ut-gen**：per-case-recompile——一次只新增一个 case；每个 case 后远程编译并运行全部已有 case；通过后才生成下一个。
- **test.mock**：mockcpp + `stub_linux.h`；`static inline` 不可直接拦截；`verify()` 清 mock 生命周期见上。
- **test.run**：manifest runner = `references/ubase/scripts/ut_workflow.sh`，本地启动、按已确认配置 SSH 同步源码后远程编译运行。
- **test.coverage**：lcov/gcov 真实输出；`CMAKE_CXX_FLAGS`/`CMAKE_C_FLAGS` 含 `--coverage` 才收集，否则报"未收集"。

## Required-Checks
- [ ] 每次只新增一个 case（per-case 模式）
- [ ] 每轮重编并运行全部 case
- [ ] `test_plan.json`/current/compile_result/fix_attempt 状态持续外置（目录 `llt/ut_state/`）
- [ ] 远程结果和 coverage 数字来自真实输出
- [ ] scaffold 布局 + stub_linux.h 架构 pre-flight 已验

## LLT 脚手架模板（pre-flight `[create]` 时生成）

ub-ut pre-flight 验 scaffold 缺失并获用户 `[create]` 后，用以下模板生成 `llt/`。所有模板已含 mockcpp 集成。

### `llt/CMakeLists.txt`

```cmake
cmake_minimum_required(VERSION 3.13)
project(ubase_unic_ut CXX C)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_C_STANDARD 11)

include(FetchContent)
FetchContent_Declare(googletest
    GIT_REPOSITORY https://github.com/google/googletest.git
    GIT_TAG release-1.12.1
)
FetchContent_MakeAvailable(googletest)
enable_testing()

add_compile_options(-Wall -Wno-unused-function -Wno-unused-variable -Wno-unused-parameter -g -O0 -fPIC)
add_definitions(-D__KERNEL__=0 -DUT_BUILD)

# mockcpp 位于仓库根目录，通过 add_subdirectory 引入。
# mockcpp/src/CMakeLists.txt 已将 CMAKE_SOURCE_DIR 替换为 PROJECT_SOURCE_DIR，
# 因此支持作为子项目嵌入。
add_subdirectory(${CMAKE_SOURCE_DIR}/../mockcpp ${CMAKE_BINARY_DIR}/mockcpp)
include_directories(BEFORE ${CMAKE_SOURCE_DIR}/../mockcpp/include ${CMAKE_SOURCE_DIR}/../mockcpp/3rdparty)

add_subdirectory(ubase)
add_subdirectory(unic)
# add_subdirectory(ubaseproxy)  # ubaseproxy 源码未开源，ut_workflow.sh 暂不部署；待开源后补部署步骤并取消注释
```

### `llt/ubase/CMakeLists.txt`（含 `#include "*.c"` 扫描剔除，防 multiple definition）

```cmake
set(UBASE_DRIVER_SRCS
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_arq.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_cmd.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_ctrlq.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_dev.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_eq.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_stats.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_reset.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_tp.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_dtumem.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_hw.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_mailbox.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_ubus.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_proxy.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_main.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_pmem.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_qos_hw.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_rct.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_usc.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs/ubase_ctx_debugfs.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs/ubase_debugfs.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs/ubase_proxy_debugfs.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs/ubase_qos_debugfs.c
)

file(GLOB UT_UBASE_SRCS ut_ubase_*.cpp)
foreach(src ${UT_UBASE_SRCS})
    get_filename_component(name ${src} NAME_WE)

    # Scan the UT file for #include "*.c" directives and exclude those .c
    # files from the link list to avoid multiple definition errors.
    file(STRINGS ${src} ut_lines)
    set(INCLUDED_C "")
    foreach(line ${ut_lines})
        if(line MATCHES "#include[ \t]+\"([^\"]+\\.c)\"")
            list(APPEND INCLUDED_C ${CMAKE_MATCH_1})
        endif()
    endforeach()

    set(EXE_DRIVER_SRCS ${UBASE_DRIVER_SRCS})
    foreach(inc_c ${INCLUDED_C})
        get_filename_component(inc_name ${inc_c} NAME)
        foreach(drv_src ${EXE_DRIVER_SRCS})
            get_filename_component(drv_name ${drv_src} NAME)
            if(drv_name STREQUAL inc_name)
                list(REMOVE_ITEM EXE_DRIVER_SRCS ${drv_src})
                break()
            endif()
        endforeach()
    endforeach()

    add_executable(${name} ${src} ${EXE_DRIVER_SRCS}
        ${CMAKE_SOURCE_DIR}/stub/stub_linux.c)
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/ubase)
    target_include_directories(${name} BEFORE PRIVATE ${CMAKE_SOURCE_DIR}/stub)
    target_compile_options(${name} PRIVATE -idirafter${CMAKE_SOURCE_DIR}/../kernel/include)
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase)
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs)
    target_compile_options(${name} PRIVATE $<$<COMPILE_LANGUAGE:CXX>:-fpermissive>)
    target_compile_options(${name} PRIVATE $<$<COMPILE_LANGUAGE:C>:-include${CMAKE_SOURCE_DIR}/stub/stub_linux.h>)
    target_link_libraries(${name} gtest gtest_main mockcpp pthread)
    add_test(NAME ${name} COMMAND ${name})
endforeach()
```

### `llt/unic/CMakeLists.txt`（必须链接 `UBASE_DRIVER_SRCS`，否则 ubase_* 符号数百 `undefined reference`）

unic 驱动代码会调用大量 ubase 内部函数（如 `ubase_cmd_send_inout`、`ubase_arq_push`），因此必须链接 `UBASE_DRIVER_SRCS`。

```cmake
# ubase 驱动源文件（unic 测试依赖这些函数）
set(UBASE_DRIVER_SRCS
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_arq.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_cmd.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_ctrlq.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_dev.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_eq.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_stats.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_reset.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_tp.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_dtumem.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_hw.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_mailbox.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_ubus.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_proxy.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_main.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_pmem.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_qos_hw.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_rct.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_usc.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs/ubase_ctx_debugfs.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs/ubase_debugfs.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs/ubase_proxy_debugfs.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs/ubase_qos_debugfs.c
)

file(GLOB UT_UNIC_SRCS ut_unic_*.cpp)
foreach(src ${UT_UNIC_SRCS})
    get_filename_component(name ${src} NAME_WE)

    # Scan the UT file for #include "*.c" directives and exclude those .c
    # files from the link list to avoid multiple definition errors.
    file(STRINGS ${src} ut_lines)
    set(INCLUDED_C "")
    foreach(line ${ut_lines})
        if(line MATCHES "#include[ \t]+\"([^\"]+\\.c)\"")
            list(APPEND INCLUDED_C ${CMAKE_MATCH_1})
        endif()
    endforeach()

    set(EXE_DRIVER_SRCS ${UBASE_DRIVER_SRCS})
    foreach(inc_c ${INCLUDED_C})
        get_filename_component(inc_name ${inc_c} NAME)
        foreach(drv_src ${EXE_DRIVER_SRCS})
            get_filename_component(drv_name ${drv_src} NAME)
            if(drv_name STREQUAL inc_name)
                list(REMOVE_ITEM EXE_DRIVER_SRCS ${drv_src})
                break()
            endif()
        endforeach()
    endforeach()

    add_executable(${name} ${src} ${EXE_DRIVER_SRCS}
        ${CMAKE_SOURCE_DIR}/stub/stub_linux.c)
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/unic)
    target_include_directories(${name} BEFORE PRIVATE ${CMAKE_SOURCE_DIR}/stub)
    target_compile_options(${name} PRIVATE -idirafter${CMAKE_SOURCE_DIR}/../kernel/include)
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/../kernel/drivers/net/ub/unic)
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/../kernel/drivers/net/ub/unic/debugfs)
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase)
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs)
    target_compile_options(${name} PRIVATE $<$<COMPILE_LANGUAGE:CXX>:-fpermissive>)
    target_compile_options(${name} PRIVATE $<$<COMPILE_LANGUAGE:C>:-include${CMAKE_SOURCE_DIR}/stub/stub_linux.h>)
    target_link_libraries(${name} gtest gtest_main mockcpp pthread)
    add_test(NAME ${name} COMMAND ${name})
endforeach()
```

### `llt/ubaseproxy/CMakeLists.txt`（须链接 `UBASE_DRIVER_SRCS`，否则 ubase_* 符号 `undefined reference`）

> ⚠️ 以下 ubaseproxy CMakeLists 模板在源码未开源前不生效（顶层 `add_subdirectory(ubaseproxy)` 已注释）；待开源后在 `ut_workflow.sh` 补 ubaseproxy 部署步骤并取消注释后启用。

ubaseproxy 驱动代码会调用 ubase 内部函数，因此必须链接 `UBASE_DRIVER_SRCS`，并定义 `UBASEPROXY_DRIVER_SRCS`（ubaseproxy 自身 `.c` 列表）。

```cmake
# ubase 驱动源文件（ubaseproxy 测试依赖这些函数）
set(UBASE_DRIVER_SRCS
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_arq.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_cmd.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_ctrlq.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_dev.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_eq.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_stats.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_reset.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_tp.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_dtumem.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_hw.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_mailbox.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_ubus.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_proxy.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_main.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_pmem.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_qos_hw.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_rct.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/ubase_usc.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs/ubase_ctx_debugfs.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs/ubase_debugfs.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs/ubase_proxy_debugfs.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs/ubase_qos_debugfs.c
)

# ubaseproxy 自身驱动源文件
set(UBASEPROXY_DRIVER_SRCS
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubaseproxy/ubaseproxy_main.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubaseproxy/ubaseproxy_dev.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubaseproxy/ubaseproxy_eq.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubaseproxy/ubaseproxy_mailbox.c
    ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubaseproxy/ubaseproxy_ue.c
)

file(GLOB UT_UBASEPROXY_SRCS ut_ubaseproxy_*.cpp)
foreach(src ${UT_UBASEPROXY_SRCS})
    get_filename_component(name ${src} NAME_WE)

    # Scan the UT file for #include "*.c" directives and exclude those .c
    # files from the link list to avoid multiple definition errors.
    file(STRINGS ${src} ut_lines)
    set(INCLUDED_C "")
    foreach(line ${ut_lines})
        if(line MATCHES "#include[ \t]+\"([^\"]+\\.c)\"")
            list(APPEND INCLUDED_C ${CMAKE_MATCH_1})
        endif()
    endforeach()

    set(EXE_DRIVER_SRCS ${UBASE_DRIVER_SRCS} ${UBASEPROXY_DRIVER_SRCS})
    foreach(inc_c ${INCLUDED_C})
        get_filename_component(inc_name ${inc_c} NAME)
        foreach(drv_src ${EXE_DRIVER_SRCS})
            get_filename_component(drv_name ${drv_src} NAME)
            if(drv_name STREQUAL inc_name)
                list(REMOVE_ITEM EXE_DRIVER_SRCS ${drv_src})
                break()
            endif()
        endforeach()
    endforeach()

    add_executable(${name} ${src} ${EXE_DRIVER_SRCS}
        ${CMAKE_SOURCE_DIR}/stub/stub_linux.c)
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/ubaseproxy)
    target_include_directories(${name} BEFORE PRIVATE ${CMAKE_SOURCE_DIR}/stub)
    target_compile_options(${name} PRIVATE -idirafter${CMAKE_SOURCE_DIR}/../kernel/include)
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubaseproxy)
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase)
    target_include_directories(${name} PRIVATE ${CMAKE_SOURCE_DIR}/../kernel/drivers/ub/ubase/debugfs)
    target_compile_options(${name} PRIVATE $<$<COMPILE_LANGUAGE:CXX>:-fpermissive>)
    target_compile_options(${name} PRIVATE $<$<COMPILE_LANGUAGE:C>:-include${CMAKE_SOURCE_DIR}/stub/stub_linux.h>)
    target_link_libraries(${name} gtest gtest_main mockcpp pthread)
    add_test(NAME ${name} COMMAND ${name})
endforeach()
```

### `llt/ubase/ut_base.h` / `llt/unic/ut_unic.h`

```cpp
#ifndef UT_BASE_H
#define UT_BASE_H

#include <gtest/gtest.h>
#include <mockcpp/mockcpp.hpp>   /* .hpp 不是 .h */
#include "stub_linux.h"

#define DEF_UBASE_UT_CLASS(name) \
    class name : public ::testing::Test { \
    protected: \
        void SetUp() override {} \
        void TearDown() override { \
            GlobalMockObject::verify(); \
        } \
    }

#define UBASE_TEST(suite, fn) \
    TEST_F(suite, fn) { fn(); }

#endif
```
- `TearDown` 调 `GlobalMockObject::verify()`（每 test 末尾清 mock）。
- Fixture 统一 `TEST_F`；注册宏不得展开为 `TEST` 绕过 `SetUp/TearDown`（`ut_quality_gate.py scan` 会拦截 fixture-bypassed）。

`llt/unic/ut_unic.h`（与 ut_base.h 同构，宏名改为 UNIC）：

```cpp
#ifndef UT_UNIC_H
#define UT_UNIC_H

#include <gtest/gtest.h>
#include <mockcpp/mockcpp.hpp>   /* .hpp 不是 .h */
#include "stub_linux.h"

#define DEF_UNIC_UT_CLASS(name) \
    class name : public ::testing::Test { \
    protected: \
        void SetUp() override {} \
        void TearDown() override { \
            GlobalMockObject::verify(); \
        } \
    }

#define UNIC_TEST(suite, fn) \
    TEST_F(suite, fn) { fn(); }

#endif
```

### 禁止裸 extern 声明

UT 文件中**禁止**使用裸 `extern` 函数声明来获取被测文件依赖的其他模块函数。裸 `extern` 只提供声明不提供定义，链接阶段必然报 `undefined reference`。

正确做法：
- 如果函数所在 `.c` 文件已在 `*_DRIVER_SRCS` 中 → `#include "xxx.h"` 获取声明
- 如果函数所在 `.c` 文件不在 `*_DRIVER_SRCS` 中 → 将其加入 `*_DRIVER_SRCS` 后用 `#include "xxx.h"`，或用 mockcpp 打桩

```cpp
/* WRONG: 裸 extern 声明无法通过链接 */
extern int ubase_dbg_register_debugfs(void);
extern int ubase_ubus_register_driver(void);

/* CORRECT: 直接包含对应的头文件 */
#include "ubase_ubus.h"  /* 提供 ubase_ubus_register_driver 等声明 */
```

**trace 函数例外**：trace 函数签名特殊、通常只在当前 UT 需要，可以在 UT 文件中直接定义空实现：

```cpp
void trace_ubase_crq_timeout(void *dev, unsigned int pi, unsigned int ci) {}
```

### `llt/stub/stub_linux.h` + `stub_linux.c`（自包含超头）

- `stub_linux.h` **自包含**：直接 include 标准头（`stdint.h`/`stddef.h`/`stdio.h`/`stdlib.h`/`string`），**不** include 其他内核 stub 头。
- `stub_linux.c` 实现 `stub_linux.h` 声明的全部函数（无不带实现的声明）。
- `llt/stub/linux/*.h` 是**最小 wrapper**（仅 `#ifndef` guard + `#include "stub_linux.h"` + `#endif`）。**`<linux/*>` wrapper 在 `stub/linux/`，`<ub/...>` wrapper 在 `stub/ub/`**（不是 `stub/linux/ub/`）。
- CMake 通过 `-include stub_linux.h` 强制注入到每个 `.c` 顶部；`-idirafter kernel/include` 使系统头优先，缺拦截头时系统版本与 stub 冲突。

#### stub 生成过程（编译错误驱动，Fix Loop 中迭代）

`stub_linux.h`/`stub_linux.c` 的内容**不由模板预定义**，Fix Loop 每轮按编译错误类型处理（上限 10 轮）：

##### 步骤对照表

| 编译错误表现 | 诊断 | 处理动作 | 修改文件 |
|-------------|------|---------|---------|
| `‘foo’ undeclared` / `‘XYZ’ undeclared` | 缺内核宏/常量定义 | 在对应分类区域用 `#define XYZ ...` 添加 | `stub_linux.h` |
| `unknown type name ‘foo_t’` | 缺类型定义 | 添加 `typedef` 或 `struct` 定义 | `stub_linux.h` |
| `storage size of ‘mutex’ isn’t known` | 缺 struct tag（注意 vs `typedef`） | 添加 `struct mutex { ... };` | `stub_linux.h` |
| `undefined reference to ‘bar’` | 缺函数声明或实现 | 先加声明到 `.h`，再加实现到 `.c` | `.h` + `.c` |
| `redefinition of ‘bar’` | 函数定义冲突 | 检查是否为 `#include ".c"` 重复引入 → 调整 CMakeLists `*_DRIVER_SRCS` 剔除 | `CMakeLists.txt` |
| `expected identifier before numeric constant` | 系统头枚举/macro 与 stub 冲突 | 在 `llt/stub/linux/` 或 `llt/stub/net/` 建拦截头 | 新建 wrapper 头 |
| `‘current’ undeclared` 且 UT 中已 `#undef` | stub 末尾错放了 `#undef current`（在 `extern "C"` 块内清理了内核代码的 `current`） | 检查 `stub_linux.h`：末尾不得 `#undef current`——它是 UT 文件的责任 | `stub_linux.h`（如误加则删） |
| `invalid conversion from ‘void*’ to ‘T*’` | C++ 编译 C 代码的隐式转换差异 | **不修 stub**，CMake 已加 `-fpermissive` | — |

##### 实现策略（遇 `undefined reference` 时选择）

1. **返回值/副作用被被测逻辑依赖**（如 `kmalloc` 返 NULL 触发 ENOMEM 分支）→ **等效实现**（`malloc`/真实位运算/真实指针操作）
2. **只被调用、结果不影响被测逻辑**（NAPI 调度/ethtool 回调/打印）→ **空实现**（`return 0;` 或空函数体）
3. **是其他模块的普通函数，不在 `*_DRIVER_SRCS` 中** → 用 `__attribute__((weak))` 兜底固定返回值，mockcpp 覆盖
4. **在 `*_DRIVER_SRCS` 中但不在本 UT 的 `#include ".c"` 中** → 不在 `.c` 加实现，而在 UT 中用 `MOCKER()` 运行期 hook

##### 典型迭代过程（首次 UT）

```
初始：stub_linux.h 仅 guard + 标准头；stub_linux.c 仅 include
→ TC001 编: 'kmalloc' undefined   → .c 加 kmalloc(kzalloc/kfree)
→ 重编: 'GFP_KERNEL' undeclared   → .h 加 #define GFP_KERNEL ...
→ 重编: 'set_bit' undefined       → .c 加 set_bit(clear_bit/test_bit)
→ 重编: 'DMA_BIDIRECTIONAL' 冲突  → #define 改 enum, 建 dma-direction.h
→ 重编 → 通过
```

> **核心原则**：每次编译错误只补当前 case 需要的 stub，不预写未来 case 可能用的 API。避免一次性生成 ~2000 行模板带来的正确性风险（签名不匹配、类型冲突、与 Fix Loop 编译错误驱动理念矛盾）。

> **参考资源**：`Stub 实现原则（4 条）`（本页下文）选择策略；`ut-build-conventions.md` 坑位表快速诊断；`ub-ut/SKILL.md` Fix Loop 协议控制流程。

### Stub 实现原则（4 条）

1. **简单接口等价实现**：`kmalloc`→`malloc`、`set_bit`→真实位运算（被测逻辑依赖结果）。
2. **复杂接口空实现**：NAPI/DMA/ethtool 回调空函数体（只需可链接）。
3. **禁止 `static inline`**：mockcpp 通过替换函数地址 hook，`static inline` 在每个 TU 展开无法拦截。`stub_linux.h` 只保留普通函数声明，`stub_linux.c` 提供普通函数实现。
4. **llt 源文件禁止定义内核宏**：`#define GFP_KERNEL`/`#define min`/`#define BIT` 等统一由 `stub_linux.h` 提供。UT `.cpp` 报"宏未定义"→ 加到 `stub_linux.h`，不在 UT 文件临时 `#define`。

### `-idirafter` 拦截头清单（按编译错误动态补充）

需创建拦截头（`llt/stub/linux/xxx.h` 或 `llt/stub/net/xxx.h`，内容仅 guard + `#include "stub_linux.h"`）的常见项：
`linux/dma-direction.h`、`linux/ipv6.h`、`linux/ip.h`、`linux/time.h`、`linux/etherdevice.h`、`linux/if_arp.h`、`linux/if_vlan.h`、`linux/inetdevice.h`、`linux/u64_stats_sync.h`、`linux/tcp.h`、`linux/udp.h`、`net/addrconf.h`、`net/bonding.h`、`net/dsfield.h`。

诊断：遇 "expected identifier before numeric constant" 或类型重定义 → `find /usr/include -name "xxx.h"` 查系统同名头 → 在 `llt/stub/linux/` 或 `llt/stub/net/` 建拦截头。

### UT `.cpp` include 顺序（关键，防 mockcpp `current` 宏冲突）

```cpp
#include "ut_base.h"          /* 1. mockcpp 先（current 未定义时解析） */
#ifdef current
#undef current
#endif
extern "C" {
#include "stub_linux.h"       /* 2. → 定义 current + 驱动头 */
#include "ubase_example.c"    /* 3. 被测 .c（C 当 C++ 编译） */
}
```
顺序反了 → mockcpp `IncrementStub` 的 `current(startValue)` 被宏展开 → `expected '{' before '('`。

## Common Patterns（现有 LLT 实践）

### 场景间 memset 重置
多场景单测试函数内，场景间须 `memset(&udev, 0, sizeof(udev))` 重置对象状态：
```cpp
TEST_F(ubase_dev_test, ut_ubase_dev_init)
{
    struct ubase_dev udev;
    // Scenario 1: NULL input
    memset(&udev, 0, sizeof(udev));
    ubase_dev_init(NULL);
    GlobalMockObject::verify();

    // Scenario 2: Normal init
    memset(&udev, 0, sizeof(udev));  // 重置
    MOCKER(ubase_dev_alloc).stubs().will(returnValue((void*)&udev));
    ubase_dev_init(&udev);
    GlobalMockObject::verify();
}
```

### unsafe-stub 路径文档风格
跳过 unsafe 路径时用统一块注释格式：
```cpp
/*
 * 以下路径因在到达可 mock 边界前解引用 udev->dev 而跳过：
 * - ubase_wq_init() 调 alloc_workqueue 前解引用 dev
 * - stub 环境零初化 udev 导致 segfault
 *
 * Mock ubase_dev_urma_supported() 返 false 跳过 unsafe 路径。
 */
MOCKER(ubase_dev_urma_supported).stubs().will(returnValue(false));
```

### Debugfs UT 组织
Debugfs 相关测试按子目录组织：
- `llt/ubase/debugfs/*.cpp`（ut_ubase_debugfs.cpp, ut_ubase_ctx_debugfs.cpp 等）
- `llt/unic/debugfs/*.cpp`（ut_unic_debugfs.cpp, ut_unic_ctx_debugfs.cpp 等）

## Pitfalls（生产硬化）
1. **输出原文为准**：`compile_result.json` 解析 bug 会掩盖失败；segfault 可能无 `[ FAILED ]` 行。先读 `test_output.txt`。
2. **`verify()` 清 mock**：成对 init/uninit 间不得 verify()，否则真实依赖运行 → segfault。
3. **unsafe-stub 路径**：`ubase_wq_init`/`ubase_dev_urma_supported`/`unic_init_netdev_priv` 在 stub 环境解引用 `udev->dev` → segfault，不测、mock 前置跳过。
4. **禁止 batch 生成**：per-case 模式批量生成会让单编译错阻塞全部 case、失败静默堆积。
5. **buffer 大小计算**：遍历静态数组填充 buffer 时，预先计算大小；栈溢出会导致死循环（见 `skills/ub-ut/ut-build-conventions.md` 坑位 9）。
6. **lcov 版本兼容**：lcov 2.0 参数格式变更；覆盖率静默失败时先 `lcov --help` 验证（见 `skills/ub-ut/ut-build-conventions.md` 坑位 10）。
7. 默认配置可能指向其他 workspace；未确认就执行会验证旧代码。
8. 远程不可达时不得跳过编译并继续生成 case。
9. **禁止创建自包含测试**：UT 必须直接 `#include` 被测 `.c` 源码（如 `#include "ubase_ctrlq.c"`）。复制源码逻辑到测试文件是源码变异（`SOURCE_COMPILE_BLOCKER`），即使逻辑相同也无法验证真实源码变更。不得以"远程缺源码"或"mockcpp 缺失"为由绕过——应先修复环境再继续。
10. **禁止跳过 patch apply**：远程必须先 apply compile 产出的 `patch/*.patch`（通过 `--patch-dir` 或 `UB_PATCH_DIR`），否则远程编译的是旧代码。`--patch-dir` 缺失或目录无 `.patch` 文件时 `ut_workflow.sh` 会 `die`——这是正确行为，不得通过绕过脚本规避。
11. **禁止用 tar 整目录覆盖代替 patch apply**：旧的 tar 同步方式无法精确同步源码变更，且与 compile 验证的代码状态可能不一致。必须使用 compile 产出的最终 patch apply 到远程内核树。
12. **禁止用本地假跑代替 manifest runner**：`gcc -fsyntax-only` 或本地 `g++` 编译复制的逻辑不构成有效 UT 验证。manifest runner（`ut_workflow.sh`）是唯一合法的编译运行入口。
