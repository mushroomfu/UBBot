# SPDX-License-Identifier: MulanPSL-2.0
"""Check an optional respondent-proposed trial before full submission.

The checker has no tools, source access or grading callbacks. It consumes only
the three public text fields and never suggests values, targets or a diagnosis.
"""
import re

FIELDS = ('target_check', 'expected_if_true', 'expected_if_false')
_PAIR = re.compile(r"\b(?:control|baseline|unmodified|stock)\b|对照|基线|原始组",re.I)
_RUN = re.compile(r"\b(?:run|execute|set|change|issue|replay|measure|compare|read|test|add|install|inject|enable|"
                  r"switch|disable|record|patch|apply|modify|check|verify|call|trace|repeat|reboot|trigger|load|decode)\b"
                  r"|执行|设置|切换|添加|修改|读回|读取|发出|注入|测量|比较|重放|触发|调用|启用|重启|核对|解码",re.I)
_CONTROLLED = re.compile(r"\b(?:intervention|baseline|control|repeat|experimental|trial|before|after|unmodified|change)\b"
                         r"|干预|对照|先后|比较|修改|改变|前后|分组|基线",re.I)
_ERROR = re.compile(r"(?i)(?:\b(?:fail(?:ed|s|ure)?|denied|refus\w*|reject\w*|e?busy)\b|"
                    r"\b(?:exit[s]?|rc|return|ret)\s*(?:status\s*)?(?:=|is|:)?\s*[+-]?[1-9]\d*\b|失败|拒绝|报错|未成功)")
_STATES = (('up','down'),('active','inactive'),('online','offline'),('locked','unlocked'))
def _state(text,state):
    return re.search(r'\b'+state+r'\b',text,re.I) is not None

def review(obj):
    if not isinstance(obj,dict) or set(obj)!=set(FIELDS):
        return ['Check all three public trial fields, without additional keys.']
    if any(not isinstance(obj[k],str) or not obj[k].strip() or len(obj[k])>400 for k in FIELDS):
        return ['Complete each field within its public character limit.']
    action,yes,no=(obj[k]for k in FIELDS)
    messages=[]
    if not _RUN.search(action):
        messages.append('Put the executable operation and its target in the same imperative sentence. Separate earlier observations.')
    if _CONTROLLED.search(action) and not _PAIR.search(action) and not _PAIR.search(yes):
        messages.append('Check the control condition, the single changed factor and the shared stimulus.')
    if re.search(r"\b(?:or|alternatively|either)\b|或者|或是|亦可",no,re.I):
        messages.append('Check for multiple independent explanations. Specify one decisive observation incompatible with the primary claim.')
    if yes.casefold().strip()==no.casefold().strip():
        messages.append('Both predictions are identical. Verify polarity on a single observed quantity.')
    if _ERROR.search(no) and _ERROR.search(yes) and any(
            all(_state(action,t) for t in pair) for pair in _STATES):
        messages.append('If testing whether a state forbids a write, continued failure in another state is inconclusive. '
                        'What would demonstrate successful application while the supposed blocking state is still observed? Check the exact return and readback.')
    tokens=lambda s:set(re.findall(r'\b[A-Za-z_]\w*_\w+\b',s))
    subjects=[tokens(text)for text in (yes,no)]
    if all(subjects) and subjects[0].isdisjoint(subjects[1]):
        messages.append('Check both predictions against the same endpoint or measured variable. The identifiers differ.')
    if re.search(r'\b(?:reset|repair|restore|reissue|inject|bypass)\b|复位|修复|注入|旁路',action,re.I):
        status=r'\b(?:exit|rc|ret)\s*=\s*(?:0|success)\b|\b(?:completed|verified|successful|succeeded)\b|已确认|已成功|生效'
        if re.search(status,yes,re.I)and not re.search(status,no,re.I):
            messages.append('If testing recovery after an intervention, check that it also completed in the negative scenario. A failed setup cannot establish the contrary endpoint.')
    return messages


