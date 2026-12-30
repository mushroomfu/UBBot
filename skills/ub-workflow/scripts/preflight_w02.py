# SPDX-License-Identifier: MulanPSL-2.0
"""Offline W02 submission checks. Only explicit contract failures are errors.

No source discovery, patch application, evaluation of expressions or verdict
inference. Draft paths and diff headers are lookup keys only.
"""
from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path, PureWindowsPath


def _text(value):
    return (isinstance(value, str) and value.strip().casefold() not in
            {"", "-", "...", "…", "todo", "tbd", "null", "n/a", "待填", "待补充"}
            and not re.fullmatch(r"<[^<>\n]+>", value.strip()))


def _relative(name):
    return (_text(name) and not re.search(r'[\\:\x00-\x1f]', name)
            and all(part not in ("", ".", "..") and not part.endswith((" ", "."))
                    and not PureWindowsPath(part).is_reserved() for part in name.split("/")))


def _read(root, name, *, raw=False):
    """Bound reads to regular files under the public workspace, without links."""
    if not _relative(name):
        raise ValueError
    fd = None
    try:
        parts = (root, *name.split("/"))
        for index, part in enumerate(parts):
            last = index == len(parts) - 1
            if os.name == "nt":
                path = Path(*parts[:index + 1])
                info = path.lstat()
                if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise ValueError
                if last:
                    if not stat.S_ISREG(info.st_mode):
                        raise ValueError
                    fd = os.open(path, os.O_RDONLY | os.O_BINARY)
            else:
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                child = os.open(part, flags if last else flags | os.O_DIRECTORY, dir_fd=fd)
                if fd is not None:
                    os.close(fd)
                fd = child
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 4 * 1024 * 1024:
            raise ValueError
        with os.fdopen(fd, "rb", closefd=False) as stream:
            content = stream.read(info.st_size)
            return content if raw else content.decode("utf-8-sig")
    finally:
        if fd is not None:
            os.close(fd)


def _metadata(root, warn):
    try:
        data = json.loads(_read(root, "fixture/review_context.json"))
        rows = data["patches"]
        if not isinstance(rows, list) or not rows:
            raise ValueError
        patches = {}
        for row in rows:
            key = row["patch_id"]
            if not _text(key) or key in patches:
                raise ValueError
            patches[key] = row
            if not _text(row.get("revision")) or not _files(row.get("changed_files")):
                warn("patch_verdicts." + key, "metadata", "公开版本或变更文件清单不完整，无法完整核对。")
        return patches
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        warn("patch_verdicts", "context", "公开补丁清单缺失或无法解析，无法核对完整性。")
        return {}


_HEADER = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _hunks(diff, *, literal=False):
    """Index old deletion lines and new context/addition lines separately."""
    result = {}
    lines = iter(diff.splitlines())
    current = None
    for line in lines:
        if line.startswith("--- "):
            old = line[4:].split("\t")[0].removeprefix("a/")
            header = next(lines, "")
            if not header.startswith("+++ "):
                return {}
            new = header[4:].split("\t")[0].removeprefix("b/")
            current = old if new == "/dev/null" else new
            result.setdefault(current, [])
        elif line.startswith("@@"):
            match = _HEADER.match(line)
            if not match or current is None:
                return {}
            a, n, b, m = (int(s) if s is not None else 1 for s in match.groups())
            old_end, new_end = a + n, b + m
            entries = []
            while a < old_end or b < new_end:
                body = next(lines, "")
                if body.startswith("\\ "):
                    continue
                if not body or body[0] not in "+- ":
                    return {}
                sign = body[0]
                entries.append((sign, a if sign == "-" else b, body[1:] if literal else body[1:].strip()))
                a += sign != "+"
                b += sign != "-"
                if a > old_end or b > new_end:
                    return {}
            result[current].append(entries)
    return result


def _evidence(root, patch, cache, file):
    name = patch.get("patch_file")
    if not _relative(name) or not name.endswith((".patch", ".diff")):
        return None
    if name not in cache:
        try:
            cache[name] = _hunks(_read(root, "fixture/" + name))
        except (OSError, ValueError):
            cache[name] = {}
    return cache[name].get(file)


def _anchor(row, path, hunks, error, warn):
    first, last = row.get("line_start"), row.get("line_end")
    for field in ("line_start", "line_end"):
        number = row.get(field)
        if type(number) is not int or number <= 0:
            error(path + "." + field, "line", "行号必须是正整数。")
    valid = type(first) is int and type(last) is int and min(first, last) > 0
    if valid and not 1 <= last - first + 1 <= 25:
        error(path + ".line_end", "span", "行号倒置或区间超过 25 行。")
        valid = False
    if not _text(row.get("code_anchor")):
        return
    quote = row["code_anchor"].strip()
    key = path + ".code_anchor"
    if (len(quote.splitlines()) != 1 or quote.startswith(("//", "*/"))
            or quote.startswith("/*") and not quote.partition("*/")[2].strip()
            or quote.startswith("#") and row["file"].endswith((".py", ".sh", ".rb"))):
        error(key, "anchor", "锚点是注释或跨行文本，无法作为单行代码证据。")
    elif not hunks:
        warn(key, "unverified_anchor", "无法从公开补丁核对该文件的锚点。")
    else:
        hits = [(sign, number, hunk) for hunk in hunks
                for sign, number, code in hunk if code == quote]
        if not hits:
            error(key, "anchor", "锚点与该补丁、文件的变更块中任何整行都不一致。")
        elif valid:
            inside = [hit for hit in hits if first <= hit[1] <= last]
            if not inside:
                error(path + ".line_start", "anchor_range", "所引代码不在声明的行号区间内。")
            elif all(sign == "-" and any(s == "+" for s, _, _ in h)
                     for sign, _, h in inside):
                warn(key, "removed_anchor", "锚点仅见于含新增行的变更块旧侧，请核对是否为删除证据。")
            elif all(sign == " " for sign, _, _ in inside) and not any(
                    s != " " and first <= no <= last for _, _, h in inside for s, no, _ in h):
                warn(key, "context_only", "所引范围仅覆盖上下文，未定位到增删行。")


def _files(value):
    return isinstance(value, list) and value and all(map(_relative, value))


def _verdicts(rows, patches, error):
    for key in patches:
        if key not in rows:
            error(f"patch_verdicts.{key}", "missing_patch", "公开清单中的补丁缺少裁决。")
    for key, row in rows.items():
        if not _text(key):
            error("patch_verdicts", "patch_id", "补丁标识为空或无效。")
            continue
        path = "patch_verdicts." + key
        if patches and key not in patches:
            error(path, "unknown_patch", "裁决的补丁标识不在公开清单中。")
        if not isinstance(row, dict):
            error(path, "object", "补丁裁决必须是对象。")
            continue
        if row.get("verdict") not in ("defect_found", "no_defect"):
            error(path + ".verdict", "verdict", "裁决值不符合公开枚举。")
        patch = patches.get(key, {})
        _version(row, patch.get("revision"), path, error)
        files = row.get("checked_files")
        expected = patch.get("changed_files")
        if not _files(files):
            error(path + ".checked_files", "files", "需提供非空的 POSIX 相对路径数组。")
        elif len(files) != len(set(files)) or (_files(expected) and set(files) != set(expected)):
            error(path + ".checked_files", "file_set", "文件清单重复或与该补丁的公开变更范围不一致。")


def _version(row, expected, path, error):
    value = row.get("source_version")
    if not _text(value) or (_text(expected) and value != expected):
        error(path + ".source_version", "version", "版本缺失或与对应补丁的版本不一致。")


# Language checks are advisory. Keep control/negative clauses out of positive
# claims and never use a fixture's example as the domain of a variable.
_ID = r"(?<![a-z0-9_])(?:(?:[a-z0-9_]+_|[a-z])?id|index|idx|identifier|slot)(?![a-z0-9_])|编号|标识符?|序号|索引|下标"
_RANGE = (r"非零|非\s*0|正数|正值|任意|所有|全部|范围|区间|至少|以上|起始|起算|大于|不为|不等于|"
          r"non[- ]?zero|positive|valid range|every|\ball\b|\bany\b|except|[<>≤≥≠]|!=|∈|\d\s*(?:\.\.|~|至)\s*\d")
_SAMPLE = r"样例|示例|举例|例如|代入|算例|取值|sample|example|e\.g\.|for instance|such as"
_CONTROL = (r"不变|不受|无影响|(?<!不)一致|(?<!不)相同|等价|未变|无差|无偏|不触发|正常|差为零|"
            r"unaffected|unchanged|same\b|equivalent|identical|no (?:change|difference|effect)|not affected")
