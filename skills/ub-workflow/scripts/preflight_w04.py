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
    # An unreferenced receipt, catalog entry or free-text ID never triggers I/O.
    for key, ranges in spans.items():
        base = "observation_receipts." + key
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

    _module_inventory(draft.get("primary_module"), snapshots, report)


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
                     r"|(?:设备|端口|网口|节点|device|port)\s*[a-z](?![a-z0-9])")
_ASSIGN = re.compile(r"([a-z][a-z0-9_.-]*)(?:\s*(?:[=＝]|设为|改为|设置为|为)\s*|\s+)"
                     r"([-+]?(?:0x[\da-f]+|\d+(?:\.\d+)?)|on|off|enabled?|disabled?|true|false)(?![a-z0-9])")
_OTHER_EVENT = r"硬件|计数器|丢包|链路异常|告警|counter|hardware|packet loss|alarm"
_BREAK = r"[，,。；;\n]|然后|随后|并且|(?<![a-z])then(?![a-z])"


def _has(pattern, text):
    return re.search(pattern, text) is not None


def _actions(target, warn):
    """Look for incomplete writes, keeping a later read or restore out of the arguments."""
    steps = re.split(_BREAK, target)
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
    operations = _actions(target, lambda code, message: warn(fields[0], code, message))
    if operations:
        for field in fields:
            _binding(values[field], operations, lambda code, message: warn(field, code, message))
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
    _evidence(draft, workspace, (task, initial), symptom, report)
    _suggestion(draft.get("first_suggestion"), report)
    return issues
