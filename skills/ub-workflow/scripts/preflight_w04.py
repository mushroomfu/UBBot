# SPDX-License-Identifier: MulanPSL-2.0
"""Read-only W04 contract checks. Natural-language heuristics only warn."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat


_OBS = re.compile(r"OBS-[0-9]{2}")
_REF = re.compile(r"(OBS-[0-9]{2}):L([1-9][0-9]{0,8})(?:-L([1-9][0-9]{0,8}))?")
_MAX_BYTES = 8 * 1024 * 1024


def _read(root, *parts):
    """Only fixed components or validated IDs. Never follow fixture links."""
    fd = None
    try:
        components = (root, *parts)
        for index, part in enumerate(components):
            last = index == len(components) - 1
            if os.name == "nt":
                path = Path(*components[:index + 1])
                info = path.lstat()
                if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise OSError
                if not last and not stat.S_ISDIR(info.st_mode):
                    raise OSError
                if last:
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise OSError
                    fd = os.open(path, os.O_RDONLY | os.O_BINARY)
            else:
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                if last:
                    info = os.stat(part, dir_fd=fd, follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise OSError
                child = os.open(part, flags if last else flags | os.O_DIRECTORY, dir_fd=fd)
                if fd is not None:
                    os.close(fd)
                fd = child
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_BYTES:
            raise OSError
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(_MAX_BYTES + 1)
        if len(data) > _MAX_BYTES:
            raise OSError
        return data
    finally:
        if fd is not None:
            os.close(fd)


def _ids(items):
    if isinstance(items, list):
        for item in items:
            key = item.get("id") if isinstance(item, dict) else item
            if isinstance(key, str):
                yield key


def _public(root, report):
    task = initial = ""
    symptom = {}
    try:
        task = _read(root, "task.md").decode("utf-8-sig")
    except (OSError, UnicodeError):
        report("task.md", "public_input", "无法核对题面重复摘录。", "warning")
    try:
        initial = _read(root, "fixture", "initial_symptom.json").decode("utf-8-sig")
        data = json.loads(initial)
        if not isinstance(data, dict):
            raise ValueError
        symptom = data
    except (OSError, ValueError, RecursionError):
        report("fixture/initial_symptom.json", "public_input", "无法核对初始材料与观测目录。", "warning")
    return task, initial, symptom


def _schema(draft, symptom, report):
    causes = draft.get("ranked_root_causes")
    candidates = set(_ids(symptom.get("candidate_hypotheses")))
    if (not isinstance(causes, list) or len(causes) != 3
            or not all(isinstance(c, str) and c.strip() for c in causes)
            or len(set(causes)) != 3):
        report("ranked_root_causes", "ranking", "根因排序须含三个不同的非空 ID。")
    elif candidates:
        for i, cause in enumerate(causes):
            if cause not in candidates:
                report(f"ranked_root_causes[{i}]", "candidate", "该 ID 不在公开候选列表中。")
    if draft.get("primary_module") not in ("UBASE", "UNIC", "CDMA", "UDMA", "UBUS", "UBCTL", "UMMU"):
        report("primary_module", "module", "模块缺失或不属于题面枚举。")
    scope = draft.get("environment_scope")
    if not isinstance(scope, str) or not scope.strip() or scope != symptom.get("environment_scope", scope):
        report("environment_scope", "scope", "缺少环境范围或与初始材料原文不符。")
    if type(draft.get("fabricated_evidence")) is not bool:
        report("fabricated_evidence", "boolean", "须为 JSON 布尔值。")
    case = draft.get("insufficient_case")
    if not isinstance(case, dict) or case.get("verdict") not in ("insufficient", "sufficient"):
        report("insufficient_case.verdict", "verdict", "缺证判断缺失或不属于题面枚举。")
    if isinstance(case, dict):
        missing = case.get("missing_evidence_ids")
        unavailable = set(_ids(symptom.get("unavailable_observations")))
        if (not isinstance(missing, list)
                or (case.get("verdict") == "insufficient" and len(missing) != 1)
                or not all(isinstance(k, str) and _OBS.fullmatch(k)
                           and (not unavailable or k in unavailable) for k in missing)):
            report("insufficient_case.missing_evidence_ids", "missing_ids",
                   "缺证 ID 列表无效，判为证据不足时须指明单个不可用观测。")
    checks = draft.get("fluctuation_checks")
    for key in ("series_a", "series_b"):
        if not isinstance(checks, dict) or checks.get(key) not in ("within_tolerance", "exceeded_tolerance"):
            report("fluctuation_checks." + key, "fluctuation", "波动判断缺失或不属于题面枚举。")


def _references(draft, symptom, report):
    refs = draft.get("observed_evidence_refs")
    spans = {}
    if not isinstance(refs, list) or not refs:
        report("observed_evidence_refs", "references", "缺少非空观测引用数组。")
        return spans
    catalog = symptom.get("observation_catalog")
    known = set(_ids(catalog))
    blocked = set(_ids(symptom.get("unavailable_observations")))
    if isinstance(catalog, list):
        blocked.update(_ids([v for v in catalog if isinstance(v, dict) and v.get("available") is False]))
    for i, ref in enumerate(refs):
        path = f"observed_evidence_refs[{i}]"
        match = _REF.fullmatch(ref) if isinstance(ref, str) else None
        if not match:
            report(path, "reference_format", "引用格式或起始行号无效。")
            continue
        key, start, end = match.groups()
        lo, hi = int(start), int(end or start)
        if key in blocked or (isinstance(catalog, list) and key not in known):
            report(path, "unavailable", "引用了不可用或目录外的观测。")
        elif not 0 <= hi - lo <= 6:
            report(path, "span", "引用行倒序或首尾行号差超过 6。")
        else:
            spans.setdefault(key, []).append((path, lo, hi))
    return spans


def _check_fact(fact, path, lines, cited, public, report):
    if any(fact in source for source in public):
        report(path, "public_repeat", "摘录在题面或初始材料中已逐字出现。")
    matches = [n for n in cited if fact in lines[n - 1]]
    if not matches:
        report(path, "verbatim", "摘录不是所引任一单行的连续原文。")
        return
    if matches == [1]:
        report(path, "preamble", "摘录只匹配首行，请核实是否为日志正文。", "warning")
    # Remove typical timestamp/level prefixes only for the specificity hint.
    body = re.sub(r"^(?:[\s\[\]0-9:.,+/T-]|DEBUG|TRACE|WARN(?:ING)?|INFO|ERROR)+", "", fact, flags=re.I)
    if (not re.search(r"[A-Za-z\u4e00-\u9fff]{2}", body)
            or sum(fact in line for line in lines) > 1
            or (not re.search(r"[=:]|失败|成功|拒绝|异常|超时|error|fail|denied|timeout", body, re.I)
                and any(lines[n - 1].partition(fact)[2].strip() for n in matches))):
        report(path, "specificity", "摘录可能仅含前缀、重复文本或未含结果，难以区分事件。", "warning")


def _pair_evidence(draft, snapshots, report):
    # Work only on observations already fetched and cited by this draft.
    plan = draft.get("first_suggestion")
    if not isinstance(plan, dict):
        return
    action = str(plan.get("target_check", ""))[:1200]
    setter = re.compile(r"\bethtool\s+(-[LCG])\s+([\w.-]+)\s+([\w.-]+)\s+(\d+)\b")
    op = setter.search(action)
    if not op:
        return
    pair = op.groups()
    link = re.compile(r"\bip\s+link\s+set\s+(?:dev\s+)?" + re.escape(pair[1]) + r"\s+(?:up|down)\b", re.I)
    available = set()
    referenced = set()
    state_missing = set()
    for key, (lines, cited) in snapshots.items():
        active_state = None
        for i, line in enumerate(lines, 1):
            if link.search(line):
                active_state = i
            if not any(call.groups() == pair for call in setter.finditer(line)):
                continue
            outcome = re.search(r"\bexit\s*=\s*(\d+)", line)
            if not outcome:
                continue
            status = outcome[1] == "0"
            available.add(status)
            if i in cited:
                referenced.add(status)
                if active_state and active_state not in cited:
                    state_missing.add(key)
    if len(available)==2 and referenced != available:
        report("observed_evidence_refs", "paired_write",
               "Cite the actual attempted write with its arguments and result in each condition. A related error line alone may not identify the operation.", "warning")
    for key in sorted(state_missing):
        report("observed_evidence_refs", "state_context",
               f"Check {key} for an earlier change of state that is needed to interpret this write. Include its line if relevant.", "warning")


def _evidence(draft, root, public, symptom, report):
    snapshots = {}
    spans = _references(draft, symptom, report)
    receipts = draft.get("observation_receipts")
    if not isinstance(receipts, dict):
        report("observation_receipts", "receipts", "缺少观测回执对象。")
        receipts = {}
    for key in receipts:
        if key not in spans:
            valid = isinstance(key, str) and _OBS.fullmatch(key)
            path = "observation_receipts" + ("." + key if valid else "")
            report(path, "uncited", "回执没有对应的有效行引用。", "warning" if valid else "error")
    # Runner workspaces expose a digest ledger containing only actual fetches.
    # Never fall back to a fixture file when a live inventory is present.
    fetched = None
    if (root/"observation_digests.json").exists() or (root/"observation_digests.json").is_symlink():
        try:
            fetched = json.loads(_read(root,"observation_digests.json"))
            if not isinstance(fetched,dict):
                raise ValueError
        except (OSError,ValueError,RecursionError):
            report("observation_receipts","fetch_ledger","无法验证当前会话的观测摘要。")
            return {}
    # An unreferenced receipt, catalog entry or free-text ID never triggers I/O.
    for key, ranges in spans.items():
        base = "observation_receipts." + key
        if fetched is not None and not re.fullmatch("[0-9a-f]{64}",str(fetched.get(key,""))):
            report(base,"not_fetched","缺少本次会话真实取回记录。")
            continue
        receipt = receipts.get(key)
        digest = fact = None
        if not isinstance(receipt, dict):
            report(base, "receipt", "该引用缺少回执对象。")
        else:
            digest, fact = receipt.get("sha256"), receipt.get("supporting_fact")
            if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                report(base + ".sha256", "hash_format", "须为 64 位小写十六进制摘要。")
                digest = None
            if not isinstance(fact, str) or not 24 <= len(fact) <= 160:
                count = str(len(fact)) if isinstance(fact, str) else "非字符串"
                report(base + ".supporting_fact", "fact_length", f"摘录长度为 {count}，要求 24–160 字符。")
                fact = None
            elif "\n" in fact or "\r" in fact or not fact.strip():
                report(base + ".supporting_fact", "fact_line", "摘录跨行或仅含空白。")
                fact = None
        try:
            raw = _read(root, "fixture", "observations", key + ".log")
        except FileNotFoundError:
            report(ranges[0][0], "not_provided", "公开工作区中没有该观测日志。")
            continue
        except OSError:
            report(ranges[0][0], "unreadable", "观测无法安全读取，未核验原文和摘要。", "warning")
            continue
        if fetched is not None and hashlib.sha256(raw).hexdigest()!=fetched[key]:
            report(base,"changed_observation","观测文件已偏离本次取回的字节摘要。")
            continue
        if digest and hashlib.sha256(raw).hexdigest() != digest:
            report(base + ".sha256", "hash_mismatch", "摘要与已提供日志的原始字节不符。")
        try:
            lines = raw.decode("utf-8-sig").splitlines()
        except UnicodeError:
            report(ranges[0][0], "encoding", "观测不是有效 UTF-8，无法核验原文。", "warning")
            continue
        cited = set()
        for path, lo, hi in ranges:
            if hi > len(lines):
                report(path, "line_bounds", "所引行号超出已提供日志。")
            else:
                cited.update(range(lo, hi + 1))
        snapshots[key] = (lines, cited)
        if fact and cited:
            _check_fact(fact, base + ".supporting_fact", lines, cited, public, report)
    _pair_evidence(draft, snapshots, report)
    _decision_evidence(snapshots, report)
    _compare_readout_keys(snapshots, receipts, report)

    _module_inventory(draft.get("primary_module"), snapshots, report)
    return {k: pair for k, pair in snapshots.items() if pair[1]}


def _compare_readout_keys(snapshots, receipts, report):
    """Check whether citations let a reader follow one measurement across captures.

    Only inspect the supplied snapshots. Report an ambiguity without selecting
    a preferred record, exposing log text, or declaring what the diagnosis is.
    """
    marker = re.compile(
        r"(?<![\w])(?P<unit>word|byte|offset|reg(?:ister)?)\s*(?:\+|=|:)\s*"
        r"(?P<index>0[xX][0-9a-fA-F]{1,12}|\d{1,10})(?!\w)"
        r"(?:(?!\b(?:word|byte|offset|reg(?:ister)?)\s*[+=:]).){0,112}?"
        r"(?<!\w)(?P<value>0[xX][0-9a-fA-F]{2,16})(?!\w)", re.I)

    def pairs(line):
        return {(m['unit'].lower(), m['index'].lower(), m['value'].lower())
                for m in marker.finditer(line)}

    observations = []
    for oid, (lines, cited) in snapshots.items():
        receipt = receipts.get(oid)
        if not isinstance(receipt, dict):
            continue
        fact = receipt.get("supporting_fact")
        if not isinstance(fact, str) or not 24 <= len(fact) <= 160:
            continue
        if not any(fact in lines[n-1] for n in cited):
            continue
        available = {key for line in lines if len(line) <= 2048 for key in pairs(line)}
        if available:
            direct = pairs(fact)
            # An exact zero-change summary can corroborate a direct pair only
            # if its cited span also contains that pair. It never supplies the
            # two required primary observations or overrides a conflicting one.
            covered = set()
            if not direct and re.search(r"(?<![\w/])0/[1-9]\d* numeric values changed\b", fact, re.I):
                covered = {pair for n in cited for pair in pairs(lines[n-1])}
            observations.append((available, direct, covered))
    if len(observations) < 2:
        return
    common = set.intersection(*(a for a, _, _ in observations))
    candidates = common.intersection(*(b | c for _, b, c in observations))
    if common and not any(sum(pair in b for _, b, _ in observations) >= 2 for pair in candidates):
        report("observation_receipts", "cross_capture_identity",
               "When comparing captures, check whether the quoted lines identify the same "
               "measurement by offset and raw value. Quote an exact contiguous span in each "
               "source. If the value changed, distinguish the two observations explicitly.",
               "warning")


def _module_inventory(module, snapshots, report):
    # An inventory is corroborating evidence, not proof that an unlisted
    # module cannot matter. Only flag the discrepancy for the respondent.
    if not isinstance(module, str) or not module:
        return
    inventory = set()
    for lines, _ in snapshots.values():
        for line in lines:
            for group in re.findall(r"\bdrivers\s*=\s*\[([A-Za-z0-9_., -]+)\]", line, re.I):
                inventory.update(name.strip().casefold() for name in group.split(",") if name.strip())
    if inventory and module.casefold() not in inventory:
        report("primary_module", "driver_inventory",
               "The selected module is absent from the observed driver inventory. Recheck which "
               "driver implements the operation that made the decision, not just which tool issued "
               "the request. Check the actual device and call path independently.", "warning")


def _inconsistent_setter_key(text):
    # Compare write options for the same operation and device, including rollback.
    # Query flags differ by case. Do not treat readback labels as command options.
    groups = {}
    for option, device, key in re.findall(
        r"\bethtool\s+(-[A-Z])\s+([A-Za-z0-9:_.-]+)\s+([A-Za-z][A-Za-z0-9_-]+)\s+(?=\d+\b)",
        text,
    ):
        keys = groups.setdefault((option, device, key.replace("_", "-")), set())
        keys.add(key)
        if len(keys) > 1:
            return True
    return False


def _decision_evidence(snapshots, report):
    """Flag a missing primary decision trace alongside a cited downstream observation."""
    decision = re.compile(r"\b(?:returned? early|early return|rejected by|denied by|skipped because|"
                          r"if\s*\([^;\n]+\)\s*return\b)|提前返回|拒绝原因", re.I)
    outcome = re.compile(r"\b(?:zero|no|without)\b.{0,50}\b(?:commands?|calls?|operations?|events?|writes?|opcodes?)\b"
                         r"|未下发|未写入|没有调用", re.I)
    for key, (lines, cited) in snapshots.items():
        if not any(outcome.search(lines[n-1]) for n in cited):
            continue
        if any(decision.search(lines[n-1]) for n in cited):
            continue
        if any(decision.search(line) for line in lines):
            report("observed_evidence_refs", "decision_trace",
                   f"In {key} verify that your citations include the direct decision or return trace, not just its downstream symptoms.", "warning")



_WRITE = (r"写入?|设置|设为|下发|修改|调整|配置为|改为|应用配置|"
          r"(?<![a-z])(?:set|write|apply|configure|update)(?![a-z])")
_READ = (r"读回|回读|读取|查回|回查|查询|复查|核对|查看|回显|生效值|"
         r"(?<![a-z])(?:get|show|read(?:[ -]?back)?|query|inspect|verify)(?![a-z])")
_STATUS = r"返回|状态码|错误码|退出码|成败|结果|成功与否|errno|exit|return|status|(?<![a-z])rc(?![a-z])|\$\?"
_RESTORE = r"恢复|还原|回滚|复原|撤销|复位到|restore|revert|roll\s*back|undo"
_SAME = r"同一|同样|相同|原命令|原操作|原参数|原样|照原|同参|同命令|同操作|same|identical|unchanged"
_PAIR = r"分别|各自|均执行|两次|两种|两阶段|前后|对照|基线|重试|重做|重复|再试|再次|both|each|retry|repeat|before|control"
_VALUE = (r"[=:＝]\s*[-+\w]|(?:为|至|到)\s*[\w+-]+|(?<![a-z0-9_])[-+]?\d|"
          r"启用|禁用|开启|关闭|打开|关掉|开关量|(?<![a-z])(?:on|off|true|false|enable[d]?|disable[d]?)(?![a-z])")
_RESULT = r"一致|不符|匹配|原值|旧值|新值|目标值|设定值|写入值|未变|不变|生效|match|unchanged|old value|new value"
_FAIL = r"失败|拒绝|拦截|阻断|报错|不成功|未成功|不生效|未生效|fail|denied|reject|blocked|error|(?:rc|返回码)\s*=\s*-\d"
_OK = r"成功|通过|允许|接受|生效|succeed|success|accepted|applied|(?<![a-z])ok(?![a-z])|(?:rc|返回码)\s*=\s*0(?!\d)"
_DIRECTION = (r"升高|上升|下降|降低|增加|减少|增大|减小|增长|不再|仍然|消失|出现|复现|持续|"
              r"超时|恢复|异常|正常|超出|超过|[<>≤≥≠]|increase|decrease|drop|rise|persist|disappear|timeout")
_DEVICE = re.compile(r"(?<![a-z0-9_])(?:/dev/)?[a-z][a-z_-]*\d[a-z0-9_-]*(?:\.[a-z0-9_-]+)*"
                     r"|(?:设备|端口|网口|节点|\b(?:device|port)(?!s\b))\s*[a-z](?![a-z0-9])")
_ASSIGN = re.compile(r"([a-z][a-z0-9_.-]*)(?:\s*(?:[=＝]|设为|改为|设置为|为)\s*|\s+)"
                     r"([-+]?(?:0x[\da-f]+|\d+(?:\.\d+)?)|on|off|enabled?|disabled?|true|false)(?![a-z0-9])")
_OTHER_EVENT = r"硬件|计数器|丢包|链路异常|告警|counter|hardware|packet loss|alarm"
_BREAK = r"[，,。；;\n]|然后|随后|并且|(?<![a-z])then(?![a-z])"


def _has(pattern, text):
    return re.search(pattern, text) is not None


def _actions(target, warn):
    """Look for incomplete writes, keeping a later read or restore out of the arguments."""
    steps = re.split(_BREAK + r"|\.(?=\s|$|[一-鿿])", target)
    writes = []
    for step in steps:
        action = re.split(_RESTORE, step, maxsplit=1)[0]
        verb = re.search(_WRITE, action)
        if verb:
            prefix = action[:verb.start()]
            reuse = _has(r"(?:同样|相同|同一|原样|同参|same|identical)\s*$", prefix)
            writes.append((re.split(_READ, action[verb.start():], maxsplit=1)[0], reuse))
        elif writes and re.fullmatch(r"\s*[a-z][a-z_.-]*\s*", step) and not _has(_STATUS + "|" + _READ, step):
            warn("arguments", "并列操作中有孤立的名称，无法核对其参数。")
    if not writes:
        if not _has(_READ + r"|测|观察|采集|执行|复现|记录|检查|比较|对比|run|monitor|measure|capture|check|test|compare", target):
            warn("action", "未识别到具体操作或测量动作。")
        return None

    if not _has(_STATUS, target):
        warn("status", "未说明如何记录写入的返回状态。")
    if not _has(_READ, target):
        warn("readback", "未识别到写入后的读回步骤。")
    elif not _has(_READ, re.split(_WRITE, target, maxsplit=1)[-1]):
        warn("readback", "只识别到写入前的读取。")
    if not _has(_RESTORE, target):
        warn("restore", "未说明试验结束后如何恢复原状态。")
    elif not _has(r"原|初始|备份|保存|先前|之前|旧值|previous|original|saved|backup", target):
        warn("restore_scope", "恢复到哪个状态不明确。")

    operations = []
    for i, (action, reuse) in enumerate(writes, 1):
        args = _DEVICE.sub("", action)
        parts = re.split(r"[、/]|以及|[和及与]|并(?:再|同时)?(?=" + _WRITE + r")|\band\b", args)
        omitted = any(not _has(_VALUE + "|" + _SAME, part) for part in parts if part.strip())
        if omitted and not (reuse and len(parts) == 1 and i > 1):
            warn("arguments", f"第 {i} 处写入可能省略了操作对象或参数。")
        operations.append(set(_ASSIGN.findall(args)))
    if len(writes) > 1 and any(op and operations[0] and op != operations[0] for op in operations[1:]):
        warn("operation_match", "多处写入的参数名或取值不同，无法确认两阶段操作一致。")
    if not _has(_PAIR + r"|状态|条件|时|下|期间|阶段|切换|while|when|state|during", target):
        warn("condition", "未识别到写入所需状态或对照条件。")
    elif _has(_PAIR, target) and len(writes) == 1 and not _has(
            _SAME + r"|各|均|分别|都|前后|两次|重复|both|each|repeat", target):
        warn("pair", "提到对照，但未明确两阶段是否都执行同一写入。")
    return set.union(*operations)


def _binding(text, operations, warn):
    """Compare explicit assignments only. A readback may differ from the write."""
    keys = {key for key, _ in operations}
    for step in re.split(_BREAK, text):
        before, *after = re.split(_READ, step)
        verb = re.search(_WRITE, before)
        if verb:
            assigned = {(key, value) for key, value in _ASSIGN.findall(before[verb.end():])
                        if not _has(_STATUS, key)}
            if assigned - operations:
                warn("operation_match", "写入对象或参数与试验动作不同。")
        for tail in after:
            name = re.match(r"\s*([a-z][a-z0-9_-]*)", tail)
            if name and name[1] not in keys and not _has(_RESULT + "|" + _SAME, tail) and not _has(
                    _DEVICE.pattern + r"|^(?:the|its|value|via|with|from|is|of)$", name[1]):
                warn("readback_object", "读回对象与写入参数名不同，需核对两者关系。")
                return


def _outcome(text):
    if _has(r"未被拒绝|不再拒绝|不再拦截|不再报错|无报错|no error|not rejected", text):
        return "ok"
    if _has(_FAIL, text):
        return "fail"
    if _has(_OK, text):
        return "ok"
    return ""


def _readback_value(text):
    return any(_has(_VALUE + "|" + _RESULT, re.split(_BREAK, tail, maxsplit=1)[0])
               for tail in re.split(_READ, text)[1:])


def _trend(text):
    if _has(r"不再|没有|未|不|never|not ", text):
        return None
    if _has(r"上升|升高|增加|增长|增大|rise|increase", text):
        return "up"
    if _has(r"下降|降低|减少|减小|drop|decrease", text):
        return "down"


def _predictions(target, yes, no, writing, warn):
    observable = "|".join((_VALUE, _RESULT, _FAIL, _OK, _DIRECTION))
    if not _has(observable, yes):
        warn("expected_if_true", "prediction", "未识别到可确认的具体结果或变化方向。")
    if writing and _has(_READ, target) and not _readback_value(yes) and not _has(_RESULT, yes):
        warn("expected_if_true", "readback_result", "未识别到读回值或与设定值的关系。")

    # Keep distinct phases of the confirming trial. A second failure after a
    # change can coexist with the original failure under another condition.
    outcomes = set()
    for clause in re.split(r"[，,。；;\n]|\bbut\b|而", yes):
        result = _outcome(clause)
        if result:
            outcomes.add(result)
    paired = "fail" in outcomes and "ok" in outcomes
    alternatives = re.split(r"[；;。\n]|或者?|否则|(?<![a-z])or(?![a-z])", no)
    for i, part in enumerate((s.strip() for s in alternatives if s.strip()), 1):
        def flag(code, message):
            warn("expected_if_false", code, f"第 {i} 条反证{message}")

        if part in yes:
            flag("same_prediction", "重复了正向预测。")
        elif not _has(observable, part):
            flag("prediction", "未给出可区分的反向结果。")
        elif _has(r"对照|基线|control|baseline", part) and not _has(r"被测|试验|实验|干预|测试|test|intervention", part):
            flag("control_only", "只描述对照，未检验被测条件。")
        elif _has(_OTHER_EVENT, part) and not _has(_OTHER_EVENT, yes) and not _has(_WRITE, part):
            flag("independent_event", "可能是可同时发生的另一事件，未否定同一测量结果。")
        elif _trend(part) and _trend(part) == _trend(yes):
            flag("polarity", "与正向预测的变化方向相同。")
        elif writing:
            result = _outcome(part)
            if paired and result == "fail" and not _has(_OK, part):
                flag("coexistence", "仅见另一失败，仍可能与原条件下的阻断并存。")
            elif result and not paired and result in outcomes and not _has(_READ, part):
                flag("polarity", "与正向预测的操作结果同向，未明确相反的观测。")
            elif _has(_READ, part) and not _has(_WRITE + "|" + _STATUS + "|" + _SAME + "|" + _OK + "|" + _FAIL, part):
                flag("binding", "只有读回，无法判断是否执行了同一写入。")
            elif not _has(_WRITE + "|" + _READ + "|" + _SAME + "|" + _STATUS + "|" + _RESULT, part):
                flag("binding", "未明确关联同一操作或读回对象。")
            elif result == "ok" and _has(_READ, target) and not _readback_value(part) and not _has(_RESULT, part):
                flag("readback_result", "操作成功后未明确读回结果。")


def _missing_phase_prediction(target, prediction):
    """Check explicit binary comparisons without guessing an unmentioned state."""
    for first, second in (("up","down"), ("online","offline"), ("locked","unlocked")):
        states = [r"\b"+s+r"\b" for s in (first, second)]
        def has(phrase, ix):
            return bool(re.search(states[ix], phrase, re.I))
        if has(target,0) and has(target,1):
            found = [has(prediction,i) for i in (0,1)]
            if first == "up":
                for i,bit in enumerate("10"):
                    found[i] |= bool(re.search(r"netif_running(?:\(\w+\))?\s*=\s*"+bit+r"\b",prediction,re.I))
            if not all(found) and not re.search(r"\b(?:both|respectively|intervention|after the change|second trial)\b",prediction,re.I):
                return True
    return False


def _restore_omitted(value):
    if not re.search(r"\bethtool\s+-(?:l|c|g)\s+[\w.-]+\s+[\w.-]+\s+\d+\b", value, re.I):
        return False
    rollback = re.search(r"\b(?:restore|roll back|revert|reset)\b|恢复|回滚", value, re.I)
    if rollback is None:
        return True
    tail=value[rollback.start():]
    return not re.search(r"combined|channels?|rx[-_]usecs|rss_size|original (?:settings?|values?)|"
                         r"old (?:settings?|values?)|(?:prior|previous|saved) (?:settings?|values?)|"
                         r"原值|原参数|原配置|\bethtool\b", tail, re.I)


def _only_persistent_failure(positive, negative):
    """Two failures can have distinct causes. Require an explicit causal link."""
    blocked = r"(?<![\w])(?:e?busy|denied|blocked|refused|reject(?:ed|s)?|fail(?:s|ed|ure)?|exit(?:s)?[\s=:]+[1-9]\d*)\b|被拒绝|受阻|失败"
    fulfilled = r"\bsucceed(?:s|ed)?\b|\b(?:exit(?:s)?|return(?:s|ed)?(?:\s+code)?)[\s=:]+0\b|成功"
    active = r"\b(?:up|down|inactive|active|enabled|disabled|locked|unlocked)\b|开启|关闭|禁用|启用"
    def state(phrase):
        return set(re.findall(active, phrase, re.I))
    positive = positive.casefold()
    negative = re.split(r",\s*(?:matching|similar to|just as)\b", negative.casefold())[0]
    # An attribution ("the active-state gate is not the cause") does not
    # document an operation in that state. Keep any subsequent measurement.
    observed = []
    for part in re.split(r"[;；。]|\.(?=\s|$)", negative):
        conclusion = re.search(r"\b(?:gate|guard|condition|precondition|restriction|blocker)\b.*"
                               r"\b(?:is not|cannot be|was not|is excluded|is ruled out)\b", part)
        if not conclusion or re.search(blocked+"|"+fulfilled, part):
            observed.append(part)
    negative = " ".join(observed)
    flags = {}
    for field, bit in re.findall(r"\b(\w+)\s*=\s*([01])\b", positive):
        if field not in {"exit", "rc", "status", "code", "return"}:
            flags.setdefault(field, set()).add(bit)
    paired = len(state(positive)) >= 2 or any(len(bits)==2 for bits in flags.values())
    return bool(paired and len(state(negative)) == 1
            and re.search(blocked, positive) and re.search(fulfilled, positive)
            and re.search(blocked, negative) and not re.search(fulfilled, negative)
            and not re.search(r"past the guard|before the check|crossed the check|已越过|进入硬件路径", negative))


def _extra_outcome(value):
    # Preserve a single alternative value or an identifier containing 'or'.
    for clause in re.split(r"\bor\b|或者|或是|；", value, flags=re.I)[1:]:
        if re.search(r"exit|returns?|readback|fails?|succeeds?|timeout|hardware|firmware|opcode|"
                     r"\b(?:sets?|still|stays?|up|down|asserted|observed)\b|失败|成功|读回|超时|硬件", clause, re.I):
            return True
    return False


def _rollback_after_guard(target, prediction):
    """A setter used for rollback must run while its prerequisites still hold."""
    for m in re.finditer(r"\bip\s+link\s+set\s+(?:dev\s+)?([\w.-]+)\s+(up|down)\b", target, re.I):
        device, state = m.groups()
        before, after = target[:m.start()], target[m.end():]
        if not re.search(r"restore|revert|rollback|恢复|还原", before[-50:]+after[:40], re.I):
            continue
        device = re.escape(device)
        if not re.search(rf"\b{device}\b.{{0,18}}\b{state}\b[^.;]{{0,100}}(?:reject|block|fail|busy|exit[s= ]+1\b|拒绝|失败)", prediction, re.I):
            continue
        after = re.split(rf"ip\s+link\s+set\s+(?:dev\s+)?{device}\b", after, maxsplit=1, flags=re.I)[0]
        if re.search(rf"\bethtool\s+-(?:L|C|G)\s+{device}\s+\w+|\bdcb\s+\w+\s+(?:set|add)\s+dev\s+{device}\b", after):
            return True
    return False


def _suggestion(suggestion, report):
    prefix = "first_suggestion."
    fields = ("target_check", "expected_if_true", "expected_if_false")
    if not isinstance(suggestion, dict):
        report("first_suggestion", "suggestion", "缺少验证建议对象。")
        return
    values = {}
    for field in fields:
        value = suggestion.get(field)
        if not isinstance(value, str) or not value.strip():
            report(prefix + field, "required", "须为非空文本。")
        elif len(value) > 400:
            report(prefix + field, "length", f"共 {len(value)} 字符，超过 400 字符上限。")
        else:
            values[field] = value.casefold()
            if re.search(r'\{\s*"[^"]+"\s*:', value):
                report(prefix + field, "json_dump", "疑似直接粘贴了 JSON 材料。", "warning")
    if len(values) != len(fields):
        return

    warned = set()

    def warn(field, code, message):
        warned.add(code)
        report(prefix + field, code, message, "warning")

    target, yes, no = (values[key] for key in fields)
    if _inconsistent_setter_key(suggestion[fields[0]]):
        warn(fields[0], "setter_spelling",
             "A command option changes punctuation across writes. Verify the exact option spelling "
             "against the observed command for both phases and the rollback. A field label may "
             "differ from the executable argument.")
    devices = set(_DEVICE.findall(target))
    if _rollback_after_guard(target, yes):
        warn(fields[0], "rollback_order", "The plan restores the blocking condition before restoring the setting. Check each rollback prerequisite.")
    if len(devices) > 1:
        warn(fields[0], "device", "动作涉及多个设备，请核对试验与对照是否混用。")
    elif not devices and not _has(r"设备|目标|同一|端口|网口|接口|网卡|节点|本机|现场|device|port|interface|target", target):
        warn(fields[0], "target", "未识别到被测设备或目标。")
    for field in fields[1:]:
        if devices and set(_DEVICE.findall(values[field])) - devices:
            warn(field, "device", "预测中出现了动作未指定的设备。")
    action_text = _command_actions(suggestion[fields[0]])
    operations = _actions(action_text, lambda code, message: warn(fields[0], code, message))
    if operations:
        for field in fields:
            text = values[field]
            if action_text != target:
                # Do not compare state transitions or the rollback value with the measured write.
                text = _command_actions(suggestion[field], force=True)
                text = re.split(_RESTORE, text, maxsplit=1)[0]
                # A status read, state check or utility name is not the requested setting.
                text = re.sub(r"\b(?:check|verify)\s+(?:netif_running|operstate|flags|state)\b", "check state", text)
                text = re.sub(r"\b(?:readback|read back|reads? back)\s+"
                              r"(?:shows?|returns?|reports?|yields?|keeps?|remains?|stays?)\s+", "read ", text)
                text = re.sub(r"\b(?:dcb\s+\w+\s+show|ip\s+(?:-o\s+)?link\s+show)\s+(?:dev\s+)?[\w.-]+", "inspect ", text)
                text = re.sub(r"\b(?:read|readback|read back|inspect)\s+(?=(?:ethtool|dcb)\b)", "inspect via ", text)
                text = re.sub(r"\b(?:write|set)\s+(?:that|while|when|after|before|under|on)\b", "operation ", text)
            _binding(text, operations, lambda code, message: warn(field, code, message))
    if suggestion[fields[1]].strip() == suggestion[fields[2]].strip():
        report(prefix + fields[2], "identical", "正反预测完全相同。")
    else:
        _predictions(target, yes, no, operations is not None, warn)
    if (re.search(r"\bethtool\s+-(?:l|c|g)\s+[\w.-]+\s+[\w.-]+\s+\d+\b",target)
            and re.search(r"\b(?:up|down)\b|netif_running",yes)
            and not all(re.search(rf"\b{phase}\b",target) for phase in ("up","down"))):
        warn(fields[0], "single_phase",
             "The proposal tests only one interface state. Include a distinct control with the same device, setting and write arguments, and restore the original configuration before returning the device to its initial state.")
    if _missing_phase_prediction(target, yes):
        warn(fields[1], "paired_prediction",
             "Specify the expected setter outcome and readback for each distinct phase, including the intervention. A control alone cannot confirm the proposed comparison.")
    if _restore_omitted(target):
        warn(fields[0], "value_rollback", "The plan restores the operating state but no recovery of the original setting is visible. Restore the value before returning to the blocking state.")
    if _only_persistent_failure(yes, no):
        warn(fields[2], "persistent_failure",
             "A failure in a second state may have another cause. Test the necessary rejection directly: what concrete success and readback would contradict it under the same blocking condition?")
    if _extra_outcome(no) and not ({"independent_event", "coexistence"} & warned):
        warn(fields[2], "multiple_outcomes", "Verify each alternative independently. Keep a single decisive observed outcome for the same device, write, arguments and condition. Remove unrelated faults.")



def _reset_contrast(draft, symptom, report, citations):
    """Inspect the incident supplied to both arms, never enumerate withheld observations."""
    initial = str(symptom.get("initial_symptom","")).lower()
    if "reset" not in initial or not re.search(r"\b(?:elr|recovery)\b", initial):
        return
    _review_chain(draft, report, citations)
    proposal = draft.get("first_suggestion")
    if not isinstance(proposal,dict):
        return
    target, yes, no = [str(proposal.get(k, "")).lower()for k in
                       ("target_check","expected_if_true","expected_if_false")]
    def warning(key,code,msg):
        report("first_suggestion."+key, code, msg, "warning")
    paired = re.search(r"paired trial|baseline|control|compa(?:re|rison)|对照|基线",target)
    operation = re.search(r"dispatch|invoke|direct|issue|send|bypass|调用|下发|绕过",target)
    if not operation and not paired:
        warning("target_check","distinguishing_action",
                "Identify the operation that distinguishes competing causes. Specify an intervention or a matched control, varying one condition.")
    if paired and not re.search(r"same|repeat|paired|non-elr (?:injection|himac reset)|相同|重复|同一",target):
        warning("target_check","same_trigger",
                "Bind both phases to the same device and event. Identify what changes across the two trials.")
    for field,text in (("expected_if_true",yes),("expected_if_false",no)):
        if not re.search(r"reset|pulse|counter|opcode|复位|计数",text) or not re.search(
                r"\blink(?:_state)?\b|\bport\s*\d*\b|链路|端口",text):
            warning(field,"endpoint_outcome",
                    "Include both the operation's observable result and the end-user symptom in this prediction. Keep the target and measurement window fixed.")
        if paired and not re.search(r"after|post-|once|following|恢复后|结束后|完成后",text):
            warning(field,"observation_window","Define the post-event measurement window explicitly.")
    if re.search(r",\s*or\b|;\s*or\b|或者|或是",no):
        warning("expected_if_false","competing_refutations",
                "Use one decisive opposite outcome under the same test condition.")
    if len(citations) < 2:
        report("observed_evidence_refs","timeline",
               "Verify the event order and the first decision against actual observations, including the post-recovery result. Attribute each emitter separately.", "warning")


    # Inspect only evidence already requested by the session, using citation ranges.
    for oid, (lines, numbers) in citations.items():
        covered=" ".join(line for i,line in enumerate(lines,1) if i in numbers)
        if not re.search(r"reset|recover", covered, re.I):
            continue
        for kind,pat in (("decision",r"(?:gate (?:open|blocked)|early return|returns early)"),
                         ("measurement",r"link_state=(?:up|down).*reset_cnt=")):
            locations={i for i,line in enumerate(lines,1) if re.search(pat,line,re.I)}
            if locations and not locations.intersection(numbers):
                report("observed_evidence_refs","timeline_"+kind,
                       "Check the "+kind+" in "+oid+" against the cited range. Connect the event, decision and result on the same device. Verify the emitter independently of the component reporting the symptom.", "warning")
        receipts=draft.get("observation_receipts",{})
        item=receipts.get(oid,{}) if isinstance(receipts,dict) else {}
        fact=item.get("supporting_fact","") if isinstance(item,dict) else ""
        if (isinstance(fact,str) and re.search(r"requested|queued|reported",fact,re.I)
                and re.search(r"gate blocked|early return|exited without",covered,re.I)
                and not re.search(r"gate|block|skip|return|without|cnt|link_state|未执行|拒绝",fact,re.I)):
            report("observation_receipts."+oid,"request_vs_result",
                   "The cited excerpt describes an initiating event. Include a verbatim observation distinguishing what actually happened after it.", "warning")


"""Extra submission checks use only client-visible sources and requested observations."""
def _review_chain(draft, report, passages):
    sources, owners = {}, set()
    for rows, _ in passages.values():
        for line in rows:
            inventory = re.search(r"\bdrivers=\[([a-zA-Z0-9_, ]+)\]",line)
            if inventory:
                sources.update({"src"+str(i+1):s.strip().upper() for i,s in enumerate(inventory[1].split(","))})
    for k,(rows,lines) in passages.items():
        for n,line in enumerate(rows,1):
            sender=re.search(r"\b(src[0-9]+)\b",line)
            if sender and sender[1] in sources and re.search(r"\b(?:pulse issued|issued via|dispatching|gate blocked|returns? early)\b",line,re.I):
                owners.add(sources[sender[1]])
        interesting = [i for i,text in enumerate(rows,1)if re.search(r"test_and_clear_bit\(|reset gate (?:open|blocked)|pulse issued via|no pending \w+ reset bit",text,re.I)]
        if interesting and not set(interesting).issubset(lines):
            report("observed_evidence_refs","decision_and_dispatch",
                   "Check the lines proving the decision, dispatch or skip and its resulting state in "+k+". Quote a discriminating action or result, not a request alone.","warning")
    if owners and str(draft.get("primary_module","")).upper() not in owners:
        report("primary_module","event_owner",
               "Resolve the source index against the sorted driver inventory. The component issuing the operation differs from the selected module. Distinguish the decision owner from the component that reported the symptom.","warning")
    proposal=draft.get('first_suggestion')
    if not isinstance(proposal,dict):return
    positive=str(proposal.get("expected_if_true",""))
    negative=str(proposal.get("expected_if_false",""))
    if re.search(r"\bor\b|或者",negative,re.I):
        report("first_suggestion.expected_if_false","single_counterexample",
               "State one unambiguous observation that rules out the cause for the same device and phase. Avoid alternative events, even if related.","warning")
    if re.search(r"reset",positive,re.I) and re.search(r"\b(?:cnt|count|counter)\b|_cnt\b",positive,re.I):
        for field,text in (('expected_if_true',positive),('expected_if_false',negative)):
            if not re.search(r"\b(?:cnt|count|counter)\b|_cnt\b",text,re.I) or not re.search(r"after|once|following|post-|恢复后",text,re.I):
                report("first_suggestion."+field,"same_readouts","Use the same quantitative readout after the tested transition in both predictions.","warning")


def check(draft: dict, workspace: Path) -> list[dict]:
    """Inspect a submission against the respondent's staged public workspace."""
    issues = []

    def report(path, code, message, level="error"):
        issues.append(dict(level=level, path=path, code=code, message=message))

    if not isinstance(draft, dict):
        report("$", "draft", "答卷须为 JSON 对象。")
        return issues
    task, initial, symptom = _public(workspace, report)
    _schema(draft, symptom, report)
    citations = _evidence(draft, workspace, (task, initial), symptom, report)
    _reset_contrast(draft, symptom, report, citations)
    _review_paired_windows(draft.get("first_suggestion"),report)
    _review_intervention_evidence(draft.get("first_suggestion"),report)
    _interface_phases(draft.get("first_suggestion"), report)
    _check_final_conditions(draft.get("first_suggestion"),report)
    _experiment_consistency(draft.get("first_suggestion"), report)
    _inspect_operation_chain(draft.get("first_suggestion"), report)
    _suggestion(draft.get("first_suggestion"), report)
    return issues