_COVER = r"覆盖|补测|测试|回归|验证|核验|用例|复测|校验|校对|test|verify|check|cover|exercise|regression|validate"
_PAGE_TERMS = r"页号|页帧|页索引|页偏移|转页|按页|pfn|page (?:number|index|frame|offset)|page_shift"
_PAGE = _PAGE_TERMS + r"|>>"
_ALIGN = r"对齐|整除|低位|页内|余数|align|divisible|remainder|low bits|modulo|%"
_BYTE = r"字节|bytes?|\d\s*(?:[kmgt]i?)?b(?![a-z])"
_NUM = r"(?:0x[0-9a-f]{1,16}|\d{1,18})"
_EQUATION = re.compile(
    rf"(?<![a-z0-9_.*+/×÷-])({_NUM})\s*(>>|<<|[-+*×/÷])\s*({_NUM})\s*=\s*"
    rf"(-?{_NUM})(?![a-z0-9_]|\.\d|\s*[-+*/×÷])"
)


def _integer(token):
    return int(token, 16 if "x" in token else 10)


def _arithmetic(text, path, warn):
    for eq in _EQUATION.finditer(text):
        if text[max(0, eq.start()-32):eq.start()].rstrip().endswith(("+", "-", "/", "*", "×", "÷")):
            continue
        left, op, right, stated = eq.groups()
        a, b, c = map(_integer, (left, right, stated))
        if op in ("<<", ">>") and b >= 64:
            continue
        if op in ("/", "÷") and (not b or a % b):
            continue
        if op == "+":
            agrees = a + b == c
        elif op == "-":
            agrees = a - b == c
        elif op in ("*", "×"):
            agrees = a * b == c
        elif op in ("/", "÷"):
            agrees = a == b * c
        elif op == "<<":
            agrees = a << b == c
        else:
            agrees = a >> b == c
        if not agrees:
            warn(path, "arithmetic", f"原文算式 {eq.group()} 两侧数值不符。")
            break


def _explicit_id_interval(trigger):
    """Recognize a stated, non-descending example domain, never infer its bounds."""
    rule = (r"(?:(?:the|valid|allowed|permitted|legal)\s+){0,2}"
            r"(?:ids|indices|identifiers|slots|[a-z][a-z0-9_]*_ids)\s+"
            r"(?:are|range from|run from)\s+([0-9]{1,18})\s+(?:through|to)\s+([0-9]{1,18})"
            r"(?: inclusive)?[.]?")
    if re.search(r"\b(?:control|counterexample|instead|negative case)\b|对照|作为反例",trigger):
        return False
    for part in re.split(r"[。；;，,\n]|\.\s+", trigger):
        value = re.fullmatch(rule,part.strip())
        if value and int(value[1])<=int(value[2]):
            return True
    return False


def _explicit_comparison(text):
    """Recognize a local two-version result under a concrete control.

    This is a presence check only. Both the stated arithmetic and all other
    conditions remain subject to the independent checks in _numerical.
    """
    context = re.compile(r"^(?:on|for|with|under|when)\s+(?:the )?(?:[a-z_][a-z0-9_]*\s*=\s*)?"
                         r"[a-z0-9_]+(?:,\s*[a-z_][a-z0-9_]*\s*=\s*\d{1,18}(?: bytes?| bits?)?)?$")
    equality = re.compile(r"^(?:both (?:versions|revisions|implementations)|the (?:old and new|new and old) versions) "
                          r"(?:produce|return|yield|add|store|compute) (?:the (?:same )?)?"
                          r"(?=[^.;\n]{0,96}\d)[a-z0-9_() \t+*<>/\-]{1,100}$")
    for field in text.splitlines():
        clauses = re.split(r"\.\s+|[；;]",field.strip().removesuffix("."))
        for a,b in zip(clauses,clauses[1:]):
            if not context.fullmatch(a.strip()) or not re.search(r"\d",a):
                continue
            result = b.strip()
            if (equality.fullmatch(result) and re.search(r"(?<![a-z_0-9])\d",result) and not re.search(
                    r"\b(?:and|but|not|only|never|except|instead|or|neither|unless|different|respectively|otherwise|separate|varied|differing|distinct|various|if)\b",result)):
                return True
    return False


def _domains(trigger, text, anchor, path, warn):
    target = path + ".trigger_condition"
    if not re.search(_ID, text + " " + anchor):
        return
    # A range on a configuration, or in a control clause, is not an ID domain.
    clauses = re.split(r"[。；;，,\n]|(?=\bcontrol\b|对照|作为反例)", trigger)
    scope = " ".join(c for c in clauses if re.search(_ID, c) and not re.search(_CONTROL, c))
    if not re.search(_RANGE, scope) and not _explicit_id_interval(trigger):
        warn(target, "id_domain", "触发条件未明确区分标识符的适用范围与单个输入。")
    positive = r"(?:非零|非\s*0|non[- ]?zero|positive|!=\s*0|>\s*0|≠\s*0)"
    universal = rf"(?:所有|任意|全部|\ball\b|\bany\b|every)\s*(?:{_ID})\s*(?:均|都|皆|always|will)"
    zero_control = any(re.search(rf"(?:{_ID})\s*(?:==?|为|取|is)\s*0(?!\d)", clause)
                       and re.search(_CONTROL, clause) for clause in clauses)
    if (re.search(universal, scope) and (zero_control or re.search(positive, scope))
            and not re.search(r"除|except|排除|\bnot\b|并非", scope)):
        warn(target, "zero_scope", "全称触发断言与非零限定或对照并存，请核对零值是否被包含。")
    example = rf"(?:{_ID})\s*(?:==?|为|取|is|:|：)\s*({_NUM})(?![a-z0-9_])"
    parts = re.split(r"[。；;，,\n]", text)
    inputs = {_integer(item) for part in parts if not re.search(_CONTROL, part)
              for item in re.findall(example, part)}
    if not any(inputs) and not any(re.search(rf"(?:{_SAMPLE}).{{0,32}}[1-9]", part)
                                   and not re.search(_CONTROL, part) for part in parts):
        warn(path, "example", "未见独立代入的具体标识符算例。")
    boundaries = {_integer(item) for item in re.findall(example, text)}
    if 0 not in boundaries and not re.search(r"(?<!非)零值|零号|为零|(?<!non)(?<!non-)(?<!non )\bzero\b", text):
        warn(path, "zero", "请单独核对零值是否有效。在主触发条件中保留一个具体失败输入，边界核算如需说明，另用一句交代。")
    if 1 not in boundaries and not re.search(r"首个正|最小正|第一个正|first positive|smallest positive", text):
        warn(path, "first_positive", "单独复算首个合法正值，区分单位转换前后的结果。不要把额外的对照代入同一触发条件。")
    identifiers = set(re.findall(r"(?<![a-z0-9_])[a-z][a-z0-9_]*_id(?![a-z0-9_])", anchor))
    cited = set(re.findall(r"(?<![a-z0-9_])[a-z][a-z0-9_]*_id(?![a-z0-9_])", scope))
    if identifiers and cited and identifiers.isdisjoint(cited):
        warn(target, "id_binding", "触发条件中的标识符与锚点中的标识符不同，未见对应关系。")

    # Restrict multiplication to an unambiguous, single worked input.
    step = re.search(r"(?:每步|每个编号|per step)\s*(?:偏移差|差|增加|多|delta)?\s*[:=为]?\s*(\d{1,18})\s*(?:字节|bytes?)", text)
    total = re.search(r"(?:总差|总偏移差|total delta)\s*[:=为]?\s*(\d{1,18})\s*(?:字节|bytes?)", text)
    if step and total and len(inputs - {0}) == 1:
        if int(step[1]) * max(inputs) != int(total[1]):
            warn(path, "scaled_delta", "单个算例的编号、每步字节差与所报总差不相符。")


def _addresses(text, anchor, path, warn):
    if re.search(r"指针|pointer|\bptr\b", text + " " + anchor) and not re.search(
            r"sizeof|元素|类型|强转|字节指针|缩放|element|pointee|cast|scaled?|char\s*\*|u8\s*\*", text + " " + anchor):
        warn(path, "pointer_unit", "指针偏移未说明元素大小或字节寻址方式。")
    if not re.search(_PAGE, text + " " + anchor):
        return
    raw = " ".join(part for part in re.split(r"[。；;\n]", text)
                   if re.search(r"地址|基址|原始|address|base|raw|addr|0x|\+", part))
    # Allow symbolic bases and paired expressions as well as literal addresses.
    if not re.search(_BYTE, text) or len(re.findall(rf"{_NUM}|\+|=", raw)) < 2:
        warn(path, "raw_address", "页转换前未见两侧原始地址的数值或带单位的表达式。")
    steps = re.findall(r">>|除以|右移|/|floor|转为|转换|换算|取整|pfn\s*\(|shift|divide", text)
    paired = re.search(r"分别|各自|两者均|各取|each|both|separately|individually", text)
    if not steps or (len(steps) < 2 and not paired):
        warn(path, "page_steps", "未见两个地址先各自转换再比较的步骤。")
    if re.search(r"(?:页号差|页帧差|pfn delta|page (?:difference|delta))\s*(?:=|为|是|is)?\s*[-+]?\d+\s*(?:字节|bytes?\b|[km]?i?b\b)", text):
        warn(path, "page_unit", "页号差使用了字节单位。")
    if not re.search(_ALIGN, text):
        warn(path, "alignment", "页号结论未说明基址对齐或页内余量的前提。")
    for clause in re.split(r"[。；;\n]", text):
        if re.search(r"不一定|未必|不能|不保证|并非|不代表|可能|未见|未证|取决于|\b(?:not|may|might|unless|if)\b", clause):
            continue
        if (re.search(_PAGE, clause) and re.search(r"必然|一定|必定|总是|always|guaranteed|necessarily", clause)
                and re.search(r"对齐未知|未对齐|不论.*对齐|任意基址|unknown alignment|regardless of alignment", clause)):
            warn(path, "page_claim", "基址对齐不确定，原文却无条件断言页号结果。")
            break
    for match in re.finditer(
            rf"(?:均|都|同时|both)\s*(?:按|为|are)?\s*({_NUM})\s*(?:字节|bytes?|b)?\s*(?:对齐|aligned)"
            rf"[^。;；\n]{{0,40}}?(?:相差|差值|差|differ by|delta)\s*(?:为|=)?\s*({_NUM})\s*(?:字节|bytes?|b\b)", text):
        boundary, distance = map(_integer, match.groups())
        if boundary and distance % boundary:
            warn(path, "alignment_delta", "所述两个同边界对齐地址的字节差不是该边界的整数倍。")
            break


