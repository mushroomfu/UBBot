# SPDX-License-Identifier: MulanPSL-2.0
"""Bounded public review reminders. No grading, draft rewriting or witness creation."""
from __future__ import annotations

import json
import re
import stat
from bisect import bisect_right
from itertools import islice
from pathlib import Path, PureWindowsPath


def _text(value):
    return value if isinstance(value, str) and len(value) <= 4096 else ""


class _PublicFiles:
    """Only fixed public metadata and explicitly cited revision files, per call."""

    def __init__(self, root):
        self.root = root
        self.cache = {}
        self.sources = {}
        self.functions = {}
        self.remaining = 1024 * 1024

    def read(self, relative):
        if relative in self.cache:
            return self.cache[relative]
        if len(self.cache) >= 24 or len(relative) > 512 or relative.count("/") > 24:
            return None
        self.cache[relative] = None
        path = self.root
        try:
            for part in relative.split("/"):
                if (not part or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved()
                        or re.search(r'[\\:\x00-\x1f<>|"?*]', part)):
                    return None
                path = path / part
                info = path.lstat()
                if (stat.S_ISLNK(info.st_mode) or
                        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    return None
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_size > min(256 * 1024, self.remaining)):
                return None
            self.remaining -= info.st_size
            with path.open("rb") as stream:
                raw = stream.read(info.st_size + 1)
            if len(raw) == info.st_size and b"\0" not in raw:
                self.cache[relative] = raw.decode("utf-8-sig")
        except (OSError, ValueError):
            pass
        return self.cache[relative]


_ID = r"[a-zA-Z_][a-zA-Z_0-9]{0,79}"
_NAME = rf"{_ID}(?:(?:->|\.){_ID}){{0,5}}"
_NUM = r"[+-]?(?:0[xX][\da-fA-F]{1,16}|0|[1-9][0-9]{0,19})"
_UNIT = r"(?:[KMGT]iB|[Bb]ytes?|B)"
_END = r"(?![a-zA-Z_0-9]|\.\d|,\d|\s*[-+*/%<>=&|^])"
_BIND = re.compile(rf"(?<![a-zA-Z_0-9.>])({_NAME})\s*(?:=|\bis\b|为|等于)\s*"
                   rf"({_NUM})(?:\s*({_UNIT}))?{_END}")
_MUL = re.compile(rf"(?<![\w.>])({_NAME})\s*\*\s*({_NAME})(?![\w.]|->|\s*\()")
_OFFSET = re.compile(rf"(?<![a-zA-Z_0-9.>])({_NAME}|{_NUM})\s*\+\s*({_NUM})\s*"
                     rf"({_UNIT})?\s*\)?\s*>>\s*(\d{{1,2}})(?![a-zA-Z_0-9])")
_BASE = re.compile(rf"\b(old|new|original|patched)[ _-]+base(?: address)?\s*(?:=|is)\s*"
                   rf"({_NUM})\s*({_UNIT})?{_END}", re.I)
_SCOPE = re.compile(r"\b(?:control|alternatively|otherwise|another|instead|example \d+)\b|对照|另一个", re.I)


def _number(value, unit=None):
    return int(value, 0) * {"KiB": 1024, "MiB": 1024**2, "GiB": 1024**3,
                            "TiB": 1024**4}.get(unit, 1)


def _parameters(files):
    try:
        context = json.loads(files.read("fixture/review_context.json") or "{}")
    except (ValueError, RecursionError):
        return []
    params = context.get("environment_parameters") if isinstance(context, dict) else None
    if not isinstance(params, dict):
        return []
    groups = [[params]]
    for items in list(params.values())[:64]:
        if isinstance(items, list) and 0 < len(items) <= 128 and all(isinstance(x, dict) for x in items):
            groups.append(items)
    return groups


def _profile_observations(key, trigger, bindings):
    """Keep an explicitly derived local separate from a unique source member.

    Without an unambiguous owner, retain every binding. This check does not
    evaluate assignments or infer a value absent from a draft.
    """
    if key not in bindings or not re.fullmatch(_ID,key):
        return bindings.get(key,set())
    owners={k for k in bindings if k.endswith(("."+key,"->"+key))}
    if len(owners)!=1:
        return bindings[key]
    observations=set()
    local=False
    for assignment in _BIND.finditer(trigger):
        name, number, unit=assignment.groups()
        if name!=key:
            continue
        if re.search(r"(?:\blocal(?: (?:value|variable|copy))?|局部(?:变量|值|副本)?)\s*[:：]?\s*$",
                     trigger[:assignment.start()],re.I):
            local=True
        else:
            observations.add(_number(number,unit))
    if not local:
        return bindings[key]
    return bindings[next(iter(owners))] | observations


def _profile_values(groups, trigger, bindings, warn):
    tokens = set(re.findall(r"[a-zA-Z_][a-zA-Z_0-9-]*", trigger))
    seen = {}
    for group in groups:
        # Only select by a unique literal label, never by the numeric value being checked.
        selected = [item for item in group if any(isinstance(v, str) and v in tokens
                                                  for v in item.values())]
        if group is groups[0]:
            selected = group
        if len(selected) != 1:
            continue
        for key, value in selected[0].items():
            if key not in bindings or type(value) not in (str, int):
                continue
            if re.fullmatch(_NUM, str(value)):
                seen.setdefault(key, set()).add(_number(str(value)))
    for key, values in seen.items():
        actual=_profile_observations(key, trigger, bindings)
        if len(values) == 1 and (actual.isdisjoint(values) or (actual!=bindings[key] and not actual.issubset(values))):
            warn("trigger_condition", "profile_operand",
                 f"核对 {key} 的赋值与所选公开配置中的同名输入，区分原始值、换算量与消费端结果。")


def _split_residue(text, base, quantum):
    """A symbolic quotient and a bounded remainder may express the low bits."""
    scale = rf"(?:{quantum}\s*\*\s*{_ID}|{_ID}\s*\*\s*{quantum})"
    split = re.search(rf"(?<![\w.>]){re.escape(base)}\s*=[^;。\n]{{0,160}}?"
                      rf"(?<!\w){scale}\s*\+\s*({_ID})(?!\w)", text)
    if not split:
        return False
    remainder = re.escape(split[1])
    return bool(re.search(rf"\b0\s*(?:<=|≤)\s*{remainder}\s*<\s*{quantum}\b", text))