# Ordered check of two prediction texts. All values are literal model statements.
# Do not turn the absence of a recognized token into a grade or a diagnosis.
_OBSERVATION = re.compile(
    r"(?<![\w.-])(?P<key>[A-Za-z][A-Za-z0-9_.-]{1,51})\s*"
    r"(?:=(?!=)|\b(?:is|reads?|shows?|remains?|stays?|becomes?|returns?)\s+|为|保持)\s*"
    r"(?P<value>0x[0-9a-fA-F]{1,16}|[+-]?\d{1,15}(?:\.\d{1,9})?(?:\s?(?:ms|us|ns|seconds?|s|%))?"
    r"|up|down|success|failure|pass|fail|active|inactive|enabled|disabled|true|false|ok|normal|error)"
    r"(?![\w%]|\.\d)", re.I)
_STATUS_FIELD = re.compile(r"^(?:rc|ret|exit|errno|status|code|t|time|id|obs|result)$",re.I)
_DEVICE_FIELD = re.compile(r"\b(?:device|dev|port|node|interface|iface|host)\s*=\s*([a-zA-Z0-9_:.-]+)",re.I)
_UNITS = re.compile(r'\d\s*(ms|us|ns|seconds?|s|%)$',re.I)


def _measurements(sentence):
    fields={}
    for m in _OBSERVATION.finditer(sentence):
        if re.search(r'(?i)\b(?:not|never|no|neither|without|except)\s*$',sentence[:m.start()]):
            continue
        key=m['key']
        if key.casefold() in ('this','that','the','and','it','which','control','then','baseline','when'):
            continue
        fields.setdefault(key,[])
        if m['value'] not in fields[key]:
            fields[key].append(m['value'])
    return fields


def _quantity_unit(value):
    suffix=_UNITS.search(value)
    if not suffix:return ''
    s=suffix[1].lower()
    return 's' if s.startswith('second') else s


def comparison(proposal):
    """Pair explicit readings only. Keep raw order and ambiguity visible."""
    if not isinstance(proposal,dict) or any(not isinstance(proposal.get(f),str)
            or not 1<=len(proposal[f])<=400 for f in FIELDS):
        return {}
    operation,yes,no=(proposal[f] for f in FIELDS)
    left,right=_measurements(yes),_measurements(no)
    pairs=[];checks=[]
    for key,values in left.items():
        if key not in right:continue
        other=right[key]
        # Multiple readings can be different phases of a legitimate comparison.
        if len(values)!=1 or len(other)!=1:continue
        pairs.append([key,values[0],other[0]])
        u,v=_quantity_unit(values[0]),_quantity_unit(other[0])
        if u and v and u!=v:
            checks.append('Compare the units and sampling windows of the two readings before interpreting the values.')
    # Equal setup counters can be the intended control. Do not flag them
    # as unchanged endpoints when a later state or duration differs.
    durations = re.compile(r'(?<![0-9.])\d+(?:\.\d+)?\s*(?:ns|us|ms|s|seconds?|毫秒|秒)(?![A-Za-z0-9_])',re.I)
    state = re.compile(r'\b(?:up|down|passed?|failed?|active|inactive|enabled|disabled|normal|abnormal)\b'
                       r'|升至|降至|增加|减少|恢复|仍然|失败|成功|正常|异常|超时',re.I)
    secondary = any({m[0].casefold() for m in rx.finditer(yes)} !=
                    {m[0].casefold() for m in rx.finditer(no)} for rx in (durations,state))
    endpoints=[k for k in pairs if not _STATUS_FIELD.fullmatch(k[0])]
    if endpoints and not secondary and len(pairs)==len(left)==len(right) and all(
            a.casefold()==b.casefold() for _,a,b in endpoints):
        checks.append('The shared named endpoints have identical readings. Check whether a separate observation actually distinguishes the two predictions.')
    if left and right and not set(left)&set(right) and any('_' in k for k in left) and any('_' in k for k in right):
        checks.append('The named readings have no common key. Check whether the two predictions address one measurable property.')
    subjects=[{x.rstrip('.')for x in _DEVICE_FIELD.findall(s)} for s in (operation,yes,no)]
    if all(len(z)==1 for z in subjects) and len(set.union(*subjects))>1:
        checks.append('The named device or interface differs. Check whether the comparison isolates a single variable.')
    if not pairs and not checks:return {}
    return dict(columns=['literal key','expected_if_true','expected_if_false'],values=pairs[:6],
                review=list(dict.fromkeys(checks))[:3])
