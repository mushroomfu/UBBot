#!/usr/bin/env bash
#
# UMMU UT workflow runner.
#
# This script intentionally avoids `set -e`: every failure path must write a
# durable report before returning the failing exit code.

set -uo pipefail

timestamp() { date "+%Y-%m-%d %H:%M:%S"; }

cpu_count() {
    if command -v nproc >/dev/null 2>&1; then
        nproc
    elif command -v sysctl >/dev/null 2>&1; then
        sysctl -n hw.ncpu 2>/dev/null || echo 1
    else
        echo 1
    fi
}

SOURCE_DIR="${UMMU_SOURCE_DIR:-${HOME}/code/kernel/drivers/iommu/hisilicon}"
# A relative UMMU_BUILD_DIR is resolved against the caller's current working
# directory, matching UMMU_REPORT_DIR. Set an absolute path to make it explicit.
BUILD_DIR="${UMMU_BUILD_DIR:-}"
REPORT_DIR="${UMMU_REPORT_DIR:-$(pwd)/test_report}"
LOG_DIR="${REPORT_DIR}/logs"
DEVICE_NODE="${UMMU_DEVICE_NODE:-/dev/ummu/tid}"
RUN_MODE="${UMMU_RUN_MODE:-auto}"
KERNEL_ROOT="${UMMU_KERNEL_ROOT:-}"
RUN_SYSTEM_TESTS="${UMMU_RUN_SYSTEM_TESTS:-0}"
RUN_KERNEL_TESTS="${UMMU_RUN_KERNEL_TESTS:-0}"
ENABLE_COVERAGE="${UMMU_ENABLE_COVERAGE:-1}"
BUILD_ONLY="${UMMU_BUILD_ONLY:-1}"
JOBS="${UMMU_JOBS:-$(cpu_count)}"

CMAKE_BIN="${UMMU_CMAKE_BIN:-cmake}"
MAKE_BIN="${UMMU_MAKE_BIN:-make}"
CTEST_BIN="${UMMU_CTEST_BIN:-ctest}"
MAKE_BIN_OVERRIDDEN="${UMMU_MAKE_BIN+x}"

STATUS="PASS"
FAILED_STAGE="none"
EXIT_CODE=0
DETAILS=()
# 0 until finish() publishes the real outcome; the EXIT guard below uses it
# to detect exit paths that bypassed finish().
REPORT_FINALIZED=0

mkdir -p "${LOG_DIR}"

add_detail() {
    DETAILS+=("$*")
}