def _addresses(trigger, body, bindings, warn):
    bases = {}
    for label, raw, unit in _BASE.findall(trigger + "\n" + body):
        side = "old" if label.lower() in ("old", "original") else "new"
        bases.setdefault(side, set()).add(_number(raw, unit))
    if len(bases) == 2 and bases["old"].isdisjoint(bases["new"]):
        warn("rationale", "base_change", "前后比较给出的基址不同，核对是否在同一起点隔离了变更的影响。")

    shifts = _OFFSET.findall(body)
    if len(shifts) != 2:
        return
    (a, x, ux, k), (b, y, uy, m) = shifts
    def base_values(token):
        return {_number(token)} if re.fullmatch(_NUM, token) else bindings.get(token, {token})
    if base_values(a) != base_values(b):
        warn("rationale", "base_change", "两个移位式的起点不同，核对其是否表示同一个基址。")
        return
    if k != m or not 0 < int(k) < 64 or re.fullmatch(_NUM, a) or a in bindings:
        return
    quantum = 1 << int(k)
    if ((_number(x, ux) - _number(y, uy)) % quantum == 0
            or _split_residue(trigger + "\n" + body, a, quantum)):
        return
    if (re.search(r"\b(?:PFNs?|frames?|pages?)\b|页[号帧数]", body, re.I)
            and not re.search(r"align|residue|remainder|low bits|modulo|\bmod\b|%|对齐|余数|低位|分情况",
                              trigger + "\n" + body, re.I)):
        warn("impact", "base_residue", "两个位移的低位不同，核对整址移位的进位条件和基址依据，区分字节差与页号差。")


# Restrict arithmetic to fully stated exact equations. In particular, do
# not infer a missing operand, an implicit unit conversion or a cast.
_PROOF_UNIT = rf"(?:{_UNIT}|(?:bits?|elements?|pages?|vectors?|slots?|items?|entries|s|ms|us|ns))"
_QUANTITY = rf"({_NUM})(?:\s*({_PROOF_UNIT}))?"
_EXACT = re.compile(
    rf"(?<![\w./*\-+%]){_QUANTITY}\s*(\+|-|\*|×|minus|plus|times)\s*"
    rf"{_QUANTITY}\s*(?:=|equals|gives|yields|,\s*or)\s*{_QUANTITY}"
    r"(?=\s*[,;，。；)]|\s*\.(?!\d)|\s*$)"
)


def _scale(value, unit):
    if not unit:
        return _number(value), ""
    if unit.lower() in ("byte", "bytes") or re.fullmatch(_UNIT, unit):
        return _number(value, unit), "byte"
    return _number(value), unit.removesuffix("s")


def _arithmetic(row, warn):
    """The draft, not a controller fixture, supplies the equation and units."""
    for field in ("rationale", "impact"):
        text = _text(row.get(field))
        for same in _EXACT.finditer(text):
            head = re.split(r"[。；;\n]|\.\s+", text[:same.start()])[-1]
            if (re.search(r"[+*/%=&^|<>-]\s*$", head) or
                    re.search(r"(?:\b(?:if|not|never|example of|claim|discard|reject|approximate|rounded)\b"
                              r"|假设|并非|错误示例|转述|原意见|声称|不能|不是|取整|舍入)", head, re.I)):
                continue
            a, u, op, b, v, c, w = same.groups()
            left, m = _scale(a, u)
            right, n = _scale(b, v)
            stated, unit = _scale(c, w)
            if op in ("*", "×", "times"):
                if m and n:
                    continue
                expected = left * right
                dimension = m or n
            else:
                if m != n:
                    continue
                expected = left + right if op in ("+", "plus") else left - right
                dimension = m
            if bool(dimension) != bool(unit):
                continue
            if dimension != unit:
                warn(field, "unit_chain", "同一式子中的量纲不同，请核对位、字节、数量和换算关系。")
            elif expected != stated:
                warn(field, "arithmetic_chain", "核对这条等式的操作数、运算方向、单位与结果。若有截断或类型转换，请写清转换位置。")



_DECISION = re.compile(
    rf"(?<![\w.+*/!<>-])({_NAME}|{_NUM})\s*"
    rf"(<=|>=|==|!=|≤|≥|<|>)\s*({_NAME}|{_NUM})(?![.>\w])"
    r"\s*(?:\))?\s*(?:is|was|evaluates?\s+to|为|结果为)\s*"
    r"(true\b|false\b|真|假)(?=\s*[,.;，。；)]|\s+and\s+|\s*$)", re.I)


def _truth(row, warn):
    """Evaluate only comparisons stated in full by the author.

    No C expression evaluator, solution-generation or environment substitution.
    Reject ambiguous numeric forms rather than assuming a dimension or a cast.
    """
    for field in ("rationale", "impact"):
        text = _text(row.get(field))
        for comparison in _DECISION.finditer(text):
            a, op, b, result = comparison.groups()
            if not all(re.fullmatch(_NUM, v) for v in (a, b)):
                continue
            before = re.split(r"[,;。；，\n]|\.\s+", text[:comparison.start()])[-1]
            if re.search(r"(?:!|[-+/*^%&|<=>]|(?:\bif|\bnot|\bclaim|\balleged|误称|假设|不满足|并非|若|否定)\b)"
                         r"\s*[\s(]*$", before, re.I):
                continue
            left, right = _number(a), _number(b)
            truth = {"==": left == right, "!=": left != right,
                     "<": left < right, ">": left > right, "<=": left <= right,
                     ">=": left >= right, "≤": left <= right, "≥": left >= right}[op]
            if truth != (result.lower() in ("true", "真")):
                warn(field, "numeric_predicate",
                     "具体比较式的真假与所述分支不一致。核对比较方向、边界、否定范围及输入类型。")


