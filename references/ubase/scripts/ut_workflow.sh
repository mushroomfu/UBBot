#!/usr/bin/env bash
# UBASE LLT runner — remote-only compile/run on configured SSH host.
# Never runs the test binary on the Windows control host.
set -euo pipefail

die() {
	echo "ERROR: $*" >&2
	# Pre-pipeline failures (config/usage/patch series) must stay inspectable
	# through the durable record: die() may run before stdout is redirected
	# into OUT_TXT, so mirror the message into the run log explicitly.
	if [[ -n "${OUT_TXT:-}" ]]; then
		printf 'ERROR: %s\n' "$*" >> "$OUT_TXT"
	fi
	exit 1
}

find_python() {
	local candidate
	if [[ -n "${PYTHON:-}" ]]; then
		candidate="$PYTHON"
		if command -v cygpath >/dev/null 2>&1; then
			candidate="$(cygpath -u "$candidate")"
		fi
		"$candidate" -c 'import sys; sys.exit(sys.version_info.major != 3)' >/dev/null 2>&1 || die "PYTHON is not a usable Python 3 interpreter: $PYTHON"
		PYTHON_BIN="$candidate"
		return
	fi
	for candidate in python3 python; do
		if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(sys.version_info.major != 3)' >/dev/null 2>&1; then
			PYTHON_BIN="$candidate"
			return
		fi
	done
	die "Python 3 is required (set PYTHON or provide python3/python on PATH)"
}

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
# The per-module runner lives at <bundle>/references/<module>/scripts/, so the
# bundle root (skills/, agents/, references/) is three levels up; shared
# workflow tools such as patch_series.py resolve from there.
BUNDLE_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"
# Prefer Desktop (kernel + llt siblings); allow override
DESKTOP="${UB_DESKTOP:-$(cd "${ROOT}/.." && pwd)}"
# Config resolution: UB_UT_CONFIG env > ut_test_config.local.ini > ut_test_config.ini
if [[ -n "${UB_UT_CONFIG:-}" ]]; then
	INI="${UB_UT_CONFIG}"
elif [[ -f "${SCRIPT_DIR}/ut_test_config.local.ini" ]]; then
	INI="${SCRIPT_DIR}/ut_test_config.local.ini"
else
	INI="${SCRIPT_DIR}/ut_test_config.ini"
fi
CASE_ID=""
COMPILE_ALL=0
CLEANUP=0
BASELINE=0
ALLOW_RESET="${UB_UT_ALLOW_RESET:-0}"
PATCH_DIR="${UB_PATCH_DIR:-}"
PATCH_FILES=()
LLT_REPO="${UB_LLT_REPO:-https://atomgit.com/UB_DEVELOP/llt}"
MOCKCPP_REPO="${UB_MOCKCPP_REPO:-https://atomgit.com/UB_DEVELOP/mockcpp}"
KERNEL_REPO="${UB_KERNEL_REPO:-}"
KERNEL_BRANCH="${UB_KERNEL_BRANCH:-}"

for arg in "$@"; do
	case "$arg" in
	--compile-all) COMPILE_ALL=1 ;;
	--cleanup) CLEANUP=1 ;;
	--baseline) BASELINE=1 ;;
	--allow-reset) ALLOW_RESET=1 ;;
	--case-id=*) CASE_ID="${arg#--case-id=}" ;;
	--patch-dir=*) PATCH_DIR="${arg#--patch-dir=}" ;;
	*) die "unknown option: ${arg}" ;;
	esac
done