write_report() {
    # Direct stderr+exit on failure: finish() calls write_report, so routing
    # these errors back through finish would recurse. The header promises a
    # durable report on every path — when writing is impossible the runner
    # must fail loudly instead of exiting PASS with no report.
    if ! mkdir -p "${REPORT_DIR}" "${LOG_DIR}" 2>/dev/null; then
        echo "ERROR: cannot create report dir: ${REPORT_DIR}" >&2
        [ "${#DETAILS[@]}" -eq 0 ] || printf -- '- %s\n' "${DETAILS[@]}" >&2
        exit 1
    fi
    local tmp="${REPORT_DIR}/test_report.md.tmp"
    # Probe writability with a simple command: a redirection failure on a
    # brace group inside `if !` is reported as success by some bash builds
    # (observed on Git for Windows bash 5.3).
    if ! : > "${tmp}" 2>/dev/null; then
        echo "ERROR: cannot write report file: ${tmp}" >&2
        [ "${#DETAILS[@]}" -eq 0 ] || printf -- '- %s\n' "${DETAILS[@]}" >&2
        exit 1
    fi
    {
        echo "# UMMU UT Workflow Report"
        echo
        echo "- generated_at: $(timestamp)"
        echo "- Status: ${STATUS}"
        echo "- failed_stage: ${FAILED_STAGE}"
        echo "- exit_code: ${EXIT_CODE}"
        echo "- source_dir: ${SOURCE_DIR}"
        echo "- mode: ${RUN_MODE}"
        echo "- kernel_root: ${KERNEL_ROOT:-}"
        echo "- build_dir: ${BUILD_DIR}"
        echo "- report_dir: ${REPORT_DIR}"
        echo "- build_only: ${BUILD_ONLY}"
        echo "- system_tests: ${RUN_SYSTEM_TESTS}"
        echo "- kernel_tests: ${RUN_KERNEL_TESTS}"
        echo
        echo "## Details"
        if [ "${#DETAILS[@]}" -eq 0 ]; then
            echo "- No additional details."
        else
            local detail
            for detail in "${DETAILS[@]}"; do
                printf -- "- %s\n" "${detail}"
            done
        fi
        echo
        echo "## Logs"
        local log
        for log in "${LOG_DIR}"/*.log; do
            [ -e "${log}" ] || continue
            printf -- "- %s\n" "$(basename "${log}")"
        done
    } > "${tmp}"
    if ! mv "${tmp}" "${REPORT_DIR}/test_report.md"; then
        echo "ERROR: cannot finalize report at ${REPORT_DIR}/test_report.md" >&2
        cat "${tmp}" >&2 2>/dev/null || true
        exit 1
    fi
}

finish() {
    local code="$1"
    local stage="$2"
    local message="$3"
    # Flag first: write_report failure paths exit directly, and the EXIT
    # guard must not recurse into another write attempt.
    REPORT_FINALIZED=1
    EXIT_CODE="${code}"
    FAILED_STAGE="${stage}"
    if [ "${code}" -eq 0 ]; then
        STATUS="PASS"
    else
        STATUS="FAIL"
    fi
    [ -z "${message}" ] || add_detail "${message}"
    write_report
    exit "${code}"
}

finalize_unfinished() {
    # Last-resort durable record: an exit path that bypassed finish() must
    # not leave this REPORT_DIR showing a stale PASS from an earlier run.
    # Fail closed, mirroring the runner_error semantics of the remote UT
    # runners' bootstrap records.
    if [ "${REPORT_FINALIZED}" -ne 1 ]; then
        REPORT_FINALIZED=1
        STATUS="FAIL"
        FAILED_STAGE="${FAILED_STAGE:-runner}"
        EXIT_CODE="${EXIT_CODE:-1}"
        [ "${EXIT_CODE}" -ne 0 ] || EXIT_CODE=1
        add_detail "runner exited without a finalized report (abnormal termination); fail-closed record restored"
        write_report 2>/dev/null || true
        exit "${EXIT_CODE}"
    fi
}

tail_log() {
    local log_file="$1"
    if [ -f "${log_file}" ]; then
        tail -n 40 "${log_file}" | tr '\n' ' ' | sed 's/[[:space:]][[:space:]]*/ /g'
    fi
}

run_logged() {
    local stage="$1"
    local log_name="$2"
    local work_dir="$3"
    shift 3
    local log_file="${LOG_DIR}/${log_name}.log"
    local stage_timeout="${UMMU_STAGE_TIMEOUT:-3600}"

    {
        printf '$'
        local arg
        for arg in "$@"; do
            printf ' %q' "${arg}"
        done
        printf '\n'
    } > "${log_file}"

    # A hung binary used to hang the whole runner — no durable report at all.
    # No `--` separator: Git for Windows' timeout treats it as the command.
    if command -v timeout >/dev/null 2>&1; then
        (cd "${work_dir}" && timeout "${stage_timeout}" "$@" >> "${log_file}" 2>&1)
    else
        (cd "${work_dir}" && "$@" >> "${log_file}" 2>&1)
    fi
    local code=$?
    if [ "${code}" -ne 0 ]; then
        local timeout_note=""
        [ "${code}" -eq 124 ] && timeout_note=" (stage timeout ${stage_timeout}s)"
        finish "${code}" "${stage}" "${stage} failed with exit ${code}${timeout_note}: $(tail_log "${log_file}")"
    fi
    return 0
}

find_kernel_root() {
    local dir="$1"
    while [ "${dir}" != "/" ] && [ -n "${dir}" ]; do
        if [ -f "${dir}/Makefile" ] && [ -d "${dir}/drivers" ] && [ -d "${dir}/include" ]; then
            printf '%s\n' "${dir}"
            return 0
        fi
        local parent
        parent="$(dirname "${dir}")"
        if [ "${parent}" = "${dir}" ]; then
            return 1
        fi
        dir="${parent}"
    done
    return 1
}

select_kbuild_make() {
    if [ -z "${MAKE_BIN_OVERRIDDEN}" ] && command -v gmake >/dev/null 2>&1; then
        MAKE_BIN="$(command -v gmake)"
        add_detail "kbuild make selected: ${MAKE_BIN}"
    fi
}

abspath_dir() {
    (cd "$1" 2>/dev/null && pwd)
}

preflight() {
    if [ ! -d "${SOURCE_DIR}" ]; then
        finish 1 "preflight" "UMMU_SOURCE_DIR does not exist: ${SOURCE_DIR}"
    fi
    local source_dir_abs
    source_dir_abs="$(abspath_dir "${SOURCE_DIR}")" || \
        finish 1 "preflight" "cannot resolve UMMU_SOURCE_DIR: ${SOURCE_DIR}"
    SOURCE_DIR="${source_dir_abs}"
    if [ -z "${BUILD_DIR}" ]; then
        BUILD_DIR="${SOURCE_DIR}/build"
    else
        mkdir -p "${BUILD_DIR}"
        local build_dir_abs
        build_dir_abs="$(abspath_dir "${BUILD_DIR}")" || \
            finish 1 "preflight" "cannot resolve UMMU_BUILD_DIR: ${BUILD_DIR}"
        BUILD_DIR="${build_dir_abs}"
    fi
    if [ -n "${KERNEL_ROOT}" ]; then
        local kernel_root_abs
        kernel_root_abs="$(abspath_dir "${KERNEL_ROOT}")" || \
            finish 1 "preflight" "cannot resolve UMMU_KERNEL_ROOT: ${KERNEL_ROOT}"
        KERNEL_ROOT="${kernel_root_abs}"
    fi
    # run_logged writes the log header in the caller's cwd but appends the
    # command output after cd-ing into the build dir: a relative REPORT_DIR
    # resolves differently in the two places and the command never runs
    # ("No such file or directory" — a deterministic false failure).
    mkdir -p "${REPORT_DIR}"
    local report_dir_abs
    report_dir_abs="$(abspath_dir "${REPORT_DIR}")" || \
        finish 1 "preflight" "cannot resolve UMMU_REPORT_DIR: ${REPORT_DIR}"
    REPORT_DIR="${report_dir_abs}"
    LOG_DIR="${REPORT_DIR}/logs"
    case "${BUILD_ONLY}" in
        0|1)
            ;;
        *)
            finish 1 "preflight" "UMMU_BUILD_ONLY must be 0 or 1: ${BUILD_ONLY}"
            ;;
    esac
    case "${RUN_MODE}" in
        auto)
            if [ -f "${SOURCE_DIR}/CMakeLists.txt" ]; then
                RUN_MODE="cmake"
            elif [ -f "${SOURCE_DIR}/Makefile" ] && [ -f "${SOURCE_DIR}/Kconfig" ]; then
                RUN_MODE="kbuild"
            else
                finish 1 "preflight" "UMMU_SOURCE_DIR is neither CMake nor Kbuild source: ${SOURCE_DIR}"
            fi
            ;;
        cmake|kbuild)
            ;;
        *)
            finish 1 "preflight" "UMMU_RUN_MODE must be auto, cmake, or kbuild: ${RUN_MODE}"
            ;;
    esac

    if [ "${RUN_MODE}" = "cmake" ]; then
        command -v "${MAKE_BIN}" >/dev/null 2>&1 || finish 1 "preflight" "make not found: ${MAKE_BIN}"
        if [ ! -f "${SOURCE_DIR}/CMakeLists.txt" ]; then
            finish 1 "preflight" "UMMU_SOURCE_DIR is missing CMakeLists.txt: ${SOURCE_DIR}"
        fi
        command -v "${CMAKE_BIN}" >/dev/null 2>&1 || finish 1 "preflight" "cmake not found: ${CMAKE_BIN}"
        command -v "${CTEST_BIN}" >/dev/null 2>&1 || finish 1 "preflight" "ctest not found: ${CTEST_BIN}"
        mkdir -p "${BUILD_DIR}"
        return 0
    fi

    select_kbuild_make
    command -v "${MAKE_BIN}" >/dev/null 2>&1 || finish 1 "preflight" "make not found: ${MAKE_BIN}"

    if [ ! -f "${SOURCE_DIR}/Makefile" ] || [ ! -f "${SOURCE_DIR}/Kconfig" ]; then
        finish 1 "preflight" "Kbuild UMMU_SOURCE_DIR requires Makefile and Kconfig: ${SOURCE_DIR}"
    fi
    if [ -z "${KERNEL_ROOT}" ]; then
        KERNEL_ROOT="$(find_kernel_root "${SOURCE_DIR}")" || true
    fi
    if [ -z "${KERNEL_ROOT}" ] || [ ! -f "${KERNEL_ROOT}/Makefile" ]; then
        finish 1 "preflight" "UMMU_KERNEL_ROOT is required for Kbuild source: ${SOURCE_DIR}"
    fi
    if [ "${BUILD_ONLY}" != "1" ] && [ "${RUN_KERNEL_TESTS}" != "1" ]; then
        finish 1 "preflight" "Kbuild verification requires UMMU_BUILD_ONLY=1 or UMMU_RUN_KERNEL_TESTS=1"
    fi
}