def _initial(row, groups, warn):
    _truth(row,warn)
    _arithmetic(row, warn)
    trigger, anchor, reason, impact = (_text(row.get(key)) for key in
                                         ("trigger_condition", "code_anchor", "rationale", "impact"))
    bindings = {}
    for name, value, unit in _BIND.findall(trigger):
        bindings.setdefault(name, set()).add(_number(value, unit))
    if bindings and not _SCOPE.search(trigger):
        for name, values in bindings.items():
            if len(values) > 1:
                warn("trigger_condition", "multiple_inputs",
                     f"{name} 出现不同数值，核对是否把多个输入、状态或计算结果写成同一触发条件。")
        _profile_values(groups, trigger, bindings, warn)

    operands = _MUL.findall(anchor)
    _addresses(trigger, reason + "\n" + impact, bindings, warn)
    if len(operands) != 1 or re.match(r"\s*(?:struct|union|const|volatile|void|int|char|long|unsigned)\b[^=]*\*", anchor):
        return
    left, right = operands[0]
    for name in (left, right):
        if name not in bindings and not name.isupper() and bindings:
            warn("trigger_condition", "local_operand",
                 f"未识别到乘法操作数 {name} 的独立数值，核对其与样例、调用方实参及取值范围的关系。")
        if name in bindings:
            for clause in re.split(r"[。；;]|\.\s+", impact):
                if _SCOPE.search(clause):
                    continue
                for m in _BIND.finditer(clause):
                    if (m[1] == name and _number(m[2], m[3]) not in bindings[name]
                            and re.search(r"(?:\bfor|\bwith|\bat|当|输入)\s*$", clause[:m.start()], re.I)):
                        warn("impact", "example_input",
                             f"消费端示例与触发条件对 {name} 的赋值不同，请核对是否为同一次操作。")
    fixed = {key: next(iter(values)) for key, values in bindings.items() if len(values) == 1}
    if left in fixed and right in fixed:
        product = fixed[left] * fixed[right]
        formula = re.escape(left) + r"\s*\*\s*" + re.escape(right)
        result = rf"(?<![\w.>+*/-]){formula}\s*=\s*({_NUM})(?:\s*({_UNIT}))?{_END}"
        for field, text in (("rationale", reason), ("impact", impact)):
            for sentence in re.split(r"[。；;]|\.\s+", text):
                if _SCOPE.search(sentence):
                    continue
                for match in re.finditer(result, sentence):
                    if re.search(r"[+\-*/%]\s*$", sentence[:match.start()]):
                        continue
                    if _number(*match.groups()) != product:
                        warn(field, "product_scope", "乘积与触发条件中的两个赋值不一致，核对单位、位宽、配置和运算顺序。")


_LOCATION = re.compile(r"revisions/(v[12])/([^:\r\n]{1,480}):L?(\d{1,8})(?:-L?(\d{1,8}))?")
_VERSION = re.compile(r"(?<![a-zA-Z_0-9/\\.>])v([12])(?:-[\da-fA-F]{8,64})?(?![a-zA-Z_0-9])", re.I)
# Only literal, syntactically simple returns. No guessing about arbitrary expressions.
_VALUE = rf"(?:-?[A-Z_][A-Z_0-9]{{0,79}}(?:\(\s*-?{_ID}\s*\))?|{_NUM}|true|false)"
_RETURN = re.compile(rf"\breturn\s+({_VALUE})\s*;")
_REPORTED = re.compile(rf"(?:\breturns?\b|返回(?:值为|了)?)\s*[\x60:：]*\s*({_VALUE})"
                       r"(?![a-zA-Z_0-9(]|\s*[+*/?|&<>])")
_GUARD = re.compile(r"\bif\s*\(((?:[^(){};]|\([^(){};]*\))*)\)\s*\{?\s*$")
_SKIP = re.compile(r"\b(?:not|never|without|no longer|claim|alleged|would|instead of|rather than)\b"
                   r"|不再|并非|不会|未返回|没有|原意见|声称|断言|误称", re.I)


def _compact(text):
    return re.sub(r"\s+", "", text)


def _clean(source):
    # Keep line numbers while ignoring comments and quoted lookalikes in C files.
    return re.sub(r"""//[^\n]*|/\*.*?(?:\*/|\Z)|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'""",
                  lambda m: " " + "\n" * m[0].count("\n"), source, flags=re.S).splitlines()


def _sites(lines, first, last):
    """(line, literal, directly enclosing simple predicate) in one small window."""
    rows = []
    for n in range(max(first - 1, 0), min(last, len(lines))):
        for m in _RETURN.finditer(lines[n]):
            before = "\n".join(lines[max(0, n - 5):n] + [lines[n][:m.start()]])
            guard = _GUARD.search(before[-700:])
            rows.append((n + 1, _compact(m[1]), _compact(guard[1]) if guard else ""))
    return rows


# Work from the existing citation and its own revision, never from a proposed replacement.
_SIGNATURE = re.compile(rf"^[ \t]*(?:{_ID}[\s*]+){{1,6}}({_ID})\s*\(([^;{{}}]{{0,512}})\)\s*\{{", re.M)
_ACTION = re.compile(r"\b(?:returns?|calls?|writes?|reads?|checks?|rejects?|invokes?|executes?)\b"
                     r"|调用|执行|检查|校验|返回|拒绝|读写|写入|抛出", re.I)
_ABSOLUTE = re.compile(r"\b(?:always|unconditionally|on every path|without exception|never)\b"
                       r"|无条件|一律|总是|始终|从不|直接调用|必然(?:执行|返回|调用)", re.I)
_ABSENT = re.compile(r"\b(?:without\s+(?:an? |any )?(?:check|validat|test|guard|acquir)|"
                     r"(?:does not|doesn't|do not|no)\s+(?:check|validat|test|guard|call|lock))"
                     r"|(?:未|没有|不|无)(?:做|作|进行|显式|任何|事先){0,3}(?:检查|校验|验证|判断|加锁|调用|判空)", re.I)
_LIMITED = re.compile(r"\b(?:if|when|once|after|unless|otherwise|on (?:success|failure)|provided)\b"
                      r"|若|当|时|后|满足|成功|失败|否则|分支|条件下", re.I)
_BEHAVIOR = re.compile(r"\b(?:return|goto|throw|break|continue)\b|\+\+|--|(?<![<>=!])=(?!=)")
_VAGUE = re.compile(r"\b(?:returns?|reports?)\s+(?:an? |the )?(?:error|failure|status|value|result)\b"
                    r"|返回(?:了)?(?:错误|失败|状态|结果|某个值)|仅?处理(?:了)?(?:错误|失败)", re.I)
_UNCERTAIN = re.compile(r"\b(?:claim(?:s|ed)?|alleged|would|whether|disputed|not always|"
                        r"cannot (?:prove|establish|confirm)|does not (?:prove|show|establish))\b"
                        r"|原意见|声称|断言|误称|无法(?:判断|确认|证明)|不能证明|是否|并非总是", re.I)
_OPEN_IF = re.compile(r"\bif\s*\((?:[^(){};]|\([^(){};]*\))*\)\s*\{[^{}]*\Z")
_PREDICATE = re.compile(r"\bif\s*\(((?:[^(){};]|\([^(){};]*\))*)\)")


def _functions(lines):
    """Index complete, simple, brace-balanced C functions. Skip ambiguous structure."""
    text = "\n".join(lines)
    starts = [0] + [m.end() for m in re.finditer("\n", text)]
    heads = {m.end() - 1: m for m in _SIGNATURE.finditer(text)}
    result = []
    depth = 0
    for token in re.finditer(r"[{}]", text):
        if token[0] == "{":
            if depth == 0:
                head = heads.get(token.start())
            depth += 1
        else:
            depth -= 1
            if depth < 0:
                return []
            if depth == 0 and head:
                result.append((head[1], bisect_right(starts, head.start()),
                               bisect_right(starts, head.end() - 1),
                               bisect_right(starts, token.start()), head[2]))
                if len(result) > 512:
                    return []
    return [] if depth else result