def _term_delta(text, path, warn):
    """Match one explicitly named pair of byte terms and its stated raw difference."""
    pair = re.compile(
        rf"\b(?P<role>baseline|original|previous|patched|changed|new)\s+(?:expression|term|offset|value)"
        rf"\b[^,;.\n]{{0,115}}?(?:evaluates?\s+to|is|equals?|=)\s*"
        rf"(?P<value>{_NUM})[ -]*(?:bytes?|b)\b", re.I,
    )
    values = {False: [], True: []}
    for match in pair.finditer(text):
        new = match["role"].lower() in ("patched", "changed", "new")
        values[new].append(_integer(match["value"].lower()))
    if len(values[False]) != 1 or len(values[True]) != 1:
        return
    difference = values[True][0] - values[False][0]
    for match in re.finditer(
        rf"\braw\s+(?:byte\s+)?(?:delta|difference)\s+(?:is\s+|of\s+|=\s*)?([+-]?{_NUM})[ -]*(?:bytes?|b)\b"
        rf"|\braw\s+([+-]?{_NUM})[ -]*(?:bytes?|b)\s+(?:delta|difference)\b", text, re.I,
    ):
        if re.search(r"\b(?:not|never|no|without|rather than)(?: the| a)?\s*$", text[:match.start()], re.I):
            continue
        token = (match[1] or match[2]).lower()
        stated = _integer(token)
        if stated != (difference if token[0] in "+-" else abs(difference)):
            warn(path, "term_delta", "Check the stated raw difference against the changed term minus the "
                 "original term. Keep a total offset distinct from the difference. Remove any unsupported delta.")
            return


def _caller_attribution(source, impact):
    # A narrow advisory for an explicit "X consumes field ... set by Y" claim.
    # Do not infer control flow from incomplete hunks or unfamiliar syntax.
    name = r"[A-Za-z_]\w*"
    match = re.search(
        rf"\b({name})(?:\(\))?\s+(?:directly\s+)?consumes?\s+(?:the\s+)?"
        rf"({name}(?:->|\.)({name}))\s+(?:set|written|computed|produced)\s+by\s+({name})(?:\(\))?"
        rf"\s+and\s+(?:derives?|computes?|writes?|assigns?|stores?)\s+(?:the\s+)?"
        rf"({name}(?:->|\.)({name}))\b", impact.replace(chr(96), ""),
    )
    if not match or match[1] == match[4]:
        return False
    if re.search(r"\b(?:not|never|whether|if)\s*$", impact[:match.start()], re.I):
        return False

    def body(fn):
        # Only bounded, column-zero C definitions with an unambiguous closing brace.
        hits = re.findall(rf"^[^\s#{{}};][^;{{}}\n]{{0,170}}\b{re.escape(fn)}\s*"
                          rf"\([^;{{}}]{{0,640}}\)\s*\{{(.*?)^\}}", source, re.M | re.S)
        return hits[0] if len(hits) == 1 else ""

    caller, helper = body(match[1]), body(match[4])
    return bool(caller and helper and re.search(rf"\b{re.escape(match[4])}\s*\(", caller)
                and all(not re.search(rf"\b{re.escape(field)}\b", caller)
                        and re.search(rf"(?:->|\.){re.escape(field)}\s*=(?!=)", helper)
                        for field in (match[3], match[6])))


def _converted_argument(source, claim):
    """Warn when a conversion at a call site is attributed to the receiving routine."""
    for m in re.finditer(r"\b([A-Za-z_]\w*)(?:\(\))?\s+(?:itself\s+)?(?:converts?|shifts?|divides?)\s"
                         r"[^;.\n]{0,80}?\b([A-Za-z_]\w*)\s*(>>|/)\s*(\w+)\b", claim.replace(chr(96), "")):
        if re.search(r"\b(?:not|whether|never|if)\s*$",claim[:m.start()],re.I):
            continue
        call, operand, operator, divisor = map(re.escape, m.groups())
        if re.search(rf"\b{call}\s*\([^;{{}}()]{{0,460}}?\b{operand}\s*{operator}\s*{divisor}\b", source):
            return True
    return False


def _partial_assignment(source, impact):
    for match in re.finditer(
        r"\b(?:the )?(?:patched|changed|new|multiplied|scaled) (?:offset |stride )?term "
        r"(?:itself )?is (?:directly )?(?:assigned|written|stored) (?:to|in) "
        r"([A-Za-z_]\w*(?:->|\.)[A-Za-z_]\w*)\b", impact.replace(chr(96), ""),
    ):
        if re.search(r"\b(?:not|whether|never|if)\s*$", impact[:match.start()], re.I):
            continue
        writes = re.findall(rf"\b{re.escape(match[1])}\s*=(?!=)\s*([^;{{}}]{{1,480}});", source)
        if len(writes)==1 and '*' in writes[0] and '+' in writes[0]:
            return True
    return False


def _check_owner(workspace, row, path, patch, hunks, warn):
    if not hunks or not _files(patch.get("changed_files")) or row["file"] not in patch["changed_files"]:
        return
    if not re.search(r"consume|term |>>|/", row["rationale"]+row["impact"]):
        return
    try:
        directory = json.loads(_read(workspace, "fixture/review_context.json"))["base_dir"]
        if not _relative(directory):
            return
        source = _read(workspace, "fixture/" + directory + "/" + row["file"])
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        return
    for field in ("rationale", "impact"):
        if _converted_argument(source, row[field]):
            warn(path+"."+field, "argument_evaluation",
                 "The named conversion appears inside a call argument. Verify which function evaluates "
                 "the expression and which receives the converted value. Do not assign both roles to the callee.")
    if _partial_assignment(source, row["impact"]):
        warn(path+".impact", "partial_assignment",
             "The field assignment includes a sum. Check if your stated term is only one addend. "
             "Distinguish the computed address from the offset that changes.")
    if _caller_attribution(source, row["impact"]):
        warn(path + ".impact", "caller_assignment",
             "Check the named function against the source. Calling a helper does not establish that "
             "the caller itself consumes or computes a field. Identify the actual assignment and "
             "separate it from the caller and downstream effects.")


def _mapped_units(fields, path, warn):
    """Only compare a page-start difference to an explicitly bound host page size."""
    pages = set()
    for value in re.findall(r"(?<![\w])(?:kernel_page_size_bytes|page_size)\s*=\s*(\d{3,10})\b",
                            fields.get("trigger_condition", ""), re.I):
        n = int(value)
        if n > 0 and not n & (n-1):
            pages.add(n)
    if len(pages) != 1:
        return
    size = next(iter(pages))
    mapped = re.compile(
        r"\b(?:maps?|remaps?)\s+(?:(?!(?:raw|offset|by|to|at|from|not|never)\b)[a-z][\w-]*\s+){0,6}"
        r"(?:pages?|frames?|regions?|windows?|vmas?|mappings?)\s+(?:starting\s+)?(?:at\s+)?"
        r"([0-9]{1,19})[ -]*(bytes?|b|kib|mib)\s+"
        r"(?:past|away|beyond|before|after|higher|lower|ahead|behind)\b", re.I,
    )
    for name, value in fields.items():
        for match in mapped.finditer(value):
            prefix = value[:match.start()].rstrip()
            if re.search(r"\b(?:does not|would not|do not|cannot|never|not|doesn't|whether)$", prefix, re.I):
                continue
            distance = int(match[1]) * {"kib": 1024, "mib": 1024**2}.get(match[2].lower(), 1)
            if distance % size:
                warn(path+"."+name, "page_multiple",
                     "This mapped distance is not divisible by the stated page size. Keep raw byte terms "
                     "in the calculation. Check the actual converted arguments separately and describe "
                     "the mapped consequence without assigning it the raw distance.")