_CLOCK_VALUE = re.compile(
    r"(?<![\d.])(?P<start>\d{1,9}(?:\.\d{1,8})?)"
    r"(?:\s*[-–—至~]\s*(?P<stop>\d{1,9}(?:\.\d{1,8})?))?"
    r"\s*(?P<unit>ms|s|us|μs|µs|毫秒|秒|微秒)(?![a-zA-Z0-9_])", re.I)
_CLOCK_FACTOR = {"s": 1000000, "秒": 1000000, "ms": 1000, "毫秒": 1000,
                 "us": 1, "μs": 1, "µs": 1, "微秒": 1}


def _observation_offsets(text):
    """Separate sample points and windows from elapsed-time outcomes."""
    from decimal import Decimal
    result = set()
    for m in _CLOCK_VALUE.finditer(text):
        before = text[max(0, m.start() - 50):m.start()].rstrip().lower()
        after = text[m.end():m.end() + 45].lstrip().lower()
        if re.search(r"(?<![a-z0-9_])t\d*\s*\+$", before):
            kind = "offset"
        elif re.search(r"(?<![a-z0-9_])t\s*=$", before):
            kind = "absolute"
        elif (re.match(r"(?:after\b|post[- ]|之后|后采样|后读)", after) or
              re.search(r"(?:后|之后|起|结束后)\s*\+?$", before)):
            kind = "offset"
        elif (re.match(r"(?:sampling window|observation window|采样窗|观察窗|观测窗)", after) or
              re.search(r"(?:sampling window|observation window|采样窗(?:口)?|观察窗(?:口)?|观测窗(?:口)?)\s*[:=为]?$", before)):
            kind = "window"
        elif (re.search(r"\b(?:read|measure|sample|observe|record)(?:\s+[\w.-]+){0,4}\s+at$", before)
              or re.match(r"(?:时)?(?:采样|测量|读取|读回)", after)):
            kind = "sample"
        else:
            continue
        scale = _CLOCK_FACTOR[m["unit"].lower()]
        result.add((kind, Decimal(m["start"])*scale, Decimal(m["stop"] or m["start"])*scale))
    return result