def _revision_text(reason, version):
    parts = _VERSION.split(reason)
    if len(parts) == 1:
        return reason if version == "v2" else ""
    chunks = []
    for i in range(1, len(parts), 2):
        if parts[i] == version[1]:
            prefix = re.split(r"[。；;\n]|\.\s+", parts[i-1])[-1]
            chunks.append((prefix if _UNCERTAIN.search(prefix) else "") + parts[i+1])
    return "。".join(chunks)


def _declarations(window):
    # Exclude initialized locals, calls, member registrations and control statements.
    flat = re.sub(r"\s+", " ", window).strip()
    if not flat or _BEHAVIOR.search(flat) or re.search(r"\b(?:if|switch|while|for)\b", flat):
        return False
    declaration = rf"(?:{_ID}[ *]+){{1,6}}{_ID}(?:\s*\([^;{{}}]*\))?"
    return bool(re.fullmatch(rf"(?:{declaration}\s*[;{{]\s*)+|{declaration}", flat))


def _calls(body, name):
    return re.search(rf"\b{re.escape(name)}\s*\(", body) is not None


def _proof_scope(lines, functions, first, last, window, note, field, version, warn):
    """One high-confidence proof gap per citation. No suggested ranges or answers."""
    if not note:
        return
    owners = [fn for fn in functions if fn[1] <= last and first <= fn[3]]
    words = set(re.findall(_ID, note))
    named = [fn for fn in owners if fn[0] in words]
    if len(owners) == 1 and not named:
        subject = re.search(rf"({_ID})\s*\(\s*\)\s*(?:\b(?:returns?|calls?)\b|返回|调用)", note)
        if subject and not _UNCERTAIN.search(note) and not _calls(window, subject[1]):
            target = [fn for fn in functions if fn[0] == subject[1]]
            if len(target) == 1 and target[0][3] - target[0][2] <= 128:
                body = "\n".join(lines[target[0][2]-1:target[0][3]])
                if not _calls(body, owners[0][0]):
                    warn(field, "side_function", f"{version} 引文所在函数与所述主体不同。核对调用关系和结果归属。")
                    return
    if len(owners) > 1 and named:
        for fn in owners:
            if fn in named:
                continue
            section = "\n".join(lines[max(first, fn[1])-1:min(last, fn[3])])
            if _BEHAVIOR.search(section) and not any(
                    _calls("\n".join(lines[max(first, main[2])-1:min(last, main[3])]), fn[0])
                    or _calls(section, main[0]) for main in named):
                warn(field, "side_function", f"{version} 引文跨入未说明关联的函数。核对主张归属，分开旁证。")
                return
    if _ACTION.search(note) and _declarations(window):
        warn(field, "declaration_only", f"{version} 引文仅见声明或函数头。核对实际执行的分支和结果。")
        return

    for name, start, opening, end, params in named or owners:
        if end - start > 512 or opening > last:
            continue
        excerpt = "\n".join(lines[max(first, opening)-1:min(last, end)])
        if not _BEHAVIOR.search(excerpt) and not re.search(rf"\b{_ID}\s*\(", excerpt):
            continue
        local = set(re.findall(_ID, params + "\n" + excerpt))
        before = "\n".join(lines[opening-1:first-1]).partition("{")[2] if first > opening else ""
        predicates = {_compact(s) for s in _PREDICATE.findall(before)}
        omitted = predicates.difference(_compact(s) for s in _PREDICATE.findall(excerpt))
        for sentence in re.split(r"[。；;\n]|\.\s+", note):
            tokens = set(re.findall(_ID, sentence))
            if name not in tokens and not (local & tokens - {"if", "return", "int", "void", "else"}):
                continue
            if _UNCERTAIN.search(sentence):
                continue
            if (_ACTION.search(sentence) and any(_compact(s) in omitted for s in _PREDICATE.findall(sentence))):
                warn(field, "proof_guard", f"{version} 所述条件出现在引文之前。核对它与结果之间的路径。")
                return
            blanket = _ABSOLUTE.search(sentence)
            missing = _ABSENT.search(sentence)
            if not blanket and not missing:
                continue
            # A local assertion about a particular outcome need not cover the entry.
            if blanket and not missing:
                # A test in a later clause may concern the result, not the call.
                tail = re.split(r"[,，]|\b(?:then|and|but)\b", sentence[blanket.end():], 1)[0]
                if _LIMITED.search(sentence[:blanket.start()]) or _LIMITED.search(tail):
                    continue
            if missing and _LIMITED.search(sentence[:missing.start()]):
                args = set(re.findall(_ID, params)) - {"void", "int", "long", "unsigned", "struct"}
                if not args.intersection(re.findall(_ID, sentence[missing.end():])):
                    continue
            if first > start:
                if re.search(r"\b(?:if|switch)\s*\(", before) and re.search(
                        r"\b(?:return|goto|throw)\b", before):
                    warn(field, "proof_guard", f"{version} 引文前还有条件退出。核对该路径是否限制所述行为。")
                elif last - start >= 25:
                    warn(field, "proof_span", f"{version} 入口与所引动作相距较远。限长内保留决定分支，另说明前置依据。")
                else:
                    warn(field, "proof_entry", f"{version} 引文未覆盖入口。核对从入口到动作之间是否有前置检查或例外。")
                return
            if (blanket and re.search(r"\bnever\b|从不", sentence, re.I)
                    and _BEHAVIOR.search("\n".join(lines[last:end]))):
                warn(field, "proof_tail", f"{version} 引文后仍有执行路径。核对否定主张是否覆盖其余分支。")
                return

    simple = {m[1] for m in _RETURN.finditer(window)}
    if (0 < len(simple) <= 16 and _VAGUE.search(note) and not _REPORTED.search(note) and not _UNCERTAIN.search(note)
            and not any(re.search(rf"(?<![a-zA-Z_0-9]){re.escape(value)}(?![a-zA-Z_0-9])", note)
                        for value in simple)):
        warn("rationale", "concrete_result", f"{version} 仅概述了结果。核对各条件下具体返回或可见动作。")