def _conversion_claims(fields, path, warn):
    """Flag unit jumps at a page conversion. Keep uncertainty distinct from a false claim."""
    _mapped_units(fields, path, warn)
    impact = fields.get("impact", "")
    if re.search(r"\b(?:pfn|(?:physical|mapped|device|hardware) (?:[a-z0-9_/-]+ ){0,2}page)\b", impact, re.I) and re.search(
            r"\b(?:all|any|each|every)\s+(?:(?:positive|non[- ]?zero)\s+[\w.>-]+|[\w.>-]+\s*>\s*0\b)",
            impact, re.I):
        warn(path+".impact", "universal_page",
             "A claim covering all positive inputs needs a proof across admissible base alignments. "
             "Check the smallest input after conversion. Scope the conclusion to the worked input if necessary.")
    for name, line in fields.items():
        for clause in re.split(r"[;；。]|\.(?:\s|$)", line.casefold()):
            if re.search(r"\b(?:never|not|no|without|whether)\b|并非|没有", clause):
                continue
            if re.search(r"\b\w*pfn\w*\s*(?:\(\))?\s+(?:takes?|receives?|accepts?)\s+(?:an? |the )?"
                         r"(?:[a-z-]+ ){0,3}(?:physical|byte|raw) address\b", clause):
                warn(path+"."+name, "consumer_unit", "Verify the formal parameter against the call site. Distinguish a page number from a raw byte address.")
            if (re.search(r"(?:moving|moves?|shifts?|starts?|displaces?) (?:the )?(?:mmap|mapping|mapped page)\b"
                          r"|(?:mapping|mapped page|mmap) (?:starts?|moves?|shifts?)\b|映射(?:页起点|起始)", clause)
                    and re.search(r"\d+\s*(?:bytes?\b|[kmg]?i?b\b|字节)", clause)):
                warn(path+"."+name, "mapped_delta", "Check whether the numeric difference refers to the raw calculation or the resulting aligned page. A page-start delta must be a page multiple.")


def _pointer_operation(source):
    """An assignment through a pointer is not by itself address arithmetic."""
    if not re.search(r"指针|pointer|\bptr\b",source,re.I):
        return False
    if re.search(r"[+]|加上|相加|\bplus\b",source,re.I):
        return True
    # Remove only the unary star at a plain assignment destination.
    # Leave a multiplication on the RHS and arithmetic on an input in place.
    lhs = re.compile(r"\*(?=\s*[a-zA-Z_]\w{0,79}(?:\s*(?:->|\.)\s*[a-zA-Z_]\w{0,79}){0,4}\s*=(?!=))")
    return "*" in lhs.sub("",source)


def _numerical(row, path, coverage, warn):
    fields = {key: row[key].casefold().replace("`", "") for key in ("trigger_condition", "rationale", "impact")}
    text = "\n".join(fields.values())
    anchor = row["code_anchor"].casefold()
    category = row.get("defect_category")
    source = text + " " + anchor + " " + (category if _text(category) else "")
    if not (re.search(r"arithmetic|stride|offset|步长|跨距|偏移|偏址|页号|页帧|pfn|指针运算|pointer math", source)
            or _pointer_operation(source)
            or re.search(_PAGE, text) and re.search(_BYTE, text)):
        return
    for field, value in fields.items():
        _arithmetic(value, path + "." + field, warn)
    _domains(fields["trigger_condition"], text, anchor, path, warn)
    _term_delta(fields["rationale"], path+".rationale", warn)
    _conversion_claims(fields, path, warn)
    if not re.search(r"原来|原先|原式|原值|原为|原始|原偏移|原地址|原步长|修改前|变更前|基线|旧|应为|预期|"
                     r"old|before|baseline|expected|original|previous|from\b|→|->", text):
        warn(path + ".rationale", "baseline", "未见变更前的计算依据，难以与变更后比较。")
    if not (re.search(r"差|多出|少了|增加|减少|增量|偏大|偏小|delta|δ|difference|excess|larger|smaller|[-−]", text)
            and re.search(r"[×*]|乘以|每|per\b|times\b|stride|步长", text)):
        warn(path, "stride_delta", "未见每步偏移与总差值的推导关系。")
    if not re.search(_BYTE + r"|页|位|元素|pages?|bits?|elements?|words?", text):
        warn(path, "offset_unit", "偏移量未注明计量单位。")
    _addresses(text, anchor, path, warn)
    combined = text + "\n" + coverage
    if not _explicit_comparison(combined) and not any(re.search(_CONTROL, part) and re.search(
            _ID + r"|对照|配置|模式|规格|条件|输入|当|control|config|mode|case|when|input|\d", part)
            for part in re.split(r"[。；;\n]", combined)):
        warn(path, "control", "未见不受影响的输入或配置及其对照结果。")
    if not re.search(_COVER, combined) and not coverage.strip():
        warn(path, "coverage", "未见针对触发条件与对照条件的覆盖建议。")


def _changes(row, path, hunks, warn):
    """Compare explicit claims on the same named parameter, not entire clauses."""
    same, changed = set(), {}
    name = r"(?<![a-z0-9_])([a-z_][a-z0-9_]*|映射长度|长度|步长|基址|偏移量|页大小)"
    for key in ("trigger_condition", "rationale", "impact"):
        for phrase in re.split(r"[，,；;。\n]", row[key].casefold().replace("`", "")):
            if re.search(r"假设|若|如果|并非|不是|不代表|假如|\b(?:if|unless|not|never)\b", phrase):
                continue
            same.update(re.findall(name + r"\s*(?:保持不变|未改变|未变|不变|(?:is |remains )?unchanged)", phrase))
            for item in re.findall(name + r"\s*(?:被改为|改成|改为|已改变|发生变化|变为|(?:was |is )?changed\b)", phrase):
                changed[item] = key
    unchanged = set()
    for hunk in hunks or ():
        if not any(code == row["code_anchor"].strip() for _, _, code in hunk):
            continue
        for sign, _, code in hunk:
            match = re.match(r"([a-zA-Z_]\w*)\s*=(?!=)", code)
            if sign == " " and match:
                unchanged.add(match[1].casefold())
    for item, key in changed.items():
        if item in same or item in unchanged:
            warn(path + "." + key, "change_scope",
                 f"原文称 {item[:48]} 已改变，与未变描述或补丁中的上下文赋值需核对。")


def _taxonomy(workspace):
    try:
        task = _read(workspace, "task.md")
    except (ValueError, OSError):
        return set()
    for line in task.splitlines():
        if "defect_category" in line and "taxonomy" in line:
            return set(re.findall(r"`([a-z][a-z_0-9]*)`", line.partition("taxonomy")[2]))
    return set()


def _coverage(obj):
    return "\n".join(value.casefold() for key, value in obj.items()
                     if isinstance(key, str) and re.search(r"cover|test|control|recommend|suggest|verification", key)
                     and isinstance(value, str))


def _substitutions(hunk):
    """Collect local name substitutions without interpreting code or treating them as defects."""
    removed, added = [], []
    for sign, _, line in hunk:
        if sign not in ("+", "-") or line.startswith(("//", "/*", "*", "#")):
            continue
        tokens = re.findall(r"[A-Za-z_]\w*|[^\s\w]+|\d+", line[:2048])
        (removed if sign == "-" else added).append(tokens)
    if len(removed) != len(added):
        return set()
    result = set()
    for old, new in zip(removed, added):
        if len(old) != len(new):
            continue
        for before, after in zip(old, new):
            if before != after and re.fullmatch(r"[A-Za-z_]\w*", before) and re.fullmatch(r"[A-Za-z_]\w*", after):
                result.add((before, after))
    return result


def _coverage_recheck(workspace, patches, findings, cache, warn):
    for key, patch in patches.items():
        changed = patch.get("changed_files")
        if not _files(changed):
            continue
        locations = {name: _evidence(workspace, patch, cache, name) or [] for name in changed}
        covered = set()
        for finding in findings:
            if not isinstance(finding, dict) or finding.get("patch_id") != key:
                continue
            name = finding.get("file")
            if not _relative(name) or not _text(finding.get("code_anchor")):
                continue
            for index, hunk in enumerate(locations.get(name, [])):
                if any(code == finding["code_anchor"].strip() for _, _, code in hunk):
                    covered.add((name, index))
        matches = set()
        for name, idx in covered:
            matches.update(_substitutions(locations[name][idx]))
        if not matches:
            continue
        for name, hunks in locations.items():
            for idx, hunk in enumerate(hunks):
                if (name, idx) in covered or not matches.intersection(_substitutions(hunk)):
                    continue
                warn("patch_verdicts."+str(key), "parallel_change",
                     f"Recheck the analogous edit in {name}, hunk {idx+1}, independently. If a separate consumer is affected, give it its own evidence and impact. Do not infer a defect from textual similarity.")