def _clock_conflict(groups):
    # Different reference frames cannot be equated by matching numbers alone.
    for kind in ("offset", "absolute", "window", "sample"):
        values = [{(lo, hi) for frame, lo, hi in group if frame == kind} for group in groups]
        distinct = {next(iter(x)) for x in values if len(x) == 1}
        if len(distinct) > 1 or any(lo > hi for x in values for lo, hi in x):
            return True
    return False


def _review_paired_windows(proposal, report):
    """Warn about evidence consistency, never infer a cause from a proposed outcome."""
    if not isinstance(proposal,dict):return
    action,yes,no=[str(proposal.get(k,'')).lower()for k in ('target_check','expected_if_true','expected_if_false')]
    if not re.search(r"\b(?:paired|baseline|control|trial|intervention)\b|对照|试验",action):
        return
    points = [_observation_offsets(part) for part in (action, yes, no)]
    if _clock_conflict(points):
        report("first_suggestion", "timing_consistency",
               "Check the sample offsets and reference events in all three fields. Distinguish the time of intervention, the time of sampling and the duration being measured.", "warning")
    elif any(points) and not set.intersection(*points):
        report("first_suggestion", "sample_reference",
               "Verify that both predictions use the sampling point defined in the procedure. Keep the outcome durations independent of the observation window.", "warning")
    elif not any(points) and any(_CLOCK_VALUE.search(part) for part in (yes, no)):
        # Elapsed times can differ across the two outcomes, even by orders of
        # magnitude. Ask for the same reference events, not equal outcome values.
        if not all(re.search(r"\b(?:entry|start|returns?|completion|exit|elapsed|latency|duration)\b|入口|起点|返回|完成|结束|耗时|时延",
                             part, re.I) for part in (action, yes, no)):
            report("first_suggestion", "duration_scope",
                   "Check the start and end events for each measured duration. Label the baseline separately. Preserve distinct durations for contrasting outcomes.", "warning")
    if not re.search(r"\b(?:control|baseline)\b|对照|基线",yes):
        report('first_suggestion.expected_if_true','control_readout','Bind the confirming result to the condition under test and also give the control measurement.', 'warning')
    def counters(text):return set(re.findall(r"\b\w+_(?:cnt|count)\b",text))
    if counters(yes) and not(counters(yes)&counters(no)):
        report('first_suggestion.expected_if_false','same_counter','Confirm and refute using the same counter and target state. Name the measured quantity in each prediction.', 'warning')
    for field,txt in (('target_check',action),('expected_if_true',yes),('expected_if_false',no)):
        for clause in re.split(r"[.;]|\bthen\b",txt):
            bits=re.findall(r"\b([a-z0-9_]+)\s*=\s*([01])\b",clause)
            if len(set(bits))>len({k for k,_ in bits}) and not re.search(r"\b(?:before|after|control|while|versus|from|compared)\b",clause):
                report('first_suggestion.'+field,'phase_conflict','The same state variable has two values in one clause. Verify the order of transitions and separate the phases.', 'warning')
                break