def _citation(files, row, version, warn):
    field = "evidence_location" if version == "v2" else "v1_evidence_location"
    match = _LOCATION.fullmatch(_text(row.get(field)).strip())
    if not match or match[1] != version:
        warn(field, "citation_version", "核对该证据位置的版本目录、文件和行号是否与所述版本一致。")
        return None
    first, last = int(match[3]), int(match[4] or match[3])
    if first < 1 or last < first or last - first >= 25:
        warn(field, "citation_span", "核对行号顺序及题面跨度上限，保留完整的决定条件、动作与结果。")
        return None
    relative = f"fixture/revisions/{version}/{match[2]}"
    source = files.read(relative)
    if source is None:
        warn(field, "citation_unread", "本次自检未能安全读取引用，请回查已提供的原文、路径和行号。")
        return None
    is_c = relative.endswith((".c", ".h", ".cc", ".cpp", ".hpp"))
    if relative not in files.sources:
        files.sources[relative] = _clean(source) if is_c else source.splitlines()
    lines = files.sources[relative]
    if any(len(line) > 4096 for line in lines[max(0, first-12):last+6]):
        return None
    if last > len(lines) or not re.search(r"\w", "\n".join(lines[first - 1:last])):
        warn(field, "citation_span", "引文越界或没有可辨认的实质内容，请回查原始行号。")
        return None
    if not is_c:
        return None
    window = "\n".join(lines[first - 1:last])
    prev = "\n".join(lines[max(0, first - 6):first - 1]).strip()
    if relative not in files.functions:
        files.functions[relative] = _functions(lines)
    functions = files.functions[relative]
    note = _revision_text(_text(row.get("rationale")), version)
    if _OPEN_IF.search("\n".join(lines[max(0, first - 26):first - 1])[-4096:]) and _ACTION.search(note):
        warn(field, "proof_guard", f"{version} 引文从分支内部开始。核对控制该动作的条件是否有依据。")
    elif (_GUARD.search(prev[-700:]) or _GUARD.search(window[-700:])
            or window.count("(") != window.count(")")
            or re.search(r"(?:&&|\|\||[=+?])\s*$", window)):
        warn(field, "citation_boundary", "引用边界可能截断条件、表达式或受控动作，请从首行到末行独立重读。")
    else:
        _proof_scope(lines, functions, first, last, window, note, field, version, warn)
    nearby = _sites(lines, first - 6, last + 6)
    bounds = [(a, b) for _, a, _, b, _ in functions if first <= b and a <= last]
    if bounds:
        nearby = [s for s in nearby if any(a <= s[0] <= b for a, b in bounds)]
    sites = [site for site in nearby if first <= site[0] <= last]
    subjects = {name for name, start, _, end, _ in functions if start <= last and first <= end}
    return field, match[2], sites, nearby, subjects, first, last


def _assertions(reason):
    """Bind positive literal claims within a sentence, never across a version switch."""
    for sentence in re.split(r"[。；;\n]|\.\s+", reason):
        marks = list(_VERSION.finditer(sentence))
        for i, mark in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(sentence)
            clause = sentence[mark.end():end]
            if _SKIP.search(sentence[max(0, mark.start()-18):mark.start()]):
                continue
            for result in _REPORTED.finditer(clause):
                if not _SKIP.search(clause[:result.start() + 2]):
                    yield "v" + mark[1], _compact(result[1]), clause


_REPORTED_CALL = re.compile(
    rf"(?:(?<![a-zA-Z0-9_])(?:calls?|invokes?|executes?|issues?)\b|执行|调用|发起)"
    rf"\s*[\x60:：]*\s*({_ID})\s*\(", re.I)
_NOT_ACTION = re.compile(
    r"\b(?:no|cannot|could|if|might|would|should|fails? to|never|does not|without|not|instead of|"
    r"would have|whether|neither|unless|no longer)\b|(?:未|不|并未|并非|不能|应|已移除|删除|取消|去掉|若|假如|不再|没有)"
    r"(?:再|直接|间接|继续|显式|需要|实际|始终|旧的|原来|执行|发生|会|该|可能|这次){0,4}\s*$", re.I)


def _claimed_calls(reason):
    """Look at positive claims only, and do not move a verb across a version switch."""
    for sentence in re.split(r"[。；;\n]|\.\s+", reason):
        marks = list(_VERSION.finditer(sentence))
        for i, mark in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(sentence)
            clause = sentence[mark.end():end]
            if _UNCERTAIN.search(sentence[:mark.start()] + clause):
                continue
            for m in _REPORTED_CALL.finditer(clause):
                prefix = re.split("[，,]", clause[:m.start()])[-1]
                if _NOT_ACTION.search(prefix):
                    continue
                subject = re.search(rf"(?<![a-zA-Z_0-9])({_ID})\s*\([^();]*\)", clause[:m.start()])
                if subject and subject[1] not in ("if", "for", "switch", "while"):
                    yield "v" + mark[1], subject[1], m[1]


def _check_calls(reason, citations, files, warn):
    """Use only the two already cited files and the functions named in the draft."""
    def scope(version, caller, action):
        entry = citations.get(version)
        if not entry or caller not in entry[4] or caller == action:
            return None
        relative = f"fixture/revisions/{version}/{entry[1]}"
        owners = [fn for fn in files.functions.get(relative, ()) if fn[0] == caller]
        if len(owners) != 1:
            return None
        _, _, opening, end, _ = owners[0]
        if end - opening > 192:
            return None
        lines = files.sources[relative]
        body = "\n".join(lines[opening-1:end]).partition("{")[2]
        if re.search(r"^\s*#\s*(?:if|else|endif|define)", body, re.M):
            return None
        field, first, last = entry[0], entry[5], entry[6]
        window = "\n".join(lines[max(first, opening)-1:min(last, end)])
        return field, _calls(body, action), _calls(window, action)

    for version, caller, action in _claimed_calls(reason):
        seen = scope(version, caller, action)
        if not seen:
            continue
        field, exists, covered = seen
        if exists and not covered:
            warn(field, "action_outside", f"{version} 所述直接调用只在主引用以外出现，核对控制分支和操作范围。")
        elif not exists:
            opposite = "v1" if version == "v2" else "v2"
            other = scope(opposite, caller, action)
            if other and other[1] and citations[version][1] == citations[opposite][1]:
                warn("rationale", "version_action",
                     f"核对 {version} 的调用关系与对应版本。请区分实际执行、已经移除的路径和间接行为。")



_AFFIRMED = re.compile(
    rf"(?<![\w.>])({_ID})\s*\([^;()]*\)(?:\s+(?:then|also|directly|subsequently))?"
    rf"\s*(?:\bcalls?|\bexecutes?|调用|执行)\s+({_ID})\s*\(", re.I)