run_kbuild() {
    run_logged \
        "kbuild" \
        "kbuild" \
        "${KERNEL_ROOT}" \
        "${MAKE_BIN}" \
        "-C" \
        "${KERNEL_ROOT}" \
        "M=${SOURCE_DIR}" \
        "-j${JOBS}" \
        "modules"
    add_detail "kbuild modules completed"
}

run_unit_tests() {
    local unit_binary="${UMMU_UNIT_BINARY:-${BUILD_DIR}/tests/unit/ummu_tests}"
    local log_file="${LOG_DIR}/unit.log"
    local xml_file="${REPORT_DIR}/gtest_results.xml"

    if [ -x "${unit_binary}" ]; then
        run_logged "unit" "unit" "${BUILD_DIR}" "${unit_binary}" "--gtest_output=xml:${xml_file}"
    else
        add_detail "unit binary not found, falling back to ctest: ${unit_binary}"
        run_logged "unit" "unit" "${BUILD_DIR}" "${CTEST_BIN}" "--output-on-failure" "--no-tests=error"
    fi

    if grep -q "\[  FAILED  \]" "${log_file}"; then
        finish 1 "unit" "unit test output contains failures: $(tail_log "${log_file}")"
    fi
    # Skipped/disabled cases do not satisfy required verification — a run
    # where everything was skipped is as green-less as zero tests (the
    # remote UT runners enforce the same rule).
    if grep -q "\[  SKIPPED  \]\|\*\*\*Skipped\|\*\*\*Not Run (Disabled)" "${log_file}"; then
        finish 1 "unit" "skipped or disabled cases do not satisfy required verification: $(tail_log "${log_file}")"
    fi
    if grep -q "Running 0 tests" "${log_file}"; then
        finish 1 "unit" "zero tests executed: $(tail_log "${log_file}")"
    fi
    if ! grep -Eq "\[  PASSED  \]|[1-9][0-9]*% tests passed|out of [1-9][0-9]*" "${log_file}"; then
        finish 1 "unit" "zero tests or unrecognized test output: $(tail_log "${log_file}")"
    fi
    add_detail "unit tests completed"
}