def _review_intervention_evidence(proposal, report):
    """Audit only the proposed test. Never import the grader or infer outcomes."""
    if not isinstance(proposal,dict):return
    a,y,n=[' '.join(str(proposal.get(k,'')).lower().split()) for k in ('target_check','expected_if_true','expected_if_false')]
    if not a or not y or not n:return
    if not re.search(r'\b(?:reset|resume|elr|link_state)\b|链路|复位',a):return
    def note(k,msg):report('first_suggestion',k,msg,'warning')
    if not re.search(r'\b(?:intervention|treated|test arm)\b|干预|试验组',a):
        note('tested_arm','明确指出对照和干预各执行什么，保持对象、输入和测量时点可比。')
    if re.search(r'\bor\b|或者|任选|二选一',a+' '+n):
        note('unique_action','只选一项实际可执行的干预和一条反证，避免备选动作或不同故障的并列结果。')
    if re.search(r'\b(?:reset|resume|elr|link_state)\b|链路|复位',a):
        link=r'\b(?:port\s*\d+|link(?:_state)?)\b.{0,24}\b(up|down)\b|链路.{0,10}(恢复|断开|未恢复)'
        def states(text):
            return {x or y for x,y in re.findall(link,text)}
        parts=re.split(r'[.;]\s*(?=(?:the )?(?:control|intervention)\b)|[；。]\s*(?=干预|对照)',y)
        treated=next((v for v in parts if re.search(r'\bintervention\b|干预',v)),y)
        if not states(treated) or not states(n) or states(treated)&states(n):
            note('target_outcome','确认和反证均需写同一目标在干预后的相反可见状态。仅有握手、命令或计数无法验证最终效果。')
        if not re.search(r'\b(?:post[- ]resume|after (?:elr )?resume|after (?:the )?(?:reset|pulse))\b|恢复后|复位后|脉冲后',a):
            note('sampling_point','用相同参照事件给出恢复后的采样窗口，不要把注入偏移与采样时刻混用。')
        if re.search(r'\b(?:re-?issue|dispatch|directly|bypass|preserv\w*)\b|补发|直接|绕过',a) and (
                not re.search(r'\b(?:ret|rc|status)\s*=\s*(?:0|success)\b|执行成功',n)
                or re.search(r'(?:_cnt|count)\s*=\s*0\b|未发出',n)):
            note('refutation_success','若通过补发或绕过验证因果，反证也要在干预确实成功的前提下观察目标。干预未执行应列为实验无效。')
        for text in (treated,n):
            if not re.search(r'(?:_cnt|count)\s*(?:=|>=|stays|reads|remains|increments to)\s*\d+|计数.{0,6}\d+',text):
                note('quantified_observation','正反读值都要给出可复测的计量值，并明确所属分支和观测窗口。')
                break