validate_remote_path() {
	local label="$1" path="$2"
	local -a parts
	local component depth=0

	if [[ "$path" != /* || "$path" == "/" ]]; then
		die "unsafe $label in $INI: $path (must be an absolute path)"
	fi
	# Character whitelist (defense in depth on top of the metacharacter ban):
	# a value that survived quoting tricks with other bytes must not reach ssh.
	if [[ ! "$path" =~ ^[A-Za-z0-9_./:@-]+$ ]]; then
		die "unsafe $label in $INI: $path (only [A-Za-z0-9_./:@-] are allowed in remote paths)"
	fi
	if [[ "$path" == *..* ]]; then
		die "unsafe $label in $INI: $path (must not contain '..' or consecutive dots)"
	fi
	case "/${path#/}/" in
	*/./*|*/../*) die "unsafe $label in $INI: $path (must not contain '.' or '..' path components)" ;;
	esac

	IFS='/' read -r -a parts <<< "${path#/}"
	for component in "${parts[@]}"; do
		[[ -n "$component" && "$component" != "." ]] || continue
		[[ "$component" != ".." ]] || die "unsafe $label in $INI: $path (must not contain '..')"
		depth=$((depth + 1))
	done

	# Destructive remote commands (rm -rf/symlink replacement) live behind
	# ensure_remote_symlink, which compares readlink -f targets before doing
	# anything; the depth floor only keeps ${REMOTE_UT}/.. off the filesystem
	# root. Two components (e.g. /ub_dev/llt) are fine.
	if ((depth < 2)); then
		die "unsafe $label in $INI: $path (must have at least two path components)"
	fi
}

load_ini() {
	[[ -f "$INI" ]] || die "missing config $INI"
	# Single-pass value reader. The old per-key awk stripped ALL spaces from
	# the value ("my user" became "myuser") and glued inline comments into it
	# ("ip=1.2.3.4  # prod" became "1.2.3.4#prod"). Now: strip a trailing
	# " #..."/" ;..." comment, then trim surrounding whitespace; values keep
	# internal spaces and characters after a further '=' (URLs).
	ini_get() {
		local key="$1"
		awk -v k="$key" '
			{
				line = $0
				sub(/\r$/, "", line)
				if (line ~ "^[[:space:]]*" k "[[:space:]]*=") {
					sub(/^[^=]*=/, "", line)
					sub(/[[:space:]][#;].*$/, "", line)
					sub(/^[[:space:]]+/, "", line)
					sub(/[[:space:]]+$/, "", line)
					print line
					exit
				}
			}
		' "$INI"
	}
	SSH_HOST="$(ini_get ip)"
	SSH_USER="$(ini_get username)"
	SSH_PORT="$(ini_get port)"
	SSH_KEY="$(ini_get private_key_path)"
	REMOTE_KERNEL="$(ini_get remote_code_path)"
	# A receipt generation may pin its own remote llt directory; the INI value
	# is the default, not the override.
	REMOTE_UT="${UB_UT_REMOTE_DIR:-$(ini_get remote_ut_path)}"
	SSH_PORT="${SSH_PORT:-22}"
	SSH_KEY="${SSH_KEY/#\~/$HOME}"
	[[ -n "$SSH_HOST" && -n "$SSH_USER" ]] || die "bad server section in $INI"
	# Port must be numeric and in range; user/host must match a whitelist and
	# must not start with '-' (option injection into the ssh command line).
	[[ "$SSH_PORT" =~ ^[0-9]{1,5}$ ]] || die "bad SSH port in $INI"
	((10#$SSH_PORT > 0 && 10#$SSH_PORT <= 65535)) || die "bad SSH port in $INI"
	[[ "$SSH_USER" =~ ^[A-Za-z0-9_.-]+$ && "$SSH_HOST" =~ ^[A-Za-z0-9_.:-]+$ && "$SSH_HOST" != -* ]] || die "invalid SSH user/host in $INI"
	[[ -n "$REMOTE_KERNEL" && -n "$REMOTE_UT" ]] || die "remote_code_path and remote_ut_path are required in $INI"
	KERNEL_REPO="$(ini_get kernel_repo_url)"
	KERNEL_BRANCH="$(ini_get kernel_branch)"
	KERNEL_REPO="${UB_KERNEL_REPO:-${KERNEL_REPO:-https://atomgit.com/openeuler/kernel}}"
	KERNEL_BRANCH="${UB_KERNEL_BRANCH:-${KERNEL_BRANCH:-OLK-6.6}}"
	# llt/mockcpp repo URLs: env override > ini key > built-in default (the
	# ini keys used to be silently ignored even though the template documents
	# them).
	local ini_llt_repo ini_mockcpp_repo
	ini_llt_repo="$(ini_get llt_repo_url)"
	ini_mockcpp_repo="$(ini_get mockcpp_repo_url)"
	LLT_REPO="${UB_LLT_REPO:-${ini_llt_repo:-${LLT_REPO}}}"
	MOCKCPP_REPO="${UB_MOCKCPP_REPO:-${ini_mockcpp_repo:-${MOCKCPP_REPO}}}"
	validate_remote_path "remote_code_path" "$REMOTE_KERNEL"
	validate_remote_path "remote_ut_path" "$REMOTE_UT"
}

ssh_cmd() {
	ssh -o BatchMode=yes -o ConnectTimeout=30 -o StrictHostKeyChecking=accept-new \
		-p "$SSH_PORT" ${SSH_KEY:+-i "$SSH_KEY"} "${SSH_USER}@${SSH_HOST}" "$@"
}

# Bash-side JSON escaping is kept for any writer that does not go through
# write_result's Python (which owns JSON correctness for the result schema,
# including case_id/log_path/errors escaping).
json_escape() {
	local value="$1"
	value="${value//\\/\\\\}"
	value="${value//\"/\\\"}"
	value="${value//$'\n'/\\n}"
	value="${value//$'\r'/\\r}"
	value="${value//$'\t'/\\t}"
	printf '%s' "$value"
}

remote_quote() {
	printf '%q' "$1"
}

# Idempotent remote symlink. Never rm -rf a real directory: with the template
# sibling layout (remote_code_path=<root>/kernel, remote_ut_path=<root>/llt)
# the link path ${REMOTE_UT}/../kernel IS the kernel tree, and the old
# "rm -rf + ln -sfn" deleted it. Only a symlink is replaced; a real path is
# reused when it already resolves to the target, refused otherwise.
ensure_remote_symlink() {
	local src="$1" link="$2"
	ssh_cmd "
		set -e
		src=$(remote_quote "$src")
		link=$(remote_quote "$link")
		mkdir -p \"\$(dirname \"\$link\")\"
		if [[ -e \"\$link\" || -L \"\$link\" ]]; then
			resolved=\$(readlink -f \"\$link\" 2>/dev/null || true)
			target=\$(readlink -f \"\$src\")
			if [[ \"\$resolved\" == \"\$target\" ]]; then
				exit 0
			fi
			if [[ -L \"\$link\" ]]; then
				rm -f \"\$link\"
			else
				echo \"ERROR: \$link exists and does not resolve to \$src; refusing to replace it\" >&2
				exit 1
			fi
		fi
		ln -sfn \"\$src\" \"\$link\"
	"
}

if [[ "$CLEANUP" -eq 1 ]]; then
	load_ini
	ssh_cmd "rm -rf $(remote_quote "${REMOTE_UT}/build") || true"
	echo "remote cleanup done"
	exit 0
fi

for _timeout_var in UB_UT_CMAKE_TIMEOUT UB_UT_MAKE_TIMEOUT UB_UT_CTEST_TIMEOUT; do
	[[ -z "${!_timeout_var:-}" || "${!_timeout_var}" =~ ^[0-9]+$ ]] || die "${_timeout_var} must be a number of seconds"
done

# Frozen-input overrides (receipt generations pin their own copies); the
# Desktop layout stays the default. Normalize through cygpath where present:
# a Windows-style override (C:\...) must survive dirname/basename and tar
# member naming on the control host.
LLT_LOCAL="${UB_UT_LLT_LOCAL:-${DESKTOP}/llt}"
KERNEL_LOCAL="${UB_UT_KERNEL_LOCAL:-${DESKTOP}/kernel}"
if command -v cygpath >/dev/null 2>&1; then
	LLT_LOCAL="$(cygpath -u "$LLT_LOCAL")"
	KERNEL_LOCAL="$(cygpath -u "$KERNEL_LOCAL")"
fi
# Ensure the local llt scaffold BEFORE creating the state/log directories:
# the mkdir below used to create ${DESKTOP}/llt itself, which made the
# "clone when missing" branch unreachable — a fresh machine died on
# "local llt incomplete" instead of cloning. Only --compile-all runs manage
# llt (--cleanup must not clone), and a frozen UB_UT_LLT_LOCAL input is the
# caller's property and is never replaced.
if [[ -z "${UB_UT_LLT_LOCAL:-}" && "$COMPILE_ALL" -eq 1 && ! -f "${LLT_LOCAL}/CMakeLists.txt" ]]; then
	if [[ -d "${LLT_LOCAL}" ]]; then
		# Only our own state/log dirs (left by a previous failed bootstrap)
		# may be cleared away; any other content is not ours to delete.
		if [[ -n "$(ls -A "${LLT_LOCAL}" | grep -vE '^(ut_state|ut_logs)$' || true)" ]]; then
			die "local llt incomplete (unexpected content besides ut_state/ut_logs, and no CMakeLists.txt) at ${LLT_LOCAL}"
		fi
		rm -rf "${LLT_LOCAL}"
	fi
	echo "local llt missing at ${LLT_LOCAL}, cloning from ${LLT_REPO}..."
	if ! git clone "$LLT_REPO" "$LLT_LOCAL"; then
		die "failed to clone llt from ${LLT_REPO}; please create llt scaffold manually or check network"
	fi
fi

# Mutable run state lives outside a generation's frozen LLT input snapshot
# (UB_UT_LLT_LOCAL) and inside the receipt generation directory when one is
# active: overlapping receipt executions must derive their verdict only from
# their own generation's state and log, never another run's shared files.
if [[ -n "${UB_VERIFICATION_REPORT_DIR:-}" ]]; then
	STATE_DIR="${UB_VERIFICATION_REPORT_DIR}/ut_state"
	LOG_DIR="${UB_VERIFICATION_REPORT_DIR}/ut_logs"
else
	STATE_DIR="${DESKTOP}/llt/ut_state"
	LOG_DIR="${DESKTOP}/llt/ut_logs"
fi
mkdir -p "${STATE_DIR}" "${LOG_DIR}"

OUT_TXT="${STATE_DIR}/test_output.txt"
RESULT_JSON="${STATE_DIR}/compile_result.json"
: > "$OUT_TXT"
# Fail closed even when interpreter discovery itself fails. A full per-case
# running result replaces this bootstrap record once Python is available.
printf '%s\n' '{"success":false,"exit_code":1,"error_type":"runner_error","errors":["Python 3 unavailable; verification did not start"],"summary":{"total":0,"passed":0,"failed":0,"duration":0}}' > "${RESULT_JSON}.tmp-$$"
mv -f "${RESULT_JSON}.tmp-$$" "$RESULT_JSON"
find_python
BUILD_START=$(date +%s)
UT_OWNER_PID="$BASHPID"

write_result() {
	"$PYTHON_BIN" - "$OUT_TXT" "$RESULT_JSON" "$CASE_ID" "${SSH_USER:-}@${SSH_HOST:-}" "$BUILD_START" "$1" "$2" <<'PY'
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

log, destination, case_id, remote, started, native_code, phase = sys.argv[1:]
code = int(native_code)
text = Path(log).read_text(encoding='utf-8', errors='replace')
# CTest completion rows, not its separate failed-test list, account for tests.
completion = re.compile(r'^\s*(\d+)/(\d+)\s+Test\s+#(\d+):.*?\.{2,}\s+(.*?)\s*$', re.M)
rows = completion.findall(text)
passed = sum(status.startswith('Passed') for _, _, _, status in rows)
disabled = sum(status.startswith('***Not Run (Disabled)') for _, _, _, status in rows)
skipped = disabled + sum(status.startswith('***Skipped') for _, _, _, status in rows)
total = len(rows)
failed = total - passed - skipped
summaries = re.findall(r'\d+% tests passed, (\d+) tests failed out of (\d+)', text)
consistent = (len(summaries) == 1 and summaries[0] == (str(failed), str(total - disabled))
              and len({test_id for _, _, test_id, _ in rows}) == total
              and all(int(count) == total for _, count, _, _ in rows))
# Test names are user text: a passing case may be named "error:errno" or
# "Segmentation fault". Their completion status above, not the name, decides
# their result. Keep failure diagnostics from compiler/test output intact.
diagnostics = completion.sub('', text)
diagnostic_error = re.search(r'\[\s*FAILED\s*\]|CMake Error|error:|Segmentation fault|make(?:\[\d+\])?: \*\*\*', diagnostics, re.I)
success = phase == 'complete' and code == 0 and passed > 0 and failed == 0 and skipped == 0 and consistent and not diagnostic_error
errors = []
if phase == 'running':
    error_type = 'in_progress'
elif success:
    error_type = ''
elif not rows and not re.search(r'CMake Error|make(?:\[\d+\])?: \*\*\*', text, re.I):
    error_type = 'runner_error'
    errors.append('setup/deploy failed before any test completion')
    code = code or 1
else:
    error_type = 'compile_error' if re.search(r'CMake Error|make(?:\[\d+\])?: \*\*\*', text, re.I) else 'test_failure'
    if code:
        errors.append('runner exited with status ' + str(code))
    if skipped:
        errors.append('skipped or disabled cases do not satisfy required verification')
    if not passed:
        errors.append('no test passed and ran')
    if not consistent:
        errors.append('missing or inconsistent CTest summary')
    if diagnostic_error:
        errors.append('failure diagnostic in native output')
    code = code or 1
data = {'success': bool(success), 'case_id': case_id,
        'summary': {'total': total, 'passed': passed, 'failed': failed,
                    'skipped': skipped, 'duration': max(0, int(time.time()) - int(started))},
        'log_path': log, 'error_type': error_type, 'errors': errors,
        'remote': remote, 'exit_code': None if phase == 'running' else code}
fd, temporary = tempfile.mkstemp(prefix=Path(destination).name + '.', dir=Path(destination).parent)
try:
    with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
        json.dump(data, stream, ensure_ascii=False)
        stream.write('\n')
    os.replace(temporary, destination)
finally:
    if os.path.exists(temporary):
        os.unlink(temporary)
sys.exit(0 if phase == 'running' else code)
PY
}

finish() {
	local code="$1" state_code
	# Only the owning shell writes the terminal record; a nested context that
	# somehow inherits the trap must not overwrite the run's result.
	[[ "$BASHPID" == "$UT_OWNER_PID" ]] || return "$code"
	trap - EXIT
	set +e
	# The run log is written directly to OUT_TXT (no tee: an async tee could
	# still be flushing when the parser reads the file). Echo it back to the
	# caller's stdout via the saved fd so nothing is lost from the pipe.
	if { true >&9; } 2>/dev/null; then
		cat "${OUT_TXT}" >&9 2>/dev/null || true
	fi
	write_result "$code" complete
	state_code=$?
	[[ "$code" -ne 0 ]] || code="$state_code"
	exit "$code"
}
trap 'finish $?' EXIT
# Publish the in_progress record before any remote work: consumers must see
# exit_code null (never a stale completed state) while this run owns the tree.
write_result 0 running

load_ini
# The receipt binding pins the expected patched tree hash; a malformed
# digest can never match, so reject it here with a clear durable record
# (after the bootstrap write) instead of a confusing late tree mismatch.
[[ -z "${UB_EXPECTED_KERNEL_TREE:-}" || "$UB_EXPECTED_KERNEL_TREE" =~ ^([0-9a-f]{40}|[0-9a-f]{64})$ ]] || die "invalid expected kernel tree digest"
[[ "$COMPILE_ALL" -eq 1 ]] || die "usage: $0 --compile-all [--case-id=ID] [--patch-dir=PATH] [--baseline] [--allow-reset] | --cleanup"
[[ -d "$KERNEL_LOCAL/drivers/ub/ubase" ]] || die "missing kernel drivers at $KERNEL_LOCAL"

if [[ "$BASELINE" -eq 1 ]]; then
	echo "baseline mode (pre-dev RED): skip patch apply, test remote baseline source"
else
	[[ -n "$PATCH_DIR" && -d "$PATCH_DIR" ]] || die "missing patch dir (set --patch-dir=PATH or UB_PATCH_DIR env; compile must run before test, or pass --baseline for pre-dev RED)"
	# Deterministic, ambiguity-checked patch order from the shared series tool:
	# a plain nullglob glob could neither honor an explicit series file nor
	# reject ambiguous numeric names (p01 vs p1).
	PATCH_LIST=$(mktemp)
	if ! "$PYTHON_BIN" "${BUNDLE_ROOT}/skills/ub-workflow/scripts/patch_series.py" --directory "$PATCH_DIR" --nul > "$PATCH_LIST" 2>> "$OUT_TXT"; then
		rm -f "$PATCH_LIST"
		die "invalid patch series in $PATCH_DIR"
	fi
	mapfile -d '' -t PATCH_FILES < "$PATCH_LIST"
	rm -f "$PATCH_LIST"
	[[ ${#PATCH_FILES[@]} -gt 0 ]] || die "no .patch files in $PATCH_DIR"
fi

# 保存原 stdout（fd 9）后把整轮输出直接落盘：tee 是异步进程，曾存在"解析器
# 读取时 tee 尚未写完"的竞态；直接重定向 + finish 回显则完全同步。
exec 9>&1
exec > "${OUT_TXT}" 2>&1

set +e
(
	set -e
	echo "==== remote ut_workflow case_id=${CASE_ID} host=${SSH_USER}@${SSH_HOST} baseline=${BASELINE} ===="

	echo "== check remote kernel tree =="
	remote_kernel=$(remote_quote "${REMOTE_KERNEL}")
	if ! dirty=$(ssh_cmd "cd ${remote_kernel} && git status --porcelain"); then
		echo "ERROR: failed to inspect remote kernel tree" >&2
		exit 1
	fi
	if [[ -n "$dirty" ]]; then
		if [[ "$ALLOW_RESET" -ne 1 ]]; then
			echo "ERROR: remote kernel tree is dirty; refusing to reset without --allow-reset" >&2
			echo "$dirty" >&2
			exit 1
		fi
		if ! ssh_cmd "cd ${remote_kernel} && git reset --hard HEAD && git clean -fd"; then
			echo "ERROR: failed to reset remote kernel tree" >&2
			exit 1
		fi
		dirty=$(ssh_cmd "cd ${remote_kernel} && git status --porcelain")
		if [[ -n "$dirty" ]]; then
			echo "ERROR: remote kernel tree is not clean after reset" >&2
			echo "$dirty" >&2
			exit 1
		fi
	fi

	echo "== sync kernel baseline =="
	# 测试基线来自远程仓库（AtomGit），而不是编译机本地树的当前状态；
	# 上面的脏树检查已经保护了未提交内容。按 URL fetch，不依赖树自身的
	# remote 配置。
	if ! ssh_cmd "cd ${remote_kernel} && git fetch --depth 1 $(remote_quote "${KERNEL_REPO}") $(remote_quote "${KERNEL_BRANCH}")"; then
		echo "ERROR: failed to fetch kernel baseline from ${KERNEL_REPO} (${KERNEL_BRANCH})" >&2
		exit 1
	fi
	if ! ssh_cmd "cd ${remote_kernel} && git reset --hard FETCH_HEAD"; then
		echo "ERROR: failed to reset remote kernel tree to the fetched baseline" >&2
		exit 1
	fi

	echo "== apply patch to remote kernel tree =="

	# Create directories only after the optional reset/clean. Note: nothing
	# pre-creates ${REMOTE_UT}/../mockcpp — a real empty directory there makes
	# ln -sfn install the link INSIDE it (ln treats a real dir target as a
	# directory to place into); ensure_remote_symlink handles the link itself.
	ssh_cmd "mkdir -p $(remote_quote "${REMOTE_KERNEL}/drivers/ub") $(remote_quote "${REMOTE_KERNEL}/drivers/net/ub") $(remote_quote "${REMOTE_KERNEL}/include/ub") $(remote_quote "${REMOTE_UT}")"

	# Rollback state machine: the pre-apply clean check proves the tree was
	# pristine, so reversing this run's patches + git clean is always safe and
	# leaves the baseline ready for the next per-case run WITHOUT --allow-reset.
	APPLIED=()
	ROLLBACK_FAILED=0
	rollback_patches() {
		local i p pname
		if [[ ${#APPLIED[@]} -eq 0 ]]; then
			ssh_cmd "cd $(remote_quote "${REMOTE_KERNEL}") && git clean -fd" || true
			return 0
		fi
		echo "== rollback: reversing ${#APPLIED[@]} applied patch(es) =="
		for ((i=${#APPLIED[@]}-1; i>=0; i--)); do
			p="${APPLIED[$i]}"
			pname="$(basename "$p")"
			if ! cat "$p" | ssh_cmd "cd $(remote_quote "${REMOTE_KERNEL}") && git apply -R -"; then
				echo "ERROR: failed to reverse ${pname}; remote tree left dirty (next run needs --allow-reset or --clean)" >&2
				ROLLBACK_FAILED=1
			fi
		done
		ssh_cmd "cd $(remote_quote "${REMOTE_KERNEL}") && git clean -fd" || true
		if [[ "$ROLLBACK_FAILED" -ne 0 ]]; then
			# Return (not exit): an EXIT-trap exit would overwrite the
			# workflow's own failing status with the rollback's status.
			return 1
		fi
	}
	trap rollback_patches EXIT

	# 逐个 apply patch（来自 develop compile 子步骤产出的最终 patch）；baseline 模式（pre-dev RED）跳过，直接测基线源码
	if [[ "$BASELINE" -eq 0 ]]; then
		for p in "${PATCH_FILES[@]}"; do
			pname="$(basename "$p")"
			# 空 patch 文件必须显式拦截；git apply --check 同时拒绝已应用补丁。
			[[ -s "$p" ]] || { echo "ERROR: empty patch file ${pname}" >&2; exit 1; }
			echo "  checking ${pname}..."
			if ! cat "$p" | ssh_cmd "cd $(remote_quote "${REMOTE_KERNEL}") && git apply --check -"; then
				echo "ERROR: patch does not apply cleanly or is already applied: ${pname}" >&2
				exit 1
			fi
			echo "  applying ${pname}..."
			if ! cat "$p" | ssh_cmd "cd $(remote_quote "${REMOTE_KERNEL}") && git apply -"; then
				echo "ERROR: failed to apply ${pname}" >&2
				exit 1
			fi
			APPLIED+=("$p")
		done
	fi

	if [[ -n "${UB_EXPECTED_KERNEL_TREE:-}" ]]; then
		echo "== verify patched remote kernel tree =="
		# The fetched baseline plus this series must reproduce the reviewed
		# source tree exactly. A drifted upstream baseline can still accept
		# the patches while producing different content — without this check
		# the run would certify a PASS against source nobody reviewed. The
		# remote only EMITS the patched tree hash; this side compares it, so
		# a silent or unexecuting remote fails closed instead of passing the
		# gate vacuously. In --baseline mode the digest must name the
		# baseline tree instead.
		actual_tree="$(ssh_cmd "
			set -e
			cd ${remote_kernel}
			UB_UT_EXPECTED_INDEX=\$(mktemp)
			rm -f \"\$UB_UT_EXPECTED_INDEX\"
			trap 'rm -f \"\$UB_UT_EXPECTED_INDEX\" \"\$UB_UT_EXPECTED_INDEX.lock\"' EXIT
			GIT_INDEX_FILE=\"\$UB_UT_EXPECTED_INDEX\" git read-tree HEAD
			GIT_INDEX_FILE=\"\$UB_UT_EXPECTED_INDEX\" git add -A
			GIT_INDEX_FILE=\"\$UB_UT_EXPECTED_INDEX\" git write-tree
		")"
		if [[ "${actual_tree}" != "${UB_EXPECTED_KERNEL_TREE}" ]]; then
			echo "ERROR: patched kernel tree mismatch: expected ${UB_EXPECTED_KERNEL_TREE}, found ${actual_tree:-<no hash returned by remote>}" >&2
			exit 1
		fi
	fi

	echo "== deploy llt =="
	# Exclude run-local state/logs and the cloned .git: the old plain tar
	# pushed this machine's in-flight test_output.txt and stale
	# compile_result.json into the remote tree, leaving misleading evidence.
	# The member name follows the (possibly frozen) local llt directory.
	llt_parent="$(dirname "${LLT_LOCAL}")"
	llt_name="$(basename "${LLT_LOCAL}")"
	tar -C "${llt_parent}" --exclude="${llt_name}/ut_state" --exclude="${llt_name}/ut_logs" --exclude="${llt_name}/.git" -cf - "${llt_name}" | ssh_cmd "tar -C $(remote_quote "${REMOTE_UT}/..") -xf -"
	# ensure llt/../kernel and llt/../mockcpp layout on remote
	ensure_remote_symlink "${REMOTE_KERNEL}" "${REMOTE_UT}/../kernel"

	echo "== mockcpp =="
	# The remote account's REAL home (root's is /root, not /home/root; NFS
	# homes vary too) — the hardcoded /home/${SSH_USER} broke those machines.
	REMOTE_HOME="$(ssh_cmd 'echo $HOME')"
	[[ "${REMOTE_HOME}" =~ ^[/A-Za-z0-9._-]+$ ]] || die "failed to determine a safe remote HOME (got: ${REMOTE_HOME})"
	echo "  remote home: ${REMOTE_HOME}"
	# 1. Check remote mockcpp
	if ssh_cmd "test -f $(remote_quote "${REMOTE_HOME}/mockcpp/include/mockcpp/mockcpp.hpp")" 2>/dev/null; then
		echo "  remote mockcpp exists, skip upload"
	else
		# 2. Check /tmp/mockcpp.tar.gz on remote
		if ssh_cmd "test -f /tmp/mockcpp.tar.gz" 2>/dev/null; then
			echo "  extracting mockcpp from /tmp/mockcpp.tar.gz..."
			ssh_cmd "rm -rf $(remote_quote "${REMOTE_HOME}/mockcpp"); mkdir -p $(remote_quote "${REMOTE_HOME}/mockcpp"); tar -xzf /tmp/mockcpp.tar.gz -C $(remote_quote "${REMOTE_HOME}/mockcpp") --strip-components=1 2>/dev/null || tar -xzf /tmp/mockcpp.tar.gz -C $(remote_quote "${REMOTE_HOME}/mockcpp")"
		else
			# 3. Check local mockcpp
			MOCKCPP_LOCAL="${DESKTOP}/mockcpp"
			if [[ ! -d "$MOCKCPP_LOCAL" ]]; then
				# 4. Clone locally then upload
				echo "  local mockcpp missing, cloning from ${MOCKCPP_REPO}..."
				if ! git clone "$MOCKCPP_REPO" "$MOCKCPP_LOCAL"; then
					die "failed to clone mockcpp from ${MOCKCPP_REPO}; please install mockcpp manually"
				fi
			fi
			echo "  uploading local mockcpp to remote..."
			tar -C "${DESKTOP}" -czf - mockcpp | ssh_cmd "cat > /tmp/mockcpp.tar.gz"
			ssh_cmd "rm -rf $(remote_quote "${REMOTE_HOME}/mockcpp"); mkdir -p $(remote_quote "${REMOTE_HOME}/mockcpp"); tar -xzf /tmp/mockcpp.tar.gz -C $(remote_quote "${REMOTE_HOME}/mockcpp") --strip-components=1 2>/dev/null || tar -xzf /tmp/mockcpp.tar.gz -C $(remote_quote "${REMOTE_HOME}/mockcpp")"
		fi
	fi
	# verify and symlink
	ssh_cmd "
		set -e
		ls $(remote_quote "${REMOTE_HOME}/mockcpp/include/mockcpp") 2>/dev/null | head
		if [[ ! -f $(remote_quote "${REMOTE_HOME}/mockcpp/include/mockcpp/mockcpp.hpp") ]]; then
			echo \"ERROR: mockcpp not found at $(remote_quote "${REMOTE_HOME}/mockcpp") after acquisition attempts\" >&2
			exit 1
		fi
	"
	ensure_remote_symlink "${REMOTE_HOME}/mockcpp" "${REMOTE_UT}/../mockcpp"

	echo "== remote cmake + ctest =="
	# Per-stage timeouts (remote coreutils `timeout`): a hung test binary or
	# an interactive cmake prompt used to block this runner forever — no
	# result JSON, the whole fix-loop stalled. --no-tests=error keeps an
	# empty test suite from exiting 0.
	ssh_cmd "
		set -e
		cd $(remote_quote "${REMOTE_UT}")
		rm -rf build
		mkdir -p build
		cd build
		timeout ${UB_UT_CMAKE_TIMEOUT:-600} cmake .. -DCMAKE_BUILD_TYPE=Debug 2>&1
		timeout ${UB_UT_MAKE_TIMEOUT:-3600} make -j\$(nproc) 2>&1
		timeout ${UB_UT_CTEST_TIMEOUT:-3600} ctest --output-on-failure --no-tests=error 2>&1
	"
)
STATUS=$?
set -e

# finish() 回显日志、写终态结果；最终退出码由 write_result 的判定给出
#（成功路径的解析问题会以 1 退出，失败路径保留原生退出码）。
finish "$STATUS"