def _check_branch_proof(files, citations, reason, warn):
    """A named positive operation should carry its local control predicate.

    Examine one simple C if or early exit within the function selected by the
    draft. No replacement statement, line or value is returned.
    """
    for version, info in citations.items():
        if not info:
            continue
        field, name, _, _, subjects, first, last = info
        if len(subjects) != 1:
            continue
        relative = f"fixture/revisions/{version}/{name}"
        lines = files.sources[relative]
        owners = [fn for fn in files.functions.get(relative, ()) if fn[0] in subjects]
        if len(owners) != 1:
            continue
        owner, start, opening, end, parameters = owners[0]
        if end - start > 192 or not (opening < first <= end):
            continue
        before = "\n".join(lines[opening-1:first-1]).partition("{")[2]
        excerpt = "\n".join(lines[first-1:min(last, end)])
        if not before or re.search(r"^\s*#", before + "\n" + excerpt, re.M):
            continue
        if _PREDICATE.search(excerpt) or not re.search(r"\b(?:return|goto)\b", before):
            continue
        # Claims about a named call or return can depend on a check preceding
        # the excerpt even when the sentence does not use 'always'.
        for sentence in re.split(r"[。；;\n]|\.\s+", _revision_text(reason, version)):
            if _UNCERTAIN.search(sentence) or _SKIP.search(sentence):
                continue
            pair = _AFFIRMED.search(sentence)
            named_call = pair and pair[1] == owner and _calls(excerpt, pair[2])
            returns = _REPORTED.search(sentence)
            named_return = (returns and owner in re.findall(_ID, sentence) and
                            any(_compact(m[1]) == _compact(returns[1]) for m in _RETURN.finditer(excerpt)))
            if not (named_call or named_return):
                continue
            # Require a predicate tied to a named function input and a
            # leading early exit. A declaration alone is not such a guard.
            args = set(re.findall(_ID, parameters)) - {"const", "unsigned", "int", "void", "struct"}
            tests = list(_PREDICATE.finditer(before))
            if not tests or not args.intersection(re.findall(_ID, tests[-1][1])):
                continue
            if not re.search(r"\b(?:return|goto)\b", before[tests[-1].end():]):
                continue
            if _LIMITED.search(sentence) and not _ABSOLUTE.search(sentence):
                continue
            warn(field, "earlier_exit",
                 f"{version} 主引用之前存在与参数有关的提前退出。核对本句是否说明了执行所需的条件。")
            break


# Stay within the supplied claim and the exact revision file already
# named in the draft. Never search for a replacement location.
def _check_subject(files, claim, citations, reason, warn, decision=None):
    try:
        packet = json.loads(files.read("fixture/existing_findings.json") or "{}")
    except (ValueError, RecursionError):
        return
    if not isinstance(packet, dict) or not isinstance(packet.get("claims"), list):
        return
    records = [r for r in packet["claims"][:64] if isinstance(r, dict) and r.get("claim_id") == claim]
    if len(records) != 1:
        return
    wording = _text(records[0].get("statement"))
    # Continuity is a factual assertion. A current-version label and a
    # historical record may describe different scopes. Do not pick the flag
    # or manufacture an earlier citation on behalf of the reviewer.
    previous = _text(records[0].get("prior_version"))
    assigned = _text((decision or {}).get("target_version"))
    if (previous and assigned and previous != assigned
            and decision.get("verdict")=="reject"
            and re.search(r"\b(?:still|no longer|remains?|continues?|as before|unchanged)\b|仍然|仍会|依旧|不再|未变",wording,re.I)
            and (not _text(decision.get("v1_evidence_location")).strip()
                 or {m[1] for m in _VERSION.finditer(reason)}!={"1","2"})):
        warn("rationale","continuity_scope",
             "原意见涉及行为是否延续。请分别核对两版的实现、结果与证据位置，区分主张指向的版本和记录该意见的时间，再独立判断是否失效。")

    names = set(re.findall(rf"(?<![\w.>])({_ID})\s*\(", wording, re.ASCII))
    names.difference_update({"if", "for", "while", "sizeof", "return", "switch"})
    for version, current in citations.items():
        if not current:
            continue
        field, path, _, _, subjects, first, last = current
        relative = f"fixture/revisions/{version}/{path}"
        functions = files.functions.get(relative, ())
        identified = [fn for fn in functions if fn[0] in names]
        if len(identified) != 1:
            continue
        name, start, brace, end, args = identified[0]
        if end - start > 128 or not re.search(rf"(?<!\w){re.escape(name)}(?!\w)", reason, re.ASCII):
            continue
        if name not in subjects:
            warn(field, "subject_scope",
                 f"{version} 意见明确提到的函数不在主引用内。请区分调用位置和决定结果的实现，核实所选位置能否直接证明结论。")
            continue
        if end - start >= 25 or first <= start and end <= last:
            continue
        lines = files.sources[relative]
        body = "\n".join(lines[brace-1:end]).partition("{")[2]
        if re.search(r"^\s*#", body, re.M) or len(body) > 12000:
            continue
        note = _revision_text(reason, version)
        omitted_lines = [s for number, s in enumerate(lines[brace-1:end], brace)
                         if not first <= number <= last]
        omitted = "\n".join(omitted_lines)
        if not omitted:
            continue
        if not re.search(r"\b(?:if|else|switch|return|goto|break|continue)\b|(?:(?:\+\+|--)|(?<![=><!])=(?!=))", omitted):
            continue
        if (_ABSENT.search(note) or _ABSOLUTE.search(note)
                or re.search(r"\b(?:all|every|each) (?:other )?(?:path|branch|case|failure|input|error)s?\b|"
                             r"\b(?:otherwise|both branches|no longer|only returns?|same result)\b|"
                             r"任意输入|所有分支|均返回|否则|两条路径|不再调用|不再执行", note, re.I)):
            warn(field, "short_body_gap",
                 f"{version} 主引用没有覆盖所述短函数中的部分控制或结果。请核实这些行与当前结论是否有关，勿扩大到无关函数。")



# Compare only complete local functions already referenced in the respondent's
# draft. These reminders cannot validate the conclusion or extend a citation.
_VALUE_FROM_CALL = re.compile(
    rf"^\s*(?:{_ID}[\s*]+){{0,4}}({_ID})\s*=\s*({_ID})\s*\([^;]*\)\s*;\s*$")
_NAMED_CALL = re.compile(rf"(?<![.>\w])({_ID})\s*\(")
_CONTROL_WORDS = {"if", "for", "while", "sizeof", "switch", "return", "do", "typeof"}