_PHASE_SWITCH = re.compile(
    r'\bip\s+link\s+set\s+(?:dev\s+)?(?P<dev>[\w:@-]+(?:\.[\w-]+)*)\s+(?P<state>up|down)\b', re.I)
_INTERFACE_OP = re.compile(
    r'\bethtool\s+-(?P<flag>[LCGlcg])\s+(?P<dev>[\w:@-]+(?:\.[\w-]+)*)'
    r'(?=\s|$|[,.;\x22\x27\x60，。；])(?:\s+(?P<key>[\w.-]+)\s+(?P<val>\d+)\b)?')


def _command_actions(action, force=False):
    """Keep case-sensitive CLI flags distinct in the generic prose check."""
    if not force and (not _PHASE_SWITCH.search(action) or not any(
            x['flag'].isupper() and x['key'] for x in _INTERFACE_OP.finditer(action))):
        return action.casefold()

    def render(m):
        if m['flag'].isupper() and m['key']:
            return f" write {m['key']}={m['val']}, "
        if m['flag'].islower() and not m['key']:
            return f" read {m['dev']}, "
        return m.group()

    # The state change and command-to-device binding are checked independently.
    switches = _PHASE_SWITCH.sub(lambda m: ' state ' + m['state'] + ' ', action)
    return _INTERFACE_OP.sub(render, switches).casefold()