run_system_tests() {
    if [ "${RUN_SYSTEM_TESTS}" != "1" ]; then
        add_detail "system tests skipped: UMMU_RUN_SYSTEM_TESTS is not 1"
        return 0
    fi

    if [ ! -e "${DEVICE_NODE}" ]; then
        finish 1 "system" "device node unavailable: ${DEVICE_NODE}"
    fi

    local system_binary="${UMMU_SYSTEM_BINARY:-${BUILD_DIR}/tests/system/ummu_system_tests}"
    if [ ! -x "${system_binary}" ]; then
        finish 1 "system" "system test binary not executable: ${system_binary}"
    fi
    local log_file="${LOG_DIR}/system.log"
    run_logged "system" "system" "${BUILD_DIR}" "${system_binary}"
    # Content checks mirror run_unit_tests: exit code alone let a binary
    # that ran nothing (or printed nothing recognizable) count as a pass.
    if grep -q "\[  FAILED  \]" "${log_file}"; then
        finish 1 "system" "system test output contains failures: $(tail_log "${log_file}")"
    fi
    if grep -q "\[  SKIPPED  \]\|\*\*\*Skipped\|\*\*\*Not Run (Disabled)" "${log_file}"; then
        finish 1 "system" "skipped or disabled cases do not satisfy required verification: $(tail_log "${log_file}")"
    fi
    if grep -q "Running 0 tests" "${log_file}"; then
        finish 1 "system" "zero tests executed: $(tail_log "${log_file}")"
    fi
    if ! grep -Eq "\[  PASSED  \]|[1-9][0-9]*% tests passed|out of [1-9][0-9]*|\bPASS\b|\bOK\b" "${log_file}"; then
        finish 1 "system" "no positive test evidence in system output: $(tail_log "${log_file}")"
    fi
    add_detail "system tests completed"
}