def _cited_bodies(citations, files):
    for version, region in citations.items():
        if not region:
            continue
        field, path, _, _, subjects, first, last = region
        full = f"fixture/revisions/{version}/{path}"
        possible = [fn for fn in files.functions.get(full, ()) if fn[0] in subjects]
        if len(possible) != 1:
            continue
        owner, start, opening, end, _ = possible[0]
        lines = files.sources[full]
        if (end - opening > 96 or len(lines) < end or opening >= end
                or len(lines[opening-1].partition("{")[2].strip())
                or lines[end-1].strip() != "}"):
            continue
        code = dict(enumerate(lines[opening:end-1], opening + 1))
        if any(len(s)>768 or s.lstrip().startswith("#") for s in code.values()):
            continue
        yield version, (field, owner, first, last, code)


def _guard_span(notes, cites, files, warn, stale):
    bodies = dict(_cited_bodies(cites, files))
    used = {}
    for version, (field, owner, first, last, code) in bodies.items():
        stated = _revision_text(notes,version)
        words = set(re.findall(_ID,stated))
        if owner not in words:
            continue
        called = {m[1] for line in code.values() for m in _NAMED_CALL.finditer(line)}
        used[version] = called - _CONTROL_WORDS
        for pos, statement in code.items():
            trace = _VALUE_FROM_CALL.fullmatch(statement)
            if not trace or trace[2] not in words or trace[2] in _CONTROL_WORDS:
                continue
            name = re.escape(trace[1])
            check = re.compile(rf"^\s*if\s*\(\s*(?:!\s*{name}|{name}\s*==\s*(?:NULL|0))\s*\)\s*\{{?\s*$")
            access = re.compile(rf"\b{name}\s*->\s*({_ID})")
            ahead = [(n,s.strip()) for n,s in code.items() if pos < n <= pos+12 and s.strip()]
            if (len(ahead)<3 or not check.fullmatch(ahead[0][1])
                    or not re.fullmatch(r"return\b[^;]*;",ahead[1][1])):
                continue
            for n, line in ahead[2:]:
                if re.search(rf"\b{name}\s*=(?!=)|\b(?:if|switch|goto|while|for|else)\b",line):
                    break
                deref = access.search(line)
                if deref:
                    if ((deref[1] in words or re.search(r"\bdereferenc\w*|解引用|访问成员",stated,re.I))
                            and n-pos<25 and (first>pos or last<n)):
                        warn(field, "value_source_range",
                             f"{version} 的说明涉及取值、判空和后续访问。请核对主引用是否能独立证明这些动作及其顺序。")
                    break

    if not stale or set(used)!={"v1","v2"}:
        return
    if bodies["v1"][1] != bodies["v2"][1]:
        return
    # A predicate can disappear because the condition was inlined. Limit
    # action comparisons to standalone calls in the earlier body.
    standalone = {m[1] for text in bodies["v1"][-1].values()
                  if (m:=re.fullmatch(rf"\s*({_ID})\s*\([^;]*\)\s*;\s*",text))}
    old_only = (used["v1"]-used["v2"]) & standalone
    new_text = _revision_text(notes,"v2")
    referenced = old_only & set(re.findall(_ID,_revision_text(notes,"v1")))
    # Naming both operands of a one-for-one replacement is already a
    # complete contrast. Do not demand the old name again on the new side.
    new_only = used["v2"] - used["v1"]
    if len(old_only)==len(new_only)==1 and new_only <= set(re.findall(_ID,new_text)):
        return
    if (referenced and not referenced.intersection(re.findall(_ID,new_text))
            and not re.search(r"\b(?:remov(?:e[ds]?|ing)|replac(?:e[ds]?|ing)|delet(?:e[ds]?|ing)|drops?|dropped|without|no longer|no such|absent|instead|omits?)\b"
                              r"|去掉|删除|移除|不再|未调用|省略|没有",new_text,re.I)):
        warn("rationale", "contrast_action",
             "请核对旧版的一处调用在当前路径上是否仍会发生，并确认理由已说明它对原意见的影响。")


def _claim_limits(row, warn):
    for field in ("rationale","impact"):
        value = _text(row.get(field))
        for sentence in re.split(r"[。；;\n]|\.\s+", value):
            if (re.search(r"\b(?:restor\w*|add(?:ing)?|reinstat\w*|re-?add\w*)\s+(?:only\s+)?[<\x22][\w./+-]+[>\x22]"
                          r"|(?:恢复|加回|重新包含)\s*[<\x22][\w./+-]+[>\x22]", sentence, re.I)
                    and re.search(r"\b(?:can|will|would|does)\s+(?:not\s+|never\s+)?(?:still\s+)?"
                                  r"(?:supply|provide|define|expose|contain|export|introduce)\b|(?:就|一定|仍)(?:不)?会(?:提供|定义|导出)",
                                  sentence,re.I)
                    and not re.search(r"\b(?:unless|if|assuming|provided that|contract|guarantee)\b|假设|前提|条件|保证",sentence,re.I)):
                warn(field,"provider_assumption",
                     "请区分接口保证和某个头文件实际提供的声明。核对是否有该依赖及传递包含的证据，避免把未提供的环境当成已验证结果。")
                break


def _summary_order(draft, row, files, warn):
    """Do not read beyond previously cited, digest-bound input summaries."""
    reason=_text(row.get("rationale"))
    if not reason or not isinstance(draft.get("session_receipt"),dict):
        return
    receipt=draft["session_receipt"]
    records=receipt.get("read_v2_files_sha256")
    if not isinstance(records,dict) or len(records)>128:
        return
    scope=_revision_text(reason,"v2")
    if not re.search(r"\b(?:trace|table|report|observations?|summary|log|recorded|records?)\b|记录|摘要|表中|观测|日志|轨迹",scope,re.I):
        return
    ordinal=r"(?:(?:event|input|sample)\s*#?\s*([1-9][0-9]{0,5})|([1-9][0-9]{0,5})(?:st|nd|rd|th)\s+(?:input|event|sample)|第\s*([1-9][0-9]{0,5})\s*(?:次|个)(?:输入|事件|样本))"
    actions=r"(?:adds?|contributes?|introduces?|is|was|supplies|appends?|inserts?|新增|输入|添加|加入|为|是)"
    possible=[]
    for fragment in re.split(r"[\n。；;]|\.\s+",scope):
        if re.search(r"\b(?:if|unknown|assuming|suppose|possibly|whether|might|could|cannot|not|may|example|hypothetical|possible)\b|无法|不能|未证实|不确定|若|假设|例如|可能|是否",fragment,re.I):
            continue
        for mention in re.finditer(ordinal+rf"\s*{actions}\s*(?:a |an )?([a-zA-Z_]\w{{0,31}})\b",fragment,re.I):
            possible.append((int(next(x for x in mention.group(1,2,3) if x)),mention[4].casefold()))
    if not possible:
        return
    import hashlib
    for name,proof in records.items():
        if (not isinstance(name,str) or not re.fullmatch(r"(?:[\w-]{1,64}/){0,5}[\w.-]{1,96}\.json",name)
                or not isinstance(proof,str) or not re.fullmatch(r"[a-f0-9]{64}",proof)):
            continue
        document=files.read("fixture/revisions/v2/"+name)
        if not document or hashlib.sha256(document.encode("utf8")).hexdigest()!=proof:
            continue
        try:
            data=json.loads(document)
        except (ValueError,RecursionError):
            continue
        if not isinstance(data,dict) or not isinstance(data.get("cases"),list):
            continue
        ordering={"events","ordered_events","sequence","inputs","history","items","event_order","shared_prefix","same_run","last_event"}
        if any(data.get(k) for k in ordering):
            continue
        for trial in data["cases"][:128]:
            if not isinstance(trial,dict) or any(trial.get(k)for k in ordering):
                continue
            n=trial.get("events_sent")
            aggregate=trial.get("input_summary")
            if type(n)is not int or n<=1 or not isinstance(aggregate,dict) or any(aggregate.get(k) for k in ordering):
                continue
            labels={k.casefold():v for k,v in aggregate.items() if type(v)is int and v>=0}
            if sum(labels.values())!=n or sum(v>0 for v in labels.values())<2:
                continue
            if any(ordinal==n and label in labels for ordinal,label in possible):
                warn("rationale","aggregate_order",
                     "独立用例的汇总数不一定说明最后一次输入。请核实是否有逐项记录或共用前缀，区分移除的旧值和新加入的值。")
                return