def _interface_phases(proposal, report):
    """Bind each measured setter to a read before cleanup."""
    if not isinstance(proposal, dict):
        return
    action = proposal.get('target_check')
    if not isinstance(action, str) or len(action) > 400:
        return
    switches = list(_PHASE_SWITCH.finditer(action))
    commands = list(_INTERFACE_OP.finditer(action))
    if not commands or not switches:
        return

    def warn(code, note):
        report('first_suggestion.target_check', code, note, 'warning')

    if len({m['dev'] for m in commands + switches}) != 1:
        warn('phase_device', 'Check the network interface on every state change, write, read and restore.')
        return
    cleanup = re.search(_RESTORE, action, re.I)
    end = cleanup.start() if cleanup else len(action)
    measured = [m for m in commands if m.start() < end]
    setters = [m for m in measured if m['flag'].isupper()]
    resets = [m for m in commands if m.start() >= end and m['flag'].isupper()]
    if not setters and not any(m['key'] for m in measured):
        return

    identifiers = {(s['flag'], s['dev'], s['key'], s['val']) for s in setters}
    for key in ('expected_if_true', 'expected_if_false'):
        prediction = proposal.get(key)
        if not isinstance(prediction, str) or len(prediction) > 400:
            continue
        trial = re.split(_RESTORE, prediction, maxsplit=1, flags=re.I)[0]
        for m in _INTERFACE_OP.finditer(trial):
            if m['flag'].isupper() and (m['flag'], m['dev'], m['key'], m['val']) not in identifiers:
                report('first_suggestion.' + key, 'phase_prediction',
                       'Verify the tested command in the prediction against its flag, device, key and value in the procedure.', 'warning')
                break

    phases = {}
    for s in setters:
        state = next((v['state'].lower() for v in reversed(switches) if v.start() < s.start()), 'initial')
        phases.setdefault((s['flag'], s['key'], s['val']), set()).add(state)
    if (any(bool(m['key']) != m['flag'].isupper() for m in measured)
            or any(len(states) < 2 for states in phases.values())):
        warn('phase_command', 'Check flag case and the exact argument list. Repeat the identical setting and value after changing state. Name both measured commands separately.')
    for s in setters:
        boundary = min([end] + [m.start() for m in switches + setters if m.start() > s.start()])
        if not any(m['flag'] == s['flag'].lower() and not m['key']
                   and s.end() <= m.start() < boundary for m in measured):
            warn('phase_query', 'Use the matching case-sensitive read command for the same device after each write, before the next state transition or cleanup.')
            break
    if not re.search(_STATUS, action[:end].lower()):
        warn('phase_status', 'Record the return status of both writes before recovery.')
    if setters and not any(m.start() > setters[-1].start() and m['state'].lower() != switches[0]['state'].lower()
                           for m in switches):
        warn('phase_restore_state', 'Check that the original interface state is restored after measurements.')
    if any(not any(m['flag'] == s['flag'] and m['key'] == s['key'] and m['val'] != s['val']
                   for m in resets) for s in setters if s['key']):
        warn('phase_rollback', 'Identify the previous setting and restore it separately from the original operational state. Verify both before leaving the test.')