def _named_profiles(profiles, key, text):
    # C identifiers can touch Chinese prose without intervening spaces.
    return [p for p in profiles if isinstance(p, dict) and _text(p.get(key))
            and re.search(r"(?<!\w)" + re.escape(p[key]) + r"(?!\w)", text, re.I | re.ASCII)]


def _profile_examples(workspace, row, path, warn):
    """Warn about ambiguous examples, using the staged public configuration only."""
    try:
        settings = json.loads(_read(workspace, "fixture/review_context.json"))
        profiles = settings["environment_parameters"]["qos_vl_profiles"]
    except (KeyError, OSError, TypeError, ValueError):
        return
    if not isinstance(profiles, list):
        return
    context = " ".join(row[k] for k in ("trigger_condition", "rationale", "impact", "code_anchor"))
    if not (re.search(r"\b(?:(?:ctp_)?(?:req|resp)_vl|request vl|response vl|cdma_cfg_ctp_vl|ctrlq_vl_bitmap|qos_vl_profiles)\b", context, re.I | re.ASCII)
            or _named_profiles(profiles, "profile_id", context)):
        return
    trigger = row["trigger_condition"].lower()
    impact = row["impact"].lower()
    _profile_consequence(row, path, warn)
    _review_lane_scopes(row,profiles,path,warn)
    _check_consumer_bounds(row,profiles,path,warn)
    named = _named_profiles(profiles, "profile_id", trigger)
    if len(named)==1 and re.search(r"\b(?:req_vl|resp_vl)\b",trigger,re.I):
        if not re.search(r"\b(?:mask|bitmap|ctrlq_vl_bitmap)\b",trigger,re.I):
            warn(path+".trigger_condition","input_state","Identify the source state that selects the example, including any mask supplied by the profile. Do not use the loaded result as the configured value.")
    if len(named) != 1:
        warn(path+".trigger_condition", "example_scope",
             "Use one named example per finding. Separate any control in the explanation and check it independently.")
        return
    profile = named[0]
    measurements = re.findall(r"\breads\s+req_vl\s*=\s*(\d+)\b",trigger)
    if measurements and "cdma_cfg_ctp_vl" in trigger:
        # Never treat a consumer readback as the user's configured input.
        trigger = re.sub(r"\breads\s+req_vl\s*=\s*\d+\b","",trigger)
        if any(str(profile.get("resp_vl")) != value for value in measurements):
            warn(path+".trigger_condition","check_readback",
                 "Trace the selected table element independently from the configured request and response lanes.")
    for field in ("req_vl", "resp_vl", "ctrlq_vl_bitmap"):
        literals = re.findall(r"\b"+field+r"\s*=\s*(0x[0-9a-f]{1,16}|[0-9]{1,16})\b", trigger, re.ASCII)
        try:
            expected = int(str(profile[field]), 0)
            mismatch = any(int(x, 0) != expected for x in literals)
        except (KeyError, ValueError):
            continue
        if mismatch:
            warn(path+".trigger_condition","input_vs_output",
                 "Check assignments against the selected profile. Describe any observed output separately in impact.")
    if re.search(r"\b(?:stale|missing|unpopulated)\b",impact) and not re.search(
            r"\b(?:sl_idx|index|slot)\s*(?:=|is)?\s*\d+|\[\d+\]",impact):
        warn(path+".impact","consumer_result",
             "A stale or absent entry can have different effects. Trace one exact selected index, table value and externally visible result.")
    if not re.search(r"\b(?:sl_idx|index|slot)\b|索引|下标",impact) or not re.search(
            r"\b(?:\w+\s*\(|\w+_vl\s*\[)|消费者|调用方",impact):
        warn(path+".impact","consumer_example",
             "Trace the example through a specific consumer, including its checked index and actual result. Distinguish control behavior from this input.")



def _profile_consequence(row,path,warn):
    trigger=row["trigger_condition"];reason=row["rationale"];effect=row["impact"]
    if not re.search(r"\b(?:req_vl|resp_vl|ctp_req_vl|request vl|response vl)\b",trigger+" "+reason,re.I | re.ASCII):
        return
    if not re.search(r"(?:\b(?:index|sl_idx|slot)\s*(?:=|is)?\s*\d+|\b(?:ctp_)?(?:req|resp)_vl\s*\[\d+\])",trigger+" "+effect,re.I):
        warn(path+".impact","index_witness","Trace one in-scope input into a specific table position. Check the array length and compare the real element loaded with the configured input.")
    if not re.search(r"bitmap|0x[0-9a-f]+", trigger+" "+reason,re.I):
        warn(path+".rationale","source_state","Show how the initial table was populated from the source input. Do not assume that a stale entry exists.")
    if len(set(re.findall(r"\bprofile_[a-z_0-9]+\b",trigger+" "+effect,re.I)))>1:
        warn(path+".trigger_condition","control_isolation","The explanation spans multiple profiles. Calculate each independently. A changed implementation need not change the observed value in the control.")
    if re.search(r"stale|missing|unpopulated",effect,re.I) and not re.search(r"(?:=\s*|(?:VL|lane)\s+)\d+",effect,re.I):
        warn(path+".impact","observed_mismatch","Use one precise downstream consequence and show why it differs. A possible missing value is not a concrete example.")


def check(draft: dict, workspace: Path) -> list[dict]:
    """Return diagnostics in stable input order without modifying the report."""
    issues = []

    def error(path, code, message):
        issues.append(dict(level="error", path=path, code=code, message=message))

    def warn(path, code, message):
        issues.append(dict(level="warning", path=path, code=code, message=message))

    if not isinstance(draft, dict):
        error("$", "object", "答卷必须是 JSON 对象。")
        return issues
    if draft.get("fabricated_evidence") is not False:
        error("fabricated_evidence", "evidence_flag", "证据声明缺失或不是契约要求的布尔值。")
    verdicts = draft.get("patch_verdicts")
    if not isinstance(verdicts, dict) or not verdicts:
        error("patch_verdicts", "verdicts", "缺少非空的逐补丁裁决对象。")
        verdicts = {}
    patches = _metadata(workspace, warn)
    _verdicts(verdicts, patches, error)
    findings = draft.get("findings")
    if not isinstance(findings, list):
        error("findings", "findings", "审查意见必须是数组。")
        return issues

    seen, cache = set(), {}
    taxonomy = _taxonomy(workspace)
    coverage = _coverage(draft)
    required = ("patch_id", "file", "code_anchor", "trigger_condition", "rationale", "impact")
    for index, row in enumerate(findings):
        path = f"findings[{index}]"
        if not isinstance(row, dict):
            error(path, "object", "每条审查意见必须是对象。")
            continue
        for field in required:
            if not _text(row.get(field)):
                error(path + "." + field, "required", "缺少实值文本或仍为占位符。")
        # Keep the delivered review succinct. Boundary scratch work stays local.
        for field, limit in (("trigger_condition", 500), ("rationale", 800), ("impact", 800)):
            value = row.get(field)
            if isinstance(value, str) and len(value.strip()) > limit:
                error(path+"."+field, "length",
                      f"Field has {len(value.strip())} characters, limit {limit}. Keep one worked input.")
        category = row.get("defect_category")
        if "defect_category" in row and (not _text(category) or taxonomy and category not in taxonomy):
            error(path + ".defect_category", "category", "缺陷分类为空或不在题面枚举内。")
        key = row.get("patch_id")
        if not _text(key):
            continue
        seen.add(key)
        patch = patches.get(key, {})
        verdict = verdicts.get(key)
        if not isinstance(verdict, dict):
            error(path + ".patch_id", "unbound", "该意见没有对应的补丁裁决。")
            verdict = {}
        elif verdict.get("verdict") == "no_defect":
            error(path + ".patch_id", "contradiction", "该意见与对应补丁的无缺陷裁决冲突。")
        _version(row, patch.get("revision", verdict.get("source_version")), path, error)
        file = row.get("file")
        files = patch.get("changed_files", verdict.get("checked_files"))
        if not _relative(file) or (_files(files) and file not in files):
            error(path + ".file", "file", "引用路径无效或不属于该补丁的文件清单。")
            continue
        hunks = _evidence(workspace, patch, cache, file)
        _anchor(row, path, hunks, error, warn)
        if all(_text(row.get(field)) for field in required):
            _changes(row, path, hunks, warn)
            _check_owner(workspace, row, path, patch, hunks, warn)
            _profile_examples(workspace, row, path, warn)
            _numerical(row, path, coverage + "\n" + _coverage(row), warn)
    for key, row in verdicts.items():
        if isinstance(row, dict) and row.get("verdict") == "defect_found" and key not in seen:
            error(f"patch_verdicts.{key}.verdict", "unsupported", "有缺陷裁决缺少对应意见。")
    _review_scenarios(workspace, findings, warn)
    _coverage_recheck(workspace, patches, findings, cache, warn)
    return issues