run_kernel_tests() {
    if [ "${RUN_KERNEL_TESTS}" != "1" ]; then
        add_detail "kernel tests skipped: UMMU_RUN_KERNEL_TESTS is not 1"
        return 0
    fi

    local kernel_dir="${UMMU_KERNEL_DIR:-}"
    if [ -z "${kernel_dir}" ] || [ ! -d "${kernel_dir}" ]; then
        finish 1 "kernel" "UMMU_KERNEL_DIR is required for kernel tests"
    fi
    if [ ! -x "${kernel_dir}/tools/testing/kunit/kunit.py" ]; then
        finish 1 "kernel" "kunit.py not executable under UMMU_KERNEL_DIR"
    fi

    run_logged \
        "kernel" \
        "kernel" \
        "${kernel_dir}" \
        "${kernel_dir}/tools/testing/kunit/kunit.py" \
        "run" \
        "--arch=${UMMU_KUNIT_ARCH:-arm64}" \
        "--kconfig_add=CONFIG_UMMU_KUNIT_TESTS=y"
    add_detail "kernel tests completed"
}

run_coverage() {
    if [ "${ENABLE_COVERAGE}" = "0" ]; then
        add_detail "coverage skipped: UMMU_ENABLE_COVERAGE is 0"
        return 0
    fi
    if ! command -v lcov >/dev/null 2>&1; then
        add_detail "coverage collection skipped: lcov not found"
        return 0
    fi

    local log_file="${LOG_DIR}/coverage.log"
    {
        echo '$ lcov --capture --directory . --output-file coverage.info --rc branch_coverage=1'
    } > "${log_file}"
    (cd "${BUILD_DIR}" && lcov --capture --directory . --output-file coverage.info --rc branch_coverage=1 >> "${log_file}" 2>&1)
    local code=$?
    if [ "${code}" -ne 0 ]; then
        add_detail "coverage collection failed with exit ${code}: $(tail_log "${log_file}")"
        return 0
    fi
    cp "${BUILD_DIR}/coverage.info" "${REPORT_DIR}/coverage.info" 2>/dev/null || true
    add_detail "coverage collected: coverage.info"
}

main() {
    # Fail-closed bootstrap record (the in_progress semantics of the remote
    # UT runners): until finish() publishes the real outcome, the report
    # shows this run as FAIL, never a stale PASS from an earlier run.
    STATUS="FAIL"
    FAILED_STAGE="runner"
    EXIT_CODE=1
    add_detail "report not finalized: runner starting"
    write_report
    STATUS="PASS"
    FAILED_STAGE="none"
    EXIT_CODE=0
    add_detail "runner started"
    preflight
    # Stale evidence from a previous run in the same REPORT_DIR must not
    # outlive this one: a configure/build failure used to leave the previous
    # run's green gtest_results.xml sitting next to the fresh failure report
    # (the ubus runner clears stale evidence for the same reason).
    rm -f "${REPORT_DIR}/gtest_results.xml"

    if [ "${RUN_MODE}" = "kbuild" ]; then
        run_kbuild
        if [ "${BUILD_ONLY}" = "1" ]; then
            add_detail "build-only mode: tests intentionally not run"
            finish 0 "none" "UMMU Kbuild build-only workflow completed"
        fi
        run_kernel_tests
        finish 0 "none" "UMMU Kbuild workflow completed"
    fi

    local coverage_flag="ON"
    [ "${ENABLE_COVERAGE}" = "0" ] && coverage_flag="OFF"
    local system_flag="OFF"
    [ "${RUN_SYSTEM_TESTS}" = "1" ] && system_flag="ON"

    run_logged \
        "configure" \
        "configure" \
        "${BUILD_DIR}" \
        "${CMAKE_BIN}" \
        "${SOURCE_DIR}" \
        "-DBUILD_TESTS=ON" \
        "-DBUILD_SYSTEM_TESTS=${system_flag}" \
        "-DENABLE_COVERAGE=${coverage_flag}"

    run_logged "build" "build" "${BUILD_DIR}" "${MAKE_BIN}" "-j${JOBS}"
    if [ "${BUILD_ONLY}" = "1" ]; then
        add_detail "build-only mode: tests intentionally not run"
        finish 0 "none" "UMMU CMake build-only workflow completed"
    fi
    run_unit_tests
    run_system_tests
    run_kernel_tests
    run_coverage

    finish 0 "none" "UMMU UT workflow completed"
}

trap finalize_unfinished EXIT
main "$@"