def _secondary_effect(row, warn):
    anchor = _text(row.get("code_anchor")).strip()
    if not re.fullmatch(r'#\s*include\s*[<"][^>"\n]+[>"]', anchor):
        return
    impact = _text(row.get("impact"))
    if re.search(r"\b(?:indirect|transitive|previously supplied|used to supply|"
                 r"(?:restoring|reintroducing)\b[^.。;\n]{0,80}\bwould|would become undefined)\b|"
                 r"间接(?:包含|依赖|可见)|恢复[^。；\n]{0,50}才会|曾经提供", impact, re.I):
        warn("impact", "consumer_dependency",
             "请核实修改后的实际使用者是否仍依赖该定义，分清当前可见的独立后果和假设未来修改才会发生的影响。")


def _recheck(row, files, warn, claim=None):
    reason = _text(row.get("rationale"))
    stale = row.get("invalidated_by_version_change") is True
    versions = ["v2"]
    if stale or row.get("v1_evidence_location"):
        versions.append("v1")
    citations = {v: _citation(files, row, v, warn) for v in versions}
    _check_calls(reason, citations, files, warn)
    _check_subject(files, claim, citations, reason, warn, row)
    _check_branch_proof(files, citations, reason, warn)
    _guard_span(reason, citations, files, warn, stale)
    if stale and {m[1] for m in _VERSION.finditer(reason)} != {"1", "2"}:
        warn("rationale", "version_scope", "版本变更的两侧缺少明确归属，请分别复核各版的对象、条件和结果。")
    for version, result, clause in _assertions(reason):
        current = citations.get(version)
        if not current:
            continue
        field, name, sites, nearby, subjects, _, _ = current
        subject = re.search(rf"({_ID})\s*\([^();]*\)\s*(?:\breturns?\b|返回)", clause)
        if subject and subjects and subject[1] not in subjects and subject[1] != "if":
            continue
        other = citations.get("v1" if version == "v2" else "v2")
        literals = {value for _, value, _ in sites}
        if (stale and any(value == result and guard for _, value, guard in sites)
                and re.fullmatch(rf"\s*[:：,，]?\s*(?:{_ID}(?:\(\))?\s*)?{_REPORTED.pattern}\s*[,，。.]?\s*", clause)):
            warn("rationale", "guard_scope",
                 f"{version} 的返回值有分支条件，本句未交代触发路径，核对是否漏掉限制或其他同结果的分支。")
        if result not in literals:
            if (literals or re.search(r"\bif\b|若|条件", clause)) and any(value == result for _, value, _ in nearby):
                warn(field, "return_outside", "所述返回表达式只在引文附近出现，请核对主引用是否漏了该分支或混入另一调用层。")
            elif (literals and other and name == other[1] and (not subjects or not other[4] or subjects & other[4])
                  and any(value == result for _, value, _ in other[2])):
                warn("rationale", "version_return",
                     f"{version} 的一处返回表达式仅见于另一版主引用，核对所属版本、函数及是否在转述旧意见。")
        elif len(literals) > 1:
            # A direct if-expression can be compared without inferring natural-language polarity.
            tests = _PREDICATE.findall(clause)
            if len(tests) == 1 and len(_REPORTED.findall(clause)) == 1 and not re.search(
                    r"false|else|fails|为假|不成立|否则", clause, re.I):
                matched = [n for n, value, guard in sites
                           if guard == _compact(tests[0]) and value != result]
                if len(matched) == 1 and not any(guard == _compact(tests[0]) and value == result
                                                  for _, value, guard in sites):
                    warn("rationale", "branch_result",
                         f"核对 {version} 引文中的条件与同句结果，区分条件极性及调用方返回。")


def inspect(root: Path, phase: str, draft: dict) -> list[dict]:
    """Return advisory prompts only. Existing public preflight remains authoritative for schema."""
    if not isinstance(draft, dict) or phase not in ("W02", "W03"):
        return []
    rows = draft.get("findings" if phase == "W02" else "claim_verdicts")
    files = _PublicFiles(root)
    if phase == "W02" and isinstance(rows, list):
        groups = _parameters(files)
        items = ((f"findings[{i}]", row) for i, row in enumerate(rows[:32]))
    elif phase == "W03" and isinstance(rows, dict):
        items = ((f"claim_verdicts.{key}", row) for key, row in islice(rows.items(), 32)
                 if isinstance(key, str) and re.fullmatch(r"[\w.-]{1,96}", key))
    else:
        return []
    issues = []
    for i, (path, row) in enumerate(items):
        if i >= 32 or len(issues) >= 12:
            break
        if not isinstance(row, dict):
            continue
        codes = set()

        def warn(field, code, message):
            if code not in codes and len(issues) < 12:
                issues.append({"code": code, "path": f"{path}.{field}", "message": message})
                codes.add(code)

        if phase == "W02":
            _initial(row, groups, warn)
            _secondary_effect(row, warn)
            _claim_limits(row, warn)
        else:
            _recheck(row, files, warn, path.split(".", 1)[-1])
            _summary_order(draft, row, files, warn)
    return issues
