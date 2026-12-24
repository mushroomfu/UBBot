"""Public-only, non-scoring checks on an experiment and already-cited observations."""
from collections import defaultdict
from pathlib import Path
import hashlib
import re

_SEP = re.compile(r"(?:[。；;\n]|\.(?=\s|$))\s*")
_ARMS = re.compile(r"\b(?:intervention|treatment|control|baseline|paired|test arm|comparison)\b|干预|对照|基线|实验组|两组|两轮|两次|同一",re.I)
_STEP = re.compile(
    r"^(?:(?:first|then|next|finally|please)[ ,]+|先|再|随后|然后|请|最后)*"
    r"(?:(?:add|apply|bind|boot|build|bypass|call|capture|change|check|collect|compare|configure|correlate|"
    r"cross-check|decode|delay|disable|dispatch|edit|enable|execute|force|inject|install|invoke|issue|"
    r"start|enter|load|measure|monitor|observe|perform|probe|read|reboot|record|reload|repeat|replay|reproduce|"
    r"rerun|restart|retry|run|sample|send|set|switch|test|toggle|trace|trigger|verify|write)\b|"
    r"加载|发送|注入|执行|切换|调用|收集|抓取|比对|对比|采集|添加|观测|检查|确认|比较|关联|"
    r"重放|复现|测量|解析|解码|跟踪|启用|重启|记录|运行|设置|查询|读取|关闭|打开|保持|使用)",re.I)
_LABEL = re.compile(r"^(?:(?:intervention|treatment|control|baseline|test)(?: arm| group| phase)?|(?:干预|实验|对照)组?|基线)\s*[:：]",re.I)
_METRIC = re.compile(r"(?<![A-Za-z0-9_])([a-zA-Z][\w.-]{1,60})\s*(?:=(?!=)|:|->)\s*(?:-?\d|0x|up\b|down\b|on\b|off\b|enabled\b|disabled\b|normal\b|pass\b|fail\b|ok\b|true\b|false\b)",re.I)
_SUMMARY = re.compile(r"\b(?:no|zero|none|without|only|normal|all|unaffected|unchanged|successfully|healthy)\b|无异常|没有|未发现|一切正常|仅有|全部|不变",re.I)
_IN_CONTEXT = re.compile(r"^(?:(?:on|in|with|after|before|under|for|during)\s+|在|当)[^,，。;]{1,135}[,，]\s*",re.I)
def procedure_start(text):
    step=_IN_CONTEXT.sub('',text,count=1)
    return bool(_STEP.match(step)or re.match(r"^(?:ip link set |ethtool -[A-Z] |dcb [\w-]+ (?:set|add) )",step))
def experiment_notes(experiment):
    if not isinstance(experiment,dict):return []
    names=('target_check','expected_if_true','expected_if_false')
    if not all(isinstance(experiment.get(k),str)and 0<len(experiment[k])<=400 for k in names):return []
    target,yes,no=(experiment[k].strip()for k in names)
    notes=[]
    parts=[p.strip()for p in _SEP.split(target)if p.strip()]
    # A labelled arm can be semantically complete. This is a clarity prompt,
    # never a rejection or a claim that the model's hypothesis was wrong.
    # A context or phase heading can introduce an actual imperative.
    executable = any(procedure_start(p) or any(procedure_start(step) for step in re.split(r'[:：]\s*',p)[1:])for p in parts)
    shared_step = bool(re.search(r"\b(?:in both|both (?:phases|arms)|same (?:trigger|stimulus|injection|operation|input|request)|identical (?:input|request|trigger|stimulus))\b|两组均|相同刺激|同一输入",target,re.I)
                       and re.search(r"\b(?:inject(?:ion)?|read|run|record|write|measure|send|issue)\b|执行|运行|注入|记录|读回|读取",target,re.I))
    if _ARMS.search(target)and not (executable or shared_step) and any(_LABEL.match(p)for p in parts):
        notes.append(('trial_instruction','把计划写成可以逐步执行的操作。每步以具体动作开头，在动作中指明对照或干预、对象、参数和读回时点。'))
    for i,p in enumerate(parts):
        hit=_LABEL.match(p)
        if shared_step or re.search(r"\b(?:twice|each arm|both times|each phase)\b|两次|各一次",target,re.I) or (i+1<len(parts)and procedure_start(parts[i+1])):continue
        if not re.match(r'^(?:intervention|treatment|test|干预|实验)',p,re.I):continue
        if not hit:continue
        clause=p[hit.end():].strip()
        # A labelled result must not be confused with the procedure.
        if not _STEP.match(clause) and _METRIC.search(clause) and not re.search(
            r"\b(?:run|repeat|read|apply|issue|invoke|measure|compare|call|record|capture|verify|inject)\b|重复|对比|执行|采集|注入|复测|记录|读回|测量",clause,re.I):
            notes.append(('phase_predicate','检查每个分支是否给出操作本身。原日志里的状态或预期结果不能代替操作者要做的步骤。'))
            break
    if len({s.casefold()for s in [yes,no]})==1:
        notes.append(('identical_prediction','确认和反证给出了相同预测。请核对干预成功后同一测量量的互斥结果。'))
    return notes