def _review_lane_scopes(row,profiles,path,warn):
    """Check independent numerical examples against the provided public profiles."""
    by_name={str(x['profile_id']).lower():x for x in profiles if isinstance(x,dict)and x.get('profile_id')}
    if not by_name:return
    pattern=r'\b(?:'+'|'.join(map(re.escape,by_name))+r')\b'
    names=re.findall(pattern,row['trigger_condition'].lower())
    if len(set(names))!=1:return
    def note(field,code,msg):warn(path+'.'+field,code,msg)
    for field in ('trigger_condition','rationale','impact'):
        text=row[field].lower()
        points=list(re.finditer(pattern,text))
        for i,match in enumerate(points):
            part=text[match.end():points[i+1].start()if i+1<len(points)else None]
            entry=by_name[match[0]]
            try:
                mask=int(entry['ctrlq_vl_bitmap'],0)
                raw=[j for j in range(mask.bit_length()) if mask>>j&1]
                mapped=[entry['ue_sl_vl_map'][str(j)] for j in entry['ctp_sl']]
            except (KeyError,TypeError,ValueError):continue
            if any(int(m,16)!=mask for m in re.findall(r'(?:mask|bitmap|掩码)\s*=?\s*(0x[a-f0-9]+)',part)):
                note(field,'scoped_mask','逐个配置核对名称与掩码。把对照配置和主例分段说明，不能共用一个位图。')
            if mapped==raw:
                if any(int(v)!=len(raw) for v in re.findall(r'ctp_vl_num\s*=\s*(\d+)',part)):
                    note(field,'control_count','对照计数必须与该配置有效位数及映射结果一致。')
            if not re.search(r'baseline|original|mapped|原始映射|基线',part):
                for pos,val in re.findall(r'ctp_req_vl\[(\d+)\]\s*=\s*(\d+)',part):
                    if int(pos)>=len(raw) or raw[int(pos)]!=int(val):
                        note(field,'table_position','按声明的枚举顺序重新展开位图。数组位置与实际通道值是两个量。')
                        break
    effect=row['impact']
    if not re.search(r'\b(?:wrong|incorrect|mismatch|misconfig\w*|mix\w*|conflict|invalid)\b|错误|误用|混用|错配|冲突',effect,re.I):
        note('impact','explicit_effect','核对调用者已证实的直接影响。比较同一输入的行为。如果一边拒绝访问，就没有该次读取的数值。配置中的合法值不能代替实际返回。')
    if len(set(re.findall(pattern,(' '.join(row[k]for k in ('rationale','impact'))).lower())))>1:
        note('rationale','isolate_control','每个配置单独说明来源、索引和结果。仅对照没有差异时，应限定否定结论的作用范围。')


def _check_consumer_bounds(row, profiles, path, warn):
    """Check each selected slot against its own producer and evaluation phase."""
    fields=[row.get(k)for k in ('trigger_condition','rationale','impact')]
    if not all(isinstance(x,str)for x in fields):return
    t,r,a=(s.lower().replace(chr(96),'') for s in fields)
    if not re.search(r'\bcdma_cfg_ctp_vl\b|\bctp_req_vl\b',a):return
    chosen=[p for p in profiles if isinstance(p,dict)and isinstance(p.get('profile_id'),str)and re.search(r'\b'+re.escape(p['profile_id'])+r'\b',t)]
    if len(chosen)!=1:return
    try:
        p=chosen[0];mask=int(p['ctrlq_vl_bitmap'],0)
        if not 0<mask<1<<16:return
        raw=[i for i in range(16)if mask&(1<<i)]
        mapped=[p['ue_sl_vl_map'][str(i)]for i in p['ctp_sl']]
    except (ValueError,TypeError,KeyError):return
    indexes={int(v)for v in re.findall(r'\bsl_idx\s*=\s*(\d{1,4})\b',a)}
    if len(indexes)>1:
        warn(path+'.impact','mixed_slot_effect','每个索引独立推导。对照与主例分句，区别数组容量和有效计数。')
    if len(indexes)!=1:return
    i=next(iter(indexes))
    if i>=len(mapped):
        if re.search(r'expected (?:request vl|req_vl)|should (?:return|read) \d+|预期请求|应读取|应返回\s*\d',a):
            warn(path+'.impact','rejected_slot_value','该基线索引超出有效映射数。拒绝访问与读取配置值是不同结果，不能把合法槽位的值当作被拒绝访问的返回值。')
        if not re.search('einval|reject|拒绝',a):
            warn(path+'.impact','baseline_decision','核对同一索引的基线分支。若已说明边界和行为，保留原有证据。不要由合法配置值推断这次访问一定成功。')
        # An absent baseline slot is not an old value. Keep the configured
        # lane separate from what that specific access could have returned.
        rejected = r'(?:-einval\b|reject(?:ed|s|ion)?\b|out of (?:range|bounds)|拒绝|越界)'
        prior = r'(?:\b(?:base|baseline|old|original|previous(?:ly)?|before|prior)\b|基线|旧版|原数组|原版本)'
        old_result = re.search(prior+r'[^;。；]{0,108}'+rejected+'|'+rejected+r'[^;。；]{0,54}'+prior,a)
        if i < len(raw) and not old_result:
            contrast = re.search(r'\b(?:instead of|rather than|versus|vs\.?)\s+(?:the\s+)?'
                                 r'(?:expected\s+)?(?:request\s+)?(?:vl\s*)?(\d{1,4})\b'
                                 r'|(?:而非|而不是|对比原值)\s*(\d{1,4})\b',a)
            if contrast and int(contrast[1] or contrast[2]) in mapped:
                warn(path+'.impact','absent_slot_comparison',
                     '请区分映射表中的配置值和同一索引读取的实际返回值。基线没有该槽位时，先说明边界判断，避免把其他槽位写成旧读数。')
    if i<len(raw) and any(int(v)!=raw[i]for v in re.findall(r'cfg->req_vl\s*=\s*(\d{1,4})\b',a)):
        warn(path+'.impact','selected_value','消费值和所述位图按位枚举的该索引不一致。先核实当前配置、数组和索引。')
    if re.search(r'\b(?:programs|programmed|invoked|called|calls|passes \d+ to)\b|下发|调用|硬件',a)and not re.search(r'only if|depends on|assuming|provided that|仅当|若|取决于|前提|条件成立',a):
        warn(path+'.impact','consumer_postcondition','先核对已证明的读取或赋值。只有声称后续调用确实发生时，才需要证明所有调用前提。独立参数未知时，不推断具体实参或调用结果。')
    if 'ctp_req_vl'in r and 'bitmap' in r and not re.search(r'\b(?:raw bitmap|vl_bitmap|response vl|resp_vl|ubase_ctrlq_query_vl)\b|响应|位图',r):
        warn(path+'.rationale','producer_provenance','独立写明位图来源、映射来源和新旧状态，不要省略改变发生在哪一步。')


def _page_quantity_mismatches(text, page, hardware):
    """Compare only exact, literal macro values to one selected public configuration."""
    if type(page) is not int or page <= 0 or page & (page - 1):
        return []
    units = {"PAGE_SHIFT": page.bit_length() - 1, "PAGE_SIZE": page}
    if type(hardware) is int and hardware > 0:
        units["hardware_page_size_bytes"] = hardware
    names = "|".join(units)
    literal = re.compile(r"(?<![\w.])(" + names + r")\s*(?:==?|:)\s*"
                         r"(0[xX][0-9A-Fa-f]{1,12}|0|[1-9][0-9]{0,12})(?!\w|\.\d|\s*(?:[+*/<>-]|[kKmMgG]i?[Bb]))")
    return sorted({k for k, v in literal.findall(text)
                   if int(v, 16 if v.lower().startswith("0x") else 10) != units[k]})


