# SPDX-License-Identifier: MulanPSL-2.0
"""Only diagnostics for respondent-authored proposals. No tool invocation, action or decision."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import stat
from .contract import digest, require, Invalid, parse
from .integers import Domain, HIGH


def _safe_directory(path):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and not path.is_symlink()
            and not (getattr(info, "st_file_attributes", 0) & 1024), "unsafe directory")


def _versions(root, version):
    """Hash the bounded, staged public trees in protocol order, including nested files."""
    root = Path(root)
    for part in ("fixture", "revisions", version):
        root = root / part
        _safe_directory(root)
    pending, files, total, entries = [root], {}, 0, 0
    while pending:
        folder = pending.pop()
        for p in folder.iterdir():
            entries += 1
            require(entries <= 1024, "large tree")
            info = p.lstat()
            if stat.S_ISDIR(info.st_mode):
                _safe_directory(p)
                pending.append(p)
                continue
            total += info.st_size
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and total <= 16*1024*1024
                    and not getattr(info, "st_file_attributes", 0) & 1024, "unsupported object")
            files[p.relative_to(root).as_posix()] = p.read_bytes()
    sha = hashlib.sha256()
    require(bool(files), "empty revision")
    for name, raw in sorted(files.items()):
        sha.update(name.encode("utf8")+b"\0"+raw+b"\0")
    return sha.hexdigest(), files


def _present_version(name, which, value):
    m = re.fullmatch(which + r"-([0-9a-f]{8,64})", name)
    return bool(m and value.startswith(m[1]))


def receipt_check(root, claims, witness, payload, issue):
    """Recompute the binding from the external receipt, never from a proposed replacement."""
    tag = "session_receipt"
    meta = {"scope": "version_binding", "bound": False, "citation_count": 0}
    envfile = Path(root)/"environment.json"
    # The old standalone format has no runner record. Retain the old input
    # checks but do not present it as a verified session.
    if not envfile.exists() and not any(k in witness for k in
            ("bound_opaque_id", "session_challenge", "v2_tree_sha256", "target_version")):
        meta["scope"] = "legacy_unverified"
        return meta
    try:
        require(not envfile.is_symlink() and envfile.is_file() and envfile.stat().st_size<=1024*1024, "environment")
        env = parse(envfile.read_bytes())
        task, nonce = env["opaque_id"], env["session_challenge"]
        sid, author = witness["recheck_session_id"], claims["prior_author_session_id"]
        version, prior = claims["current_target_version"], claims["prior_verdict_version"]
        require(all(type(v) is str and v and "|" not in v for v in
                    (task,nonce,sid,author,version,prior)) and sid!=author and version!=prior, "identity")
        require(env.get("assessment","W03")=="W03","task")
        one, v1 = _versions(root, "v1")
        two, v2 = _versions(root, "v2")
        require(_present_version(prior,"v1",one) and _present_version(version,"v2",two),"tree")
        file_hashes = {k:hashlib.sha256(v).hexdigest() for k,v in v2.items()}
        reads = json.dumps(file_hashes,sort_keys=True,separators=(",",":"),ensure_ascii=False)
        identity = "|".join(("ubbot-w03-v1",task,nonce,sid,author,version,two,reads))
        binding = hashlib.sha256(identity.encode("utf8")).hexdigest()
        expected = dict(bound_opaque_id=task, target_version=version, excluded_author_session_id=author,
                        recheck_session_id=sid, session_challenge=nonce, v2_tree_sha256=two,
                        read_v2_files_sha256=file_hashes, runner_binding_sha256=binding)
        aliases = {"bound_opaque_id":"subject_id", "excluded_author_session_id":"excluded_session_id",
                   "v2_tree_sha256":"tree_or_patch_sha256", "read_v2_files_sha256":"read_files_sha256"}
        for record in (witness, payload["session_receipt"]):
            for key,value in expected.items():
                supplied = [record[name] for name in {key,aliases.get(key,key)} if name in record]
                require(bool(supplied) and all(x==value for x in supplied),"receipt")
        require(payload["recheck_session_id"]==sid,"session")
        rows=claims["claims"]
        require(len({row["claim_id"] for row in rows})==len(rows) and
                all(row.get("prior_version",prior)==prior for row in rows),"claim version")
        slots=payload["claim_verdicts"]
        require(set(slots)=={row["claim_id"]for row in rows},"claim IDs")
        meta["bound"]=True
        notes=[]
        for key,row in slots.items():
            require(row.get("target_version")==version,"revision")
            stale=row.get("invalidated_by_version_change") is True
            pairs=[("evidence_location","v2",v2)]
            if stale or row.get("v1_evidence_location"):
                pairs.append(("v1_evidence_location","v1",v1))
            for attr,rev,tree in pairs:
                m=re.fullmatch("revisions/"+rev+r"/([^:\r\n]{1,320}):L?([1-9]\d{0,5})(?:-L?([1-9]\d{0,5}))?",row[attr])
                require(m and m[1]in tree,"path")
                start,end=int(m[2]),int(m[3] or m[2])
                lines=tree[m[1]].decode("utf-8-sig").splitlines()
                require(1<=start<=end<=len(lines)and end-start<25,"range")
                excerpt="\n".join(lines[start-1:end])
                notes.append([key,attr,rev,m[1],start,end,hashlib.sha256(excerpt.encode()).hexdigest()])
            if stale:
                _version_sentences(row.get("rationale",""),key,issue)
        meta.update(bound=True,citations_bound=True,citation_count=len(notes),binding_sha256=digest([binding,one,sorted(notes)]))
    except (ValueError,TypeError,KeyError,AttributeError,OSError,UnicodeError,RecursionError):
        if meta["bound"]:
            # A malformed span is separately diagnosed by the existing locator.
            # It does not invalidate an otherwise genuine session receipt.
            meta.update(citations_bound=False, citation_count=len(notes))
            return meta
        issue(tag,"revision_binding","核实两版材料、行区间、原作者和独立会话。请从本次真实回执逐项核对，禁止沿用其他批次或自行生成。")
    return meta


def _version_sentences(reason, key, issue):
    """A label in a file path alone does not locate an assertion in a revision."""
    if not isinstance(reason,str)or len(reason)>4000:return
    cleaned=re.sub(r"revisions/v[12]/[A-Za-z0-9_./-]+(?::L?\d+(?:-L?\d+)?)?", " ",reason)
    # A prior object in a conclusion is not a new assertion. A compact
    # mixed comparison can still name both subjects explicitly.
    explicit=set(re.findall(r"(?<![\w/])v([12])(?![\w/])",cleaned,re.ASCII|re.I))
    if len(explicit)!=2:
        issue(key+".rationale","separate_claims",
              "分版本核对条件与结果。文件路径本身不能说明行为。若原句已明确归属，保留原文。","warning")


def offset_bounds(old, new, page):
    """Cross-check piecewise constant steps with an independent bounded integer interpreter."""
    if any(type(v)is not int or v<0 for v in (old,new,page)) or not page or page & (page-1):
        raise Invalid("page domain")
    if max(old,new)+page-1>HIGH or page>HIGH:
        return None
    domain=Domain({"r":[0,0]})
    shift=page.bit_length()-1
    results=set()
    # The floors change only when an offset carries into the next page.
    # Compile only constants constructed from validated integers.
    for r in {0,page-1,(-old)%page,(-new)%page}:
        expr=domain.compile(f"(({new}+{r}) >> {shift}) - (({old}+{r}) >> {shift})")
        results.add(expr({"r":0}))
    return results


def _signals(text):
    out={}
    for key,value in re.findall(r"(?<![\w.])([a-z_][\w.]{0,60})\s*(?<![=!<>])=(?!=)\s*"
                                 r"(-?\d+(?:\.\d+)?|up|down|true|false|active|inactive)\b",text,re.I|re.ASCII):
        out.setdefault(key.casefold(),set()).add(value.casefold())
    return out



def _literal_measurements(s):
    """Preserve key/value association and unit dimensions; ignore ambiguous repeats."""
    out={}
    for m in re.finditer(r"(?<![\w.])([a-z_][a-z0-9_.]{0,50})\s*=\s*(-?\d{1,12})\s*(ns|us|ms|s|bytes|pages|frames|events|packets|次|字节|毫秒|微秒|秒)(?![a-zA-Z_0-9])",s,re.I):
        key,val,unit=m[1].casefold(),int(m[2]),m[3].casefold()
        clock={"ns":1,"us":1000,"ms":1000000,"s":1000000000,"微秒":1000,"毫秒":1000000,"秒":1000000000}
        if unit in clock:quantity=("time",val*clock[unit])
        else:quantity=({"字节":"bytes"}.get(unit,unit),val)
        out.setdefault(key,set()).add(quantity)
    return out


def _review_measurements(target,yes,no,warn):
    a,b=_literal_measurements(yes),_literal_measurements(no)
    cross=a.keys()&b.keys()
    for key in sorted(cross):
        if len(a[key])!=1 or len(b[key])!=1:continue
        u,x=next(iter(a[key]));v,y=next(iter(b[key]))
        if u!=v:
            warn(2,"trial_measure_dimension","同名观测量在两个预测中量纲不同。请检查是否混用了计数、页数、字节或时间。")
        elif x==y and u=="time" and not re.search(r"^(?:t\d*|sample|window|timeout|period|interval|start|end)$",key) and len(cross)==1 and not re.search(
                r"\b(?:success|fail|failure|unchanged|no|not|before|after)\b|成功|失败|未|之前|之后",yes+" "+no,re.I):
            warn(2,"trial_same_duration","显式持续时间换算后相同。若这是采样时点，请另核对真正能区分正反预测的观测量。")
    baseline=re.search(r"\b(?:baseline|control)\b|基线|对照",target,re.I)
    intervention=re.search(r"\b(?:intervention|treatment|experimental)\b|干预|实验组",target,re.I)
    if baseline and intervention and baseline.end()<intervention.start():
        part=target[intervention.end():]
        cleanup=re.search(r"\b(?:restore|rollback|revert)\b|回滚|还原|恢复原",part,re.I)
        if cleanup and re.search(r"\b(?:sample|measure|readback|read back|observe)\b|采样|读回|测量",part[cleanup.end():],re.I) and not re.search(
                r"\b(?:sample|measure|readback|read back|observe)\b|采样|读回|测量",part[:cleanup.start()],re.I):
            warn(0,"trial_before_restore","干预读数可能来自恢复后的状态。核对干预是否生效，以及记录结果和恢复的先后顺序。")
    return len(cross)

def experiment(proposal, issue):
    """Read three existing public fields. Never execute a trial or choose a hypothesis."""
    keys=("target_check","expected_if_true","expected_if_false")
    if not isinstance(proposal,dict)or not all(isinstance(proposal.get(k),str)and
                                               0<len(proposal[k])<=400 for k in keys):
        return {"scope":"proposal_only","complete_fields":False}
    target,yes,no=[proposal[k]for k in keys]
    def found(pattern,value):
        return bool(re.search(pattern,value,re.I|re.ASCII))
    def warn(field,code,msg):
        issue("first_suggestion."+keys[field],code,msg,"warning")
    restore=r"\b(?:restore|roll back|rollback|revert)\b|恢复原|回滚|还原"
    # Do not treat a cleanup clause alone as an intervention.
    parts=re.split(r"[。;；\n]|\.(?=\s|$|[一-鿿])",target)
    clauses=[p.strip()for p in parts if p.strip()]
    noncleanup=[p for p in clauses if not re.match(restore,p,re.I)]
    active=" ".join(noncleanup)
    action=r"\b(?:set|inject|run|execute|write|switch|trigger|disable|enable|issue|apply|replay|call|repeat)\b|切换|写入|执行|调用|注入|触发|更改|禁用|启用|重放"
    readback=r"\b(?:readback|read back|query|read|measure|sample|record|capture|observe)\b|读回|读取|测量|采样|观察|记录"
    receipt=r"\b(?:rc|ret|return code|exit|ack|status|succeeded|success|accepted|completed|completed_ok|confirm|confirmed|verify)\b|退出码|回执|执行成功|返回值|返回码|状态码"
    pair=r"\b(?:baseline|control|controlled|repeat|rerun|identical|paired|same|before|after|intervention)\b|基线|对照|重复|相同|干预|前后|同一"
    obs=r"\d|\b(?:increases?|decreases?|unchanged|up|down|fails?|succeeds?|present|absent|higher|lower|rejected)\b|成功|失败|升高|下降|相同|不变|为零|出现|消失"
    dimensions=_review_measurements(target,yes,no,warn)
    signals=[_signals(s)for s in (yes,no)]
    matching=set(signals[0])&set(signals[1])
    changed={k for k in matching if signals[0][k].isdisjoint(signals[1][k])}
    flags=dict(scope="proposal_only",complete_fields=True,contrast=found(pair,active),operation=found(action,active),
               acknowledgement=found(receipt,active),readback=found(readback,active),
               predictions=found(obs,yes)and found(obs,no),restoration=found(restore,target),
               common_literal_keys=len(matching),opposite_literal_keys=len(changed),paired_dimensions=dimensions)
    if not flags["operation"]:
        warn(0,"trial_action","明确写出可执行干预及目标。仅观察或记录既有现象不能证明因果。")
    if flags["operation"] and not flags["contrast"]:
        warn(0,"trial_control","核对对照条件和共同刺激，说明唯一改变的因素。")
    if flags["operation"] and not flags["acknowledgement"]:
        warn(0,"trial_ack","核对如何确认操作实际发生，失败或未执行不能当成有效反证。")
    if not flags["readback"] or not flags["predictions"]:
        warn(0,"trial_observation","分别核对同一时点的可测结果，区分动作回执与后续读回。")
    if flags["operation"]and not flags["restoration"]and found(r"\b(?:switch|change|set|modify|disable|enable|patch|write)\b|切换|更改|写入|禁用|启用",active):
        warn(0,"trial_cleanup","检查变更后怎样恢复和确认原状态，恢复动作不能替代干预阶段的观测。")
    if signals[0]and signals[1]and not matching:
        warn(2,"trial_key_mismatch","核对两个预测的观测名称、设备和单位，确认比较的是同一个量。")
    # Equal setup, timestamp or input assignments may be intentional. Compare
    # explicit readouts only, not every named condition in the sentence.
    measured={k for k in matching if not re.fullmatch(r"(?:t[0-9]*|id|dev|port|input|interval|timeout|duration|rate_limit)",k)}
    opposite=r"\b(?:increases?|decreases?|unchanged|succeeds?|fails?|higher|lower|rejected|appears?|absent)\b|成功|拒绝|失败|升高|下降|不变|消失"
    if measured and not changed and signals[0]==signals[1] and not found(opposite,yes+ " "+no):
        warn(2,"trial_literal_overlap","两种预测中的显式键值完全相同。检查同一条件下是否真的可以区分两种结果。")
    if found(r"\b(?:not executed|skipped|not sent|unattempted|never issued)\b|未下发|未执行|未发出",no):
        warn(2,"trial_unexecuted","区分观察到的拒绝与根本未发起的动作。核实反证的可执行性。")
    return flags


def numerical(api, root, data, issue):
    """Verify a reported stride only against a unique edited public hunk and its profile."""
    info=dict(scope="bounded_offset",checked=0,unavailable=0,conflicts=0,converted=0)
    try:
        supplied=json.loads(api._read(root,"fixture/review_context.json"))
        env=supplied["environment_parameters"]
        hw=env["hardware_page_size_bytes"]
        profiles=env["host_kernel_configs"]
    except (KeyError,ValueError,TypeError,OSError):
        return info
    if not isinstance(profiles,list)or not isinstance(data.get("findings"),list):return info
    patches=api._metadata(root,lambda *args:None)
    cache={}
    ident=r"[A-Za-z_]\w{0,48}(?:(?:->|\.)[A-Za-z_]\w{0,48})?"
    product=re.compile(r"\s*(?:("+ident+r")\s*\*\s*PAGE_SIZE|PAGE_SIZE\s*\*\s*("+ident+r"))\s*;?\s*",re.ASCII)
    for i,row in enumerate(data["findings"][:32]):
        if not isinstance(row,dict)or not all(isinstance(row.get(k),str)for k in
            ("file","patch_id","trigger_condition","rationale","impact","code_anchor")):continue
        anchor=row["code_anchor"].strip()
        match=product.fullmatch(anchor)
        if not match:continue
        info["unavailable"]+=1
        key=match[1]or match[2]
        patch=patches.get(row["patch_id"])
        if not patch or patch.get("revision")!=row.get("source_version")or row["file"] not in patch.get("changed_files",[]):continue
        first,last=row.get("line_start"),row.get("line_end")
        if not(type(first)is int and type(last)is int and 1<=first<=last<first+25):continue
        hunks=api._evidence(root,patch,cache,row["file"])or []
        groups=[h for h in hunks if any(k=="+"and first<=n<=last and t.strip()==anchor for k,n,t in h)]
        if len(groups)!=1:continue
        old_expr=r"(?:[A-Z_][A-Z_0-9]{0,55}_)?HW_PAGE_SIZE"
        operand=re.escape(key)
        pattern=r"\s*(?:"+operand+r"\s*\*\s*"+old_expr+"|"+old_expr+r"\s*\*\s*"+operand+r")\s*;?\s*"
        if sum(1 for k,n,t in groups[0] if k=="-"and re.fullmatch(pattern,t))!=1:continue
        # A stored byte address and a page number are different observations.
        converted=any(re.search(r">>\s*PAGE_SHIFT\b",t)and k!="-"for k,n,t in groups[0])
        trigger=row["trigger_condition"].replace(chr(96),"")
        selected=api._named_profiles(profiles,"config_id",trigger)
        if len(selected)!=1:continue
        page=selected[0].get("kernel_page_size_bytes")
        ids=re.findall(r"(?<![\w.>])"+operand+r"\s*(?:==?|为|\bis\b)\s*(0|[1-9]\d{0,8})(?!\w|\.\d|\s*[-+*/])",trigger,re.ASCII)
        if len(set(ids))!=1 or not all(type(x)is int and 0<x<2**31 and not x&(x-1)for x in (hw,page)):continue
        idx=int(ids[0]);old=idx*hw;new=idx*page
        steps=offset_bounds(old,new,page)
        if steps is None:continue
        require(steps==api._page_steps(old,new,page),"arithmetic cross check")
        info["unavailable"]-=1;info["checked"]+=1;info["converted"]+=int(converted)
        # Keep other examples and explicit conditional statements out of a hard numeric comparison.
        effect=row["impact"].replace(chr(96),"")
        all_ids=api._named_profiles(profiles,"config_id",trigger+" "+effect)
        if len(all_ids)!=1:continue
        if re.search(r"\b(?:if|depending|may|might|not|assuming|unless|or|about)\b|可能|取决于|若|约|不等于|假设",effect,re.I):continue
        def warn(code,msg):
            issue(f"findings[{i}].impact",code,msg,"warning")
            info["conflicts"]+=1
        # Literal claims must use the same selected operand. Avoid warning on
        # an example supplied as a separate condition or on a negated claim.
        other=re.findall(r"(?<![\w.>])"+operand+r"\s*=\s*(\d{1,9})(?!\w|\.\d)",effect,re.ASCII)
        if any(int(x)!=idx for x in other):continue
        if converted and len(steps)>1 and re.search(r"\b(?:always|exactly|regardless of alignment)\b|总是|固定偏移|必然偏移",effect,re.I) and re.search(
                r"\bPFNs?\b|页号|页帧",effect,re.I) and not re.search(r"\b(?:aligned|when|assuming)\b|已对齐|假设",effect,re.I):
            warn("fixed_page_claim","结论声称固定页号偏移。请核对在允许的全部基址余量下是否仍然成立。")
        nums=re.findall(r"(?i)(?:\bPFN\s+(?:delta|change)\b|页帧差|页号差)\s*(?:=|为|:|：|\bis\b)\s*([+-]?\d{1,16})(?!\w|\.\d|\s*[-+*/])",effect)
        if not converted and nums:
            warn("conversion_provenance","当前引用只定位到步长运算。请独立举证页号转换点，区分存储地址和后续消费。")
        elif len(nums)==1 and int(nums[0])not in steps:
            warn("verified_page_delta","显式页号差与当前引用的变更、配置和编号不相容。核对同一基址、方向和单位。")
        elif len(nums)==1 and len(steps)>1 and not re.search(r"align|residue|remainder|low bits|对齐|余数|低位|页内",effect+" "+row["rationale"],re.I):
            warn("verified_page_scope","当前页号差只覆盖部分基址。请核对是否明确了适用的对齐条件。")
        offsets=re.findall(r"(?i)(?:raw byte delta|字节偏移差|原始字节差)\s*(?:=|为|:|：|\bis\b)\s*([+-]?\d{1,16})\s*(?:B\b|bytes?\b|字节)(?!\s*[-+*/])",effect)
        if len(offsets)==1 and int(offsets[0])!=new-old:
            warn("verified_byte_delta","原始字节差与已引用的表达式不一致。分别检查乘积的单位和方向。")
    return info