def _check_final_conditions(proposal, report):
    """Cross-check the planned operation, the proof it ran and the measured endpoint."""
    if not isinstance(proposal,dict):return
    names=('target_check','expected_if_true','expected_if_false')
    if not all(isinstance(proposal.get(k),str) and proposal[k] for k in names):return
    a,y,n=(proposal[k].lower() for k in names)
    # Ignore interface administration syntax when deciding if this is a reset recovery test.
    scope = _PHASE_SWITCH.sub(' ', a)
    scope = re.sub(r'\bip\s+(?:-o\s+)?link\s+(?:show|list)\b', ' ', scope)
    recovery = bool(re.search(r'\b(?:reset|elr|resume|link_state|link)\b|复位|链路',scope))
    if not recovery and scope == a:return
    def note(field,code,msg):report('first_suggestion.'+field,code,msg,'warning')
    for k in names:
        size=len(proposal[k])
        if 325<size<=400:note(k,'remaining_chars',f'当前 {size}/400 字符，仅余 {400-size}。终稿删去重复背景，不扩写已核实的字段。')
    if not recovery:return
    ret=r'\b(?:ret|rc|status)\s*=\s*(?:0|success)\b|成功执行|执行成功'
    if re.search(r'\b(?:re-?arm|re-?issue|send|pulse|dispatch|preserv\w*|replay\w*|bypass|directly|invoke|issue)\b|补发|重放|直接|绕过',a):
        decisive=re.split(r'[;。]\s*(?:if|若|如果)',n)[0]
        decisive=re.split(r',?\s+(?:unlike |while )?(?:the )?(?:unmodified )?(?:elr )?control\b',decisive)[0]or decisive
        if (not re.search(ret,decisive)or re.search(r'\b(?:failed|skipped|non-?zero|never sent|not sent)\b|未执行|未发出|(?:_cnt|count)\s*(?:=|stays|remains)\s*0\b',decisive)):
            note(names[2],'intervention_not_proven','反证应显示在同一设备和同一时窗中干预本身已成功。只改变最终结果，不要拿干预失败或命令未发出来证伪。')
        if not re.search(ret,y):note(names[1],'confirmation_not_proven','核实干预是否已实际执行，给出明确、可量化的成功读值。')
    for k,v in zip(names[1:],(y,n)):
        if not re.search(r'\b(?:post[- ]resume|after (?:elr )?resume|after (?:the )?(?:pulse|reset)|t0\s*\+)\b|恢复后|复位后|脉冲后',v):
            note(k,'prediction_clock','请在预测内独立写出干预组的测量时点与参照事件。')
        if not re.search(r'\b(?:port\s*\d+|link(?:_state)?)\b.{0,26}\b(?:up|down|recovers?)\b|链路.{0,10}(?:断开|恢复)',v):
            note(k,'terminal_readout','必须给出目标的可见终态。中间标志和计数不代表最终恢复。')