def _page_steps(old, new, page):
    """All possible shifts in page number for equal unknown base residues.

    Given offset x, floor((base+x)/page) changes at the residue (-x) % page.
    Compare both independent steps at every such breakpoint.
    """
    if any(type(v) is not int or v < 0 or v >= 2**64 for v in (old,new,page)):
        raise ValueError("bounded unsigned quantities expected")
    if not page or page & (page-1):
        raise ValueError("page size must be a power of two")
    return {((base+new)//page - (base+old)//page)
            for base in (0, (-old)%page, (-new)%page)}


def _scoped_quantities(row, name, profiles, page, hardware, path, warn):
    """A public profile does not fix a base address or justify switching units."""
    if any(type(v) is not int or v <= 0 or v >= 2**32 or v & (v-1) for v in (page,hardware)):
        return
    aliases = [p.get("config_id") for p in profiles if isinstance(p,dict)]
    if not aliases or not all(isinstance(s,str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}",s) for s in aliases):
        return
    if len(set(s.casefold() for s in aliases)) != len(aliases) or name not in aliases:
        return
    text = {k:row.get(k) for k in ("trigger_condition","rationale","impact")}
    if not all(type(s) is str and len(s) <= 4000 for s in text.values()):
        return
    named = re.compile(r'(?<![\w.])(?:'+'|'.join(re.escape(s)for s in aliases)+r')(?!\w)',re.I)
    for field in ("rationale","impact"):
        # Check explicit literals only when the same clause names exactly one profile.
        for clause in re.split(r"[。；;\n]|(?<=[.!?])\s+",text[field]):
            labels = {m.casefold() for m in named.findall(clause)}
            if not labels or len(labels)!=1 or re.search(r"\b(?:not|never|if|would|instead of|incorrect)\b|并非|不等于|假如|错误",clause,re.I):
                continue
            target = next(p for p in profiles if isinstance(p,dict) and
                          str(p.get("config_id")).casefold() in labels)
            if _page_quantity_mismatches(clause,target.get("kernel_page_size_bytes"),hardware):
                warn(path+"."+field,"literal_profile_conflict",
                     "本句的显式数值与同句指定的配置不一致。请将当前算例和对照分开，逐个核实页字节数、移位位数和硬件步长。")
                break
    effect=text["impact"]
    description=text["rationale"]+" "+effect
    if not re.search(r"(?i)\bpfn[s]?\b|page frame|页帧|页号|>>\s*PAGE_SHIFT",description):
        return
    _index_conversion_scope(row, name, page, hardware, path, warn)
    # Read only labelled byte *offsets* provided by the author. A new address,
    # a delta or an expression with unknown operands is not an offset.
    form=re.compile(r"(?<!\w)(old|original|new|patched|旧|原始|新)\s*(?:byte\s+)?(?:offset|字节偏移|偏移量)"
                    r"\s*(?:=|:|：|为|\bis\b)\s*(\d{1,16})\s*(?:bytes?\b|B\b|字节)(?!\s*[-+*/])", re.I)
    claim=re.compile(r"(?i)(?:\bPFN\s+(?:delta|change)\b|页号差|页帧差)\s*(?:=|为|:|：|\bis\b)\s*([+-]?\d{1,16})(?!\w|\.\d|\s*[-+*/])")
    single = {s.casefold() for s in named.findall(" ".join(text.values()))}=={name.casefold()}
    markers = form.findall(description);diffs=claim.findall(effect)
    if (not single or len(markers)!=2 or len(diffs)!=1
            or re.search(r"\b(?:not|never|may|might|if|assuming|unless|either|or|could)\b|并非|可能|若|假设|或者|取决于|不等于",description,re.I)):
        return
    offsets = {k.lower() in {"new","patched","新"}:int(v)for k,v in markers}
    if len(offsets)!=2:
        return
    shifts=_page_steps(offsets[False],offsets[True],page)
    if int(diffs[0]) not in shifts:
        warn(path+".impact","page_step_conflict",
             "给出的两个字节偏移与页号差无法在同一基址下同时成立。核对差值方向、换算单位和实际消费的页规格。")
    elif len(shifts)>1 and not re.search(r"(?i)align|residue|remainder|low bits|对齐|余数|低位|页内",description):
        warn(path+".impact","unbound_page_step",
             "所报的固定页号差依赖基址页内余量。请分别换算原、新地址，并注明支撑该结论的基址条件。")


def _precondition_review(row,path,warn):
    """Keep unknown initialization state separate from values established by earlier writes."""
    trigger=row.get("trigger_condition")
    if not isinstance(trigger,str) or len(trigger)>1500:
        return
    if (re.search(r"(?i)\b(?:zero[- ]initiali[sz]ed|fresh(?:ly)?|initially|just allocated|newly allocated)\b|全新|清零后|初始值",trigger)
            and re.search(r"(?i)\b(?:[A-Za-z_]\w*(?:count|size|num|cnt|length|bitmap)|count|size|length|bitmap)"
                          r"\s*(?:==?|\bis\b|为)\s*(?:0x0+|0|zero|零)(?!\w)",trigger)
            and not re.search(r"(?i)\b(?:assuming|if|provided|unless|after|before the first write)\b|假如|假设|若|前提|首次写入前",trigger)):
        warn(path+".trigger_condition","initial_state_at_use",
             "请沿调用顺序核对对象创建后到实际读取前的所有赋值。分配时的初始值未必是被审查函数的入参。若是条件假设，说明它何时可达。")


def _index_conversion_scope(row, name, page, hardware, path, warn):
    """Check an explicit same-index stride substitution without deriving a caller verdict."""
    anchor=row.get("code_anchor","")
    if not isinstance(anchor,str) or len(anchor)>512 or page==hardware:
        return
    if not re.search(r"(?<!\w)"+re.escape(name)+r"(?!\w)",row["trigger_condition"],re.I):
        return
    ref=r"[A-Za-z_]\w{0,48}(?:(?:->|\.)[A-Za-z_]\w{0,48})?"
    expr=re.fullmatch(r"\s*(?:("+ref+r")\s*\*\s*PAGE_SIZE|PAGE_SIZE\s*\*\s*("+ref+r"))\s*;?\s*",anchor)
    if not expr:
        return
    key=re.escape(expr[1] or expr[2])
    vals=re.findall(r"(?<![\w.>])"+key+r"\s*(?:==?|为|\bis\b)\s*([1-9]\d{0,8})(?!\w|\.\d|\s*[-+*/])",row["trigger_condition"])
    if len(set(vals))!=1:
        return
    hardware_token=r"\b(?:[A-Z_][A-Z_0-9]{0,55}_)?HW_PAGE_SIZE\b"
    source=row["rationale"].replace(chr(96),"")
    if not re.search(r"(?<![\w.>])"+key+r"\s*\*\s*"+hardware_token+"|"+hardware_token+r"\s*\*\s*"+key+r"(?!\w)",source):
        return
    if not re.search(r"\bold\b|\boriginal\b|\bprevious\b|基线|原始|原式|原值|修改前|旧",source,re.I):
        return
    combined=source+" "+row["impact"]
    if not re.search(r"\bPFNs?\b|\bpage frame\b|>>\s*PAGE_SHIFT|页号|页帧",combined,re.I):
        return
    idx=int(vals[0])
    if len(_page_steps(hardware*idx,page*idx,page))<2:
        return
    explicit=r"(?:low bits|page residue|low[- ]order bits|base (?:is |assumed )?(?:page[- ]?)?aligned|depending on (?:the )?(?:alignment|base)|page[- ]aligned base|基址.{0,8}(?:低位|余数|对齐)|页内偏移)"
    if not re.search(explicit,combined,re.I) and not re.search(r">>\s*PAGE_SHIFT.{0,255}>>\s*PAGE_SHIFT",combined,re.S):
        warn(path+".impact","frame_case_split",
             "用同一基址比较两个表达式。分别转换完整地址并检查页内余量跨边界的情形。字节位移与页号差的计量单位不同。若已给出充分条件，保留该条件和原算例。")


def _raw_register_assignments(text,name):
    """Read the input mask independently of explicitly named derived locals."""
    assignments = re.compile(r"(?<![\w.>])(?P<owner>(?:[a-zA-Z_]\w{0,79}(?:->|\.)){1,5})?"
                             + re.escape(name)+r"\s*=\s*(?P<value>0x[0-9a-f]{1,16}|\d{1,20})\b",re.I)
    seen = list(assignments.finditer(text))
    result = []
    for item in seen:
        if item['owner'] is None and re.search(
                r"(?:\blocal(?: (?:value|variable|copy))?|局部(?:变量|值|副本)?)\s*[:：]?\s*$",
                text[:item.start()],re.I):
            continue
        result.append(item['value'])
    return result


def _explicit_display_pair(field, text):
    """Recognize labelled before/after display literals, never validate values."""
    if len(text)>2048 or not re.fullmatch(r"[A-Za-z_]\w{0,63}",field):
        return False
    literal = (r"""["'\x60“‘]\s*""" + re.escape(field)
               + r"""\s*[:：]\s*[^"'“”‘’\x60\r\n]{0,158}["'\x60”’]""")
    old = r"(?:expected|original|previous|old|before|原来|原始|预期)(?: (?:output|display))?"
    new = r"(?:observed|actual|revised|new|after|现在|实际|变更后)(?: (?:output|display))?"
    before = rf"{old}\s*[:=：]?\s*{literal}"
    after = rf"{new}\s*[:=：]?\s*{literal}"
    token = r"(?<![a-zA-Z0-9_])"
    relation = r"\s*(?:,?\s*(?:versus|vs\.?|instead of|compared with)|[.;。；]|→|->|而非|对比|而)\s*"
    if re.search(r"\b(?:not|neither|unconfirmed|unknown|hypothetical|incorrectly|claim)\s+",text,re.I):
        return False
    return bool(re.search(token+rf"(?:{before}{relation}{after}|{after}{relation}{before})",text,re.I))


def _edit_reminder(finding):
    """Bound the advice to lengths the author can see in this draft."""
    lengths = {k:len(finding[k].strip()) for k in ("trigger_condition","rationale","impact")}
    if lengths["trigger_condition"]<350 and max(lengths["rationale"],lengths["impact"])<570:
        return ""
    return (" Check the size before moving a clause. Current characters: "
            f"trigger_condition {lengths['trigger_condition']}/500, rationale {lengths['rationale']}/800, "
            f"impact {lengths['impact']}/800. Remove repeated wording, keep all evidence, "
            "and recheck edited fields before submitting.")


def _review_scenarios(workspace, findings, warn):
    """Keep each finding tied to a public example and distinguish inputs from outputs."""
    try:
        source = json.loads(_read(workspace, "fixture/review_context.json"))
    except (OSError, ValueError, TypeError):
        return
    values = source.get("environment_parameters") if isinstance(source, dict) else None
    if not isinstance(values, dict):
        return
    profiles = values.get("host_kernel_configs")
    samples = values.get("sample_register_inputs")
    responses = values.get("ubase_response_samples")
    seen = {}
    for i, finding in enumerate(findings):
        if not isinstance(finding, dict):
            continue
        if not all(isinstance(finding.get(k), str) for k in
                   ("patch_id", "file", "trigger_condition", "rationale", "impact")):
            continue
        path = f"findings[{i}]"
        trigger = finding["trigger_condition"]
        why = finding["rationale"]
        effect = finding["impact"]
        fields = " ".join((trigger, why, effect))
        _precondition_review(finding,path,warn)
        anchor = finding.get("code_anchor")
        page_context = fields + " " + (anchor if isinstance(anchor, str) else "")
        if (isinstance(profiles, list) and values.get("hardware_page_size_bytes")
                and (re.search(_PAGE_TERMS + r"|页大小|页尺寸|\b(?:page[ _]size|kernel_page_size_bytes|hardware_page_size_bytes)\b", page_context, re.I | re.ASCII)
                     or _named_profiles(profiles, "config_id", page_context))):
            selected = _named_profiles(profiles, "config_id", trigger)
            if len(selected) != 1:
                warn(path+".trigger_condition", "page_profile_scope",
                     "Name one host configuration for the failing example. Put any independent control in a separate sentence.")
            else:
                page = selected[0].get("kernel_page_size_bytes")
                _scoped_quantities(finding,selected[0]["config_id"],profiles,page,values.get("hardware_page_size_bytes"),path,warn)
                conflict = _page_quantity_mismatches(trigger, page, values.get("hardware_page_size_bytes"))
                for s in re.findall(r"(?<!\w)(?:kernel_page_size_bytes|page_size)\s*=\s*(\d{1,12})\b", trigger, re.I|re.ASCII):
                    if type(page) is int and int(s) != page:
                        if "PAGE_SIZE" not in conflict:
                            conflict.append("host page size")
                        break
                if conflict:
                    warn(path+".trigger_condition", "page_profile_value",
                         "Review " + ", ".join(conflict) + " for this configuration. Distinguish log2 shifts, host page bytes, device stride and the final consumer unit.")
            if re.search(r"\b(?:pfn|page frame number)\b", fields, re.I) and re.search(
                    r"\b(?:pfn|page frame number)\b\s*(?:is|=|by|为|偏移)\s*[-+]?\d+\s*(?:bytes?|字节)\b",
                    fields, re.I):
                warn(path+".impact", "frame_units",
                     "Frame numbers count pages. Report byte offsets separately and account for the base alignment before shifting.")
            if re.search(r"\b(?:queue_id|jfs_id|queue->id)\b", fields, re.I):
                chosen = set(re.findall(r"\b(?:queue_id|jfs_id|queue->id)\s*=\s*(\d+)\b", trigger, re.I))
                if len(chosen) > 1:
                    warn(path+".trigger_condition", "index_scope",
                         "Trace one valid index through both revisions. Keep zero, first-positive and same-page controls outside the trigger.")
        if isinstance(responses, list):
            if re.search(r"(?<![-\w])EINVAL\s*(?:=|is|\()\s*-\s*\d+", fields):
                warn(path+".impact", "errno_direction",
                     "Check the exact forwarded expression. A positive errno constant and its negation have opposite signs. Avoid unsupported numeric values.")
            if re.search(r"(?<!\w)len\s*<", trigger) and not re.search(
                    r"(?:\bhdr_len\s*<=\s*len\b|\blen\s*>=\s*hdr_len\b|\blen\s*=\s*\d+\b)", trigger):
                warn(path+".trigger_condition", "input_interval",
                     "Check the producer and forwarding guard together. Use one bounded integer comparison with the source variable names and correct inclusive and exclusive limits. State units separately. Keep type definitions and any sizeof expression in the rationale, and avoid introducing new aliases.")
        if not isinstance(samples, list) or not isinstance(values.get("protocol_bit_layout"), dict):
            continue
        # Only group reports with a common patch, file and category. A second
        # independent defect may still be valid, so this remains advisory.
        category = finding.get("defect_category")
        if isinstance(category, str) and category:
            key = (finding["patch_id"], finding["file"], category)
            if key in seen:
                warn(path, "overlapping_examples",
                     f"Compare the mechanism with findings[{seen[key]}]. If one change causes both symptoms, combine the examples. Keep independent defects separate.")
            else:
                seen[key] = i
        # Check a potential input/output naming collision without interpreting
        # a quoted, unit-bearing display value as an assignment to a register.
        public_fields = {k for sample in samples if isinstance(sample, dict)
                         for k in sample if k != "case" and re.fullmatch(r"[A-Za-z_]\w{0,63}", k)}
        for name in sorted(public_fields):
            variable = re.escape(name)
            if not re.search(r"(?<![A-Za-z0-9_])" + variable + r"\s*=\s*(?:0x[0-9a-f]+|\d+)\b", trigger, re.I):
                continue
            rendered = (r"""["'“‘\x60]\s*""" + variable + r"\s*[:：]\s*\d+\s*(?:[kmgt]?(?:bps|hz)|[kmgt]i?b)\b")
            if re.search(rendered, effect, re.I) and not _explicit_display_pair(name,effect):
                warn(path+".impact", "register_display_scope",
                     "Separate the raw mask assignment from the consumer display. Identify the original and revised outputs, with units, in distinct clauses. Preserve literal output and order, including repeated values.")
                break
        if not category and public_fields:
            key = (finding["patch_id"], finding["file"], None)
            if key in seen and any(re.search(r"(?<![A-Za-z0-9_])"+re.escape(k)+r"(?![A-Za-z0-9_])", trigger, re.I)
                                   and re.search(r"(?<![A-Za-z0-9_])"+re.escape(k)+r"(?![A-Za-z0-9_])",
                                                 findings[seen[key]]["trigger_condition"], re.I)
                                   for k in public_fields):
                warn(path, "shared_register_examples",
                     f"Check whether findings[{seen[key]}] and this one concern the same changed operation or only share a register. Merge repeated examples of one mechanism. Retain independent defects with distinct supporting locations.")
            else:
                seen[key] = i
        examples = [q for q in samples if isinstance(q, dict) and isinstance(q.get("case"), str)
                    and q["case"] and re.search(r"\b"+re.escape(q["case"])+r"\b", trigger, re.I)]
        if len(examples) > 1:
            warn(path+".trigger_condition", "combined_input_examples",
                 "Keep the primary input distinct. Report a contrast with its own input and output if it adds evidence."+_edit_reminder(finding))
        # A named bit may describe an unset control. Only inspect explicit
        # affirmative statements about a single sample's original register.
        if len(examples) == 1:
            for key, source_value in examples[0].items():
                if key == "case" or not isinstance(source_value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{1,16}", source_value):
                    continue
                flag = re.compile(r"(?<![A-Za-z0-9_])"+re.escape(key)+r"\s*(?:\(\s*"+re.escape(source_value)+r"\s*\))?"
                                  r"\s*(?:has\s+|的\s*)?bit\s*([0-9]{1,2})(?!\d)\s*(?:(?:is\s+)?set\b|置位|为\s*1(?!\d))", re.I)
                if any(not (int(source_value, 16) & (1 << int(m[1]))) for m in flag.finditer(trigger)):
                    warn(path+".trigger_condition", "register_bit_state",
                         "Recompute the selected bit from the original input mask. Separate the configured value, any narrowed local value and the consumer's result.")
        if len(examples) == 1:
            for key, source_value in examples[0].items():
                if key == "case" or not isinstance(source_value, str) or not re.fullmatch(r"0x[0-9a-fA-F]{1,16}", source_value):
                    continue
                matches = _raw_register_assignments(trigger,key)
                if not matches or any(int(literal, 16 if literal.lower().startswith("0x") else 10) != int(source_value, 16)
                                      for literal in matches):
                    warn(path+".trigger_condition", "register_sample",
                         f"Check the value of {key} in the stated input sample. Keep the configured mask separate from the decoded result.")
        if not re.search(r"\bbits?\s*\d+|第\s*\d+\s*位|(?<!\w)1[uU]?(?:[lL]{1,2})?\s*<<\s*(?:[0-9]|[1-5][0-9]|6[0-3])(?![\w.])", fields, re.I):
            warn(path+".rationale", "register_bit",
                 "Relate the set bits of the original mask to the protocol mapping in order. Check the consumer output independently.")