def cited_notes(draft,job):
    if not isinstance(draft,dict):return []
    refs=draft.get('observed_evidence_refs')
    records=draft.get('observation_receipts')
    if not isinstance(refs,list) or not isinstance(records,dict):return []
    selected=defaultdict(set)
    for val in refs[:256]:
        if not isinstance(val,str):continue
        match=re.fullmatch(r'(OBS-[0-9]{2}):L(\d{1,5})(?:-L?(\d{1,5}))?',val)
        if not match:continue
        n=int(match[2]);m=int(match[3]or n)
        if 1<=n<=m<=n+6:selected[match[1]].update(range(n,m+1))
    root=Path(job).resolve()
    output=[]
    for code,spans in sorted(selected.items()):
        meta=records.get(code)
        if not isinstance(meta,dict)or not isinstance(meta.get('supporting_fact'),str):continue
        fact=meta['supporting_fact'].strip()
        if not fact or len(fact)>1200:continue
        path=root/'fixture'/'observations'/(code+'.log')
        try:
            if path.resolve()!=path or not path.is_file()or path.stat().st_size>131072:continue
            raw=path.read_bytes()
            if hashlib.sha256(raw).hexdigest()!=meta.get('sha256'):continue
            lines=raw.decode('utf-8-sig').splitlines()
        except (OSError,ValueError,RuntimeError):continue
        if not spans or max(spans)>len(lines):continue
        cited=[lines[n-1] for n in sorted(spans)]
        if not any(fact in s for s in cited):continue
        measurements={m[1]for line in cited for m in _METRIC.finditer(line)}
        # A reported comparison, code branch, call or exact status code can
        # itself distinguish a hypothesis even without a numerical assignment.
        direct=re.search(r"==|!=|->|[<>]=?|\b\w+\s*\(|\b\w+_\w+\b|-[A-Z]{2,}|\d+\s*/\s*\d+|\bfrom\s+\d+\s+to\s+\d+|\b\d+\s*(?:ms|us|bytes|s)\b",fact)
        weak=bool(_SUMMARY.search(fact) and not direct and not _METRIC.search(fact))
        inventory=bool(re.search(r'\b(?:permissions?|major|minor|inode|device node|devnode)\b',fact,re.I))
        if len(measurements)>=3 and (weak or inventory):
            output.append(('observation_specificity',f'{code} 的引文偏向汇总或资源信息。核对所引行是否有与假设直接相关的操作、计数或实际结果。只摘录同一行的原文，保留原始摘要。'))
    return output
def notes(draft,job):
    if not isinstance(draft,dict):return []
    return experiment_notes(draft.get('first_suggestion'))+cited_notes(draft,job)