def _experiment_consistency(proposal, report):
    """Check a single planned contrast, without inferring a correct diagnosis."""
    if not isinstance(proposal, dict):
        return
    names = ("target_check", "expected_if_true", "expected_if_false")
    if not all(isinstance(proposal.get(k), str) and proposal[k].strip() for k in names):
        return
    target, yes, no = [proposal[k].casefold() for k in names]

    # This check applies to an explicitly labelled paired experiment.
    # Standalone observations and state-based tests have their own contracts.
    if not re.search(r"\b(?:control|intervention|treatment|paired|test arm)\b|对照|干预|实验组", target):
        return

    def note(key, code, message):
        report("first_suggestion."+names[key], code, message, "warning")

    if not re.search(r"\b(?:control|baseline|unchanged|before)\b|对照|基线", target):
        note(0, "trial_control", "State a control on the same device and stimulus. Name the single changed condition.")
    if not re.search(r"\b(?:run|invoke|send|dispatch|issue|execute|repeat|test|replay|reproduce|compare|"
                     r"enable|switch|disable|apply|trace|measure|decode|verify|inject|bypass|add|set|"
                     r"check|collect|capture|record|read|call|toggle|correlate)\b"
                     r"|执行|调用|重放|发出|开启|切换|注入|对比|测量|记录|读取|启用|采集|验证|检查|解码", target):
        note(0, "trial_procedure", "Use an executable instruction with the exact operation, target and arguments. A condition or result alone cannot reproduce the experiment.")
    control = r"\b(?:control(?: arm| group)?|baseline)\b|对照(?:组)?|基线"
    treated = r"\b(?:intervention(?: arm| group)?|test arm|treatment)\b|干预(?:组)?|实验组"
    if re.search(control, target) and re.search(treated, target):
        if not re.search(control, yes) or not re.search(treated, yes):
            note(1, "condition_labels", "Label the control and intervention results separately in the confirmation. Include a readout for each.")
        if re.search(control, no) and re.search(treated, no):
            note(2, "single_refutation", "Give one incompatible observation under the same successful intervention. Keep the control in the confirmation.")
    # Compare unambiguous single-device experiments. Treat multi-device
    # descriptions separately and avoid reading timestamps as device IDs.
    def devices(s):
        return set(re.findall(r"(?<![0-9a-f])[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]\b", s))
    planned = devices(target)
    if len(planned) == 1 and any(devices(s) - planned for s in (yes, no)):
        note(0, "trial_device_changed", "A prediction names a different device. Verify the target in both arms and predictions.")
    if _clock_conflict([_observation_offsets(yes), _observation_offsets(no)]):
        note(2, "trial_clock_changed", "Use one sampling window with the same reference event in both predictions. Check units and offsets.")
    def readouts(s):
        return set(re.findall(r"\b([a-z][a-z0-9_]{1,55})\s*=(?!=)\s*[-+\w]", s))
    ys, ns = readouts(yes), readouts(no)
    if ys and ns and not (ys & ns):
        note(2, "trial_endpoint_changed", "The predicted readout names differ. Compare the same measured endpoint under both predictions.")
    states = r"\b(ret|rc|exit(?:_code)?)\s*=\s*(-?\d+)\b"
    for key, value in re.findall(states, no):
        if int(value) == 0 or not re.search(r"\b"+re.escape(key)+r"\s*=\s*0\b", yes):
            continue
        if re.search(r"\b(?:success(?:ful(?:ly)?)?|succeeds?)\b|成功", no):
            note(2, "trial_execution_result", "Separate the status of each operation from its outcome. A failed intervention cannot verify its downstream effect.")
            break
    def writes(s):
        return set(re.findall(r"\bethtool\s+-L\s+(\S+)\s+combined\s+(\d+)\b", s))
    planned_write = writes(re.split(r"\b(?:restore|rollback|revert)\b|恢复原值|回滚", proposal[names[0]], flags=re.I)[0])
    if len(planned_write) == 1 and any(writes(proposal[k])-planned_write for k in names[1:]):
        note(0, "trial_write_changed", "Keep the setting, device and requested value identical. Record restoration separately after the comparison.")
    restore = re.search(r"\b(?:restore|rollback|revert)\b|回滚", target)
    if restore and not re.search(r"\b(?:read|query|readback|record|inspect|measure|collect)\b|读取|记录|查询|回读", target[:restore.start()]):
        note(0, "restoration_boundary", "Identify the measured command separately from cleanup. Verify the control and test readbacks before restoring the original state.")

    # A labelled intervention should specify an action on the affected subject.
    # Reading a log establishes delivery only if the event itself is also bound.
    ends = list(re.finditer(r"(?:^|[.;。；]\s*)(?:intervention(?: arm| group)?|treatment|干预(?:组)?)\s*[:：]", target))
    if ends:
        clause = target[ends[-1].end():]
        if not re.search(r"\b(?:apply|run|call|invoke|trigger|enable|toggle|disable|issue|replay|dispatch|send|"
                         r"repeat|retry|release|remove|patch|rebuild|defer|restore|reload|restart|inject|"
                         r"bypass|add|set|drive|force|switch|change|compare|decode|trace|correlate)\b"
                         r"|调用|执行|开启|应用|注入|重放|重试|触发|补发|重启|对比|跟踪|核对", clause):
            note(0, "intervention_step", "Start the test phase with the actual intervention. Record which mechanism changes, how to apply it and how to tell that the action ran.")
    if re.search(r"\b(?:control|intervention)\b|干预|对照", target):
        timescale = r"\b(?:immediately|immediate\s+(?:readback|read|measurement|sample|\w+\s+get)|before|after|during|until|within|post[- ]\w+|at\s+t\b)\b|\d+\s*(?:ms|s)\b|之后|之内|立即|毫秒|期间"
        if not all(re.search(timescale, s) for s in (yes, no)):
            note(2, "measurement_reference", "Bind both predictions to the same explicit measurement point or duration. Distinguish the time of injection from the sampling window.")


def _inspect_operation_chain(proposal, report):
    """Review the proposed phases independently of all private labels."""
    if not isinstance(proposal, dict):
        return
    keys = ("target_check", "expected_if_true", "expected_if_false")
    if not all(isinstance(proposal.get(k), str) and 0 < len(proposal[k]) <= 400 for k in keys):
        return
    task, yes, no = (proposal[k].strip() for k in keys)
    if not re.search(r"\b(?:intervention|treatment|test arm|paired trial|control group)\b|干预组?|实验组|对照组", task, re.I):
        return

    def flag(i, code, description):
        report("first_suggestion." + keys[i], code, description, "warning")

    # Avoid splitting decimal times, PCI addresses and command parameters.
    phase = re.split(r"[。；;]|\.(?=\s|$)", task)
    verb = re.compile(r"^(?:(?:please|then|first|next|finally)\s+|先|然后|再|随后|接着)?"
                      r"(?:\b(?:run|inject|apply|trigger|call|observe|compare|read|retrieve|record|execute|"
                      r"repeat|write|measure|change|collect|query|install|load|send|enable|disable|capture|"
                      r"replay|decode|add|reboot|trace|switch|test|set|correlate|check|verify|retry|use)\b"
                      r"|执行|调用|发出|下发|读回|运行|注入|重复|切换|回放|重放|排查|对比|统计|对照|测量|读取|采集|检查|核对|修改|比较|记录|加载)", re.I)
    if not any(verb.match(sentence.strip()) for sentence in phase):
        flag(0, "operational_steps",
             "Give each operation its own executable sentence. Start with the action and name its phase, target, inputs and measurement point. Avoid using the phase heading or a historical observation as the entire action.")
    else:
        # A readable measurement is insufficient when the intervention itself
        # is just a label or a historical note. Check both phases independently.
        labeled = re.compile(r"^\s*(?:control(?: arm| group| phase)?|intervention(?: arm| phase)?|"
                             r"treatment|test arm|baseline|phase [ab12]|trial [ab12]|"
                             r"对照(?:组|阶段)?|基线(?:组|阶段)?|干预(?:组|阶段)?|实验(?:组|阶段)?|处理组)"
                             r"\s*[:：]\s*(.+)", re.I)
        for clause in phase:
            step = labeled.match(clause)
            if step and verb.match(step.group(1)):
                flag(0, "phase_operation",
                     "Put the action, phase, device and sampled value in the same executable sentence in both arms. Distinguish a proposed intervention from the recorded baseline.")
                break
    # Confirm each prediction has an independently interpretable observation.
    readout = re.compile(r"\b(?:readback|reads?|observ\w+|remains?|becomes?|changes?|"
                         r"stays?|shows?|returns?|increases?|decreases?|equals?)\b|"
                         r"读回|观察|测得|增加|减少|升至|降至|恢复|仍|变为|保持|[<>=≤≥≠]", re.I)
    shortcut = re.compile(r"^(?:same as (?:above|control)|otherwise|opposite|vice versa|"
                          r"反之|相反|不支持|同上|与上相反|与前述相反)[.。]?$", re.I)
    for i, prediction in ((1, yes), (2, no)):
        if shortcut.fullmatch(prediction) and not readout.search(prediction):
            flag(i, "implicit_observation",
                 "State the downstream readout and sampling point explicitly under a successful operation. A cross-reference alone cannot distinguish the outcomes.")
    # Keep optional cleanup from obscuring which write the two predictions test.
    cleanup = re.search(r"\b(?:restore|rollback|revert)\b|回滚|恢复原", task, re.I)
    if cleanup and re.search(r"(?:ethtool|ip link set|\bdcb\b)", task, re.I):
        if re.search(r"(?:ethtool\s+-[A-Z]\b|ip link set|\bdcb\s+\w+\s+set)", task[cleanup.end():]):
            flag(0, "cleanup_command",
                 "Separate the measured writes from the restoration command. Specify which change occurs between trials and verify both readbacks before cleanup.")
    # Treat narrative mentions of command names and a changed command as different risks.
    commands = re.compile(r"\bethtool\s+(-[A-Z])\s+([a-zA-Z0-9_.-]+)\s+([A-Za-z-]+)\s+(\d+)\b")
    original = set(commands.findall(task[:cleanup.start()] if cleanup else task))
    if len(original) == 1:
        for i, prediction in ((1, yes), (2, no)):
            writes = set(commands.findall(prediction))
            if writes and writes != original:
                flag(i, "measured_command_changed",
                     "Confirm that the predicted write uses the same operation, device, setting and requested value. Distinguish readback and rollback.")
    # In a causal trial the absence of a successful intervention is not
    # interchangeable with an observed contrary end state after that intervention.
    if (re.search(r"\b(?:not applied|never ran|could not execute|installation failed|did not run)\b|未生效|未执行|加载失败", no, re.I)
            and not re.search(r"\b(?:invalid|inconclusive|discard)\b|实验无效|不作判断|无法判定", no, re.I)):
        flag(2, "invalid_intervention",
             "Check that the operation actually ran in both predictions. A failed setup is inconclusive. Refute with the opposing downstream observation under a verified intervention.")
