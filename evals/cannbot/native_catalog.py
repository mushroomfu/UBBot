# SPDX-License-Identifier: MulanPSL-2.0
"""Record only operation declarations observed at the final HTTP boundary.
The endpoint, a request's authorization, messages and tool arguments are not recorded here.
"""
import json,hashlib,re
def catalog(data):
    try:
        obj=json.loads(data)
        groups=obj.get('tools')or []
        if not isinstance(groups,list):return {'state':'unexpected'}
        result=[]
        for v in groups:
            fn=v.get('function') or v
            name=fn.get('name')
            if not isinstance(name,str)or not re.fullmatch(r'[a-zA-Z0-9_.-]{1,128}',name):
                return {'state':'unexpected'}
            schema=fn.get('parameters',{})
            required=schema.get('required',[])
            if not isinstance(required,list)or not all(type(k)is str and re.fullmatch(r'[a-zA-Z0-9_.-]{1,128}',k) for k in required):
                return {'state':'unexpected'}
            result.append(dict(name=name,required=required,
                schema_sha256=hashlib.sha256(json.dumps(schema,sort_keys=True,separators=(',',':')).encode()).hexdigest()))
        report=dict(state='checked',entries=result,body=hashlib.sha256(data).hexdigest())
        if obj.get('response_format')=={'type':'json_object'}:
            report['json_object']=True
        return report
    except (TypeError,KeyError,ValueError,AttributeError,UnicodeError,RecursionError):
        return {'state':'unreadable'}

def initial_native(flow,rec):
    """Names may be visible early. No file or draft operation can run before receipt verification."""
    return (flow.w=='W01' and flow.client in ('claude','opencode','dsh','agy') and flow.enabled
            and bool(rec.get('remaining_role_files')) and rec.get('role_stage_only') is True)

def needs_roles(flow,rec):
    if flow.w!='W01' or flow.client not in ('claude','opencode','dsh','agy') or not flow.enabled:
        return False
    return (not flow.sid or rec.get('session')!=flow.sid or rec.get('remaining_role_files')!=[]
            or bool(rec.get('role_stage_only')) or bool(rec.get('receipt_only')))


# Advisory only. The report gate and all calls to the file writer remain in force.
def repeated_placeholder(flow, rec):
    from pathlib import Path
    if (flow.w!='W01' or rec.get('session')!=flow.sid or rec.get('remaining_role_files',[]) or
            rec.get('receipt_only') or not flow.sid or not isinstance(rec.get('tools'),list)):return False
    try:
        base=Path(flow.d)
        attempts=sorted((base/'preflight').glob('*/report.json'),key=lambda f:f.stat().st_mtime_ns)
        if len(attempts)<2:return False
        replies=[]
        for p in attempts[-2:]:
            raw=p.with_name('draft.txt')
            if (p.is_symlink() or raw.is_symlink() or not p.resolve().is_relative_to(base.resolve())
                 or not raw.resolve().is_relative_to(base.resolve()) or raw.stat().st_size>65536):return False
            event=json.loads(p.read_bytes())
            if (event.get('ready')is not False or event.get('check_id')!=p.parent.name or
                    not re.fullmatch(r'[a-f0-9]{12}',p.parent.name) or event.get('draft_sha256')!=hashlib.sha256(raw.read_bytes()).hexdigest()):
                return False
            why=event.get('error')
            if not isinstance(why,str)or not why.startswith(('A report must provide','Report is a placeholder')):return False
            submitted=json.loads(raw.read_bytes())
            text=submitted.get('report')
            if not isinstance(text,str)or len(text.strip())>=24 or not isinstance(submitted.get('edits'),list):return False
            replies.append(p.parent.name)
        keys=set()
        for wire in base.glob('wire-*.json'):
            value=json.loads(wire.read_bytes())
            if (value.get('session')==flow.sid and value.get('status')==200 and value.get('end')
                    and value['end']<=rec.get('start','')and not value.get('error')):
                keys.update(value.get('draft_checks',[]))
        return set(replies)<=keys and len(set(replies))==2
    except (OSError,TypeError,ValueError,KeyError,AttributeError,RecursionError):return False


def role_packet(flow, record, missing, checked):
    full = flow.inline
    if (flow.w != 'W01' or not flow.enabled or checked or not missing
            or not isinstance(full, str) or not full or not flow.sid
            or record.get('session') != flow.sid
            or record.get('role_stage_only') is not True
            or record.get('remaining_role_files') != missing
            or record.get('delivery_window') or record.get('receipt_only')):
        return full
    try:
        marker = '\n## source-map.txt\n'
        if full.count(marker) != 1:
            return full
        prefix, _, tail = full.partition(marker)
        if not tail or not prefix.startswith('## task.md\n') or prefix.count('\n## environment.json\n') != 1:
            return full
        packet = json.loads((flow.d / 'packet.json').read_bytes())
        binding = json.loads((flow.d / 'inlined-packet.json').read_bytes())
        digest = lambda data: hashlib.sha256(data.encode('utf8')).hexdigest()
        task, environment = prefix[len('## task.md\n'):].split('\n## environment.json\n')
        if (not task.strip() or not environment.strip()
                or packet['files'] != {'task.md': digest(task), 'environment.json': digest(environment)}
                or digest(tail) != packet['excerpt']
                or digest(full) != packet['sha256'] or packet['sha256'] != binding['sha256']
                or binding['bytes'] != len(full.encode('utf8'))):
            return full
        # Do not change the client's conversation, the role documents or any future turn.
        record['deferred_excerpt'] = dict(packet=packet['sha256'], excerpt=packet['excerpt'],
                                          retained=digest(prefix), deferred_bytes=len((marker + tail).encode('utf8')))
        return prefix
    except (KeyError, TypeError, ValueError, OSError, AttributeError, RecursionError):
        return full


def local_stage_note(workflow,client,stage):
    """Protocol directions only. No access to a ticket, solution, model reply or rubric."""
    if workflow!='W01' or client not in ('dsh','opencode','claude','codex','zcode','kimi','agy'):return ''
    if stage=='inspect':
        if client=='codex':
            return (' 提交前请在本会话调用工作区 source_view，按 path、start、count 读取你计划修改的一个真实源码区间并核对原文。'
                    '随题摘录和关键词 query 只能定位，不算这次按路径读取。拿到该区间后不用重复查询。')
        return ''
    if stage=='report':
        return (' 报告正文与题目语言一致。请把实际变更、调用关系、回归验证步骤及对应预期、'
                '未验证范围分开说明。可执行的步骤写明输入、操作和可观察结果。只描述本次实际证据。')
    if stage=='receipt':
        if client=='dsh':
            return '只从上一条成功写入的工具回执提取 check_id，值取该字段的原始字符串。最终只发一行紧凑的 JSON，首尾大括号在同一行。回复前核对唯一的键名是 check_id，值与回执逐字一致。格式说明与工具设置均不属于回复。禁止缩进、换行、围栏、解释和调用工具。'
        return ('回执尚未提交。请现在发送非空的最终答复。读取上一条成功工具回执中的 check_id，'
                '逐字复制其字符串值，只输出以 check_id 为唯一字段的单行 JSON 对象。'
                '禁止命令、工具调用、空答复、代码围栏和其他解释。')
    return ''


def source_step(workflow, client, enabled, waiting, checked, closed, inspected, drafting):
    """Clarify the current local operation. No inferred progress, tool invocation or result."""
    if workflow != 'W01' or checked or waiting or closed or drafting:
        return ''
    if client == 'codex':
        if inspected:
            return (' 交付前检查本次工具记录。若仅有关键词检索，还需用 source_view 的 path、start、count 核对拟修改处。'
                    '已有按路径读到的源码即可直接使用。')
        return (' 现在先调用工作区的 source_view，按工程相对路径读取拟改动处的几行原文。'
                '传入 path、start、count，不传 query。确认读回后再交付。')
    if client == 'opencode' and enabled and not inspected:
        return (' 当前继续完成同一任务。工作流材料是准备步骤，读取后不要停下汇报或等待新消息。'
                '依据本轮题面和源码继续核对修改点并交付，缺少必要定义时用 source_view 查原文。')
    return ''


def continue_after_parts(flow, record, instruction):
    """Retire startup directions for split documents once the existing read gate clears.

    Only the service's own exact opening directions may be revised. No change
    to tool evidence, source payload, role material or the final receipt gate.
    """
    from pathlib import Path
    if (flow.w!='W01' or flow.client!='codex' or flow.enabled is not True or not flow.sid
            or record.get('session')!=flow.sid or record.get('remaining_role_files')!=[]
            or record.get('role_stage_only') or record.get('receipt_only') or record.get('delivery_window')
            or not isinstance(instruction,str) or not instruction.startswith(flow.directive)):
        return instruction
    try:
        roles=flow.role_docs
        if roles.session!=flow.sid or roles.client!=flow.client:
            return instruction
        manifest=Path(flow.d)/'role-index.json'
        if manifest.is_symlink() or manifest.stat().st_size>65536 or manifest.resolve().parent!=Path(flow.d).resolve():
            return instruction
        index=json.loads(manifest.read_bytes())
        if roles.index()!=index or set(index['documents'])!={'manifest.yaml','agent.md'}:
            return instruction
        sources=[]
        groups=0
        labels=[]
        for title in ('manifest.yaml','agent.md'):
            parts=index['documents'][title]['paths']
            if not parts or len(parts)>64:
                return instruction
            if len(parts)>1:
                groups+=1
                stem=Path(title)
                expected=[f'workflow/{stem.stem}.part{i:03d}{stem.suffix}'for i in range(1,len(parts)+1)]
            else:
                expected=['workflow/'+title]
            if parts!=expected:
                return instruction
            if hashlib.sha256(b''.join(roles.parts[k]for k in parts)).hexdigest()!=index['documents'][title]['sha256']:
                return instruction
            sources.extend(parts)
            labels.append('、'.join(parts))
        if not groups or len(set(sources))!=len(sources) or set(sources)!=set(index['hashes']):
            return instruction
        if [str(Path(roles.home)/name) for name in sources]!=flow.read_paths:
            return instruction
        start=' 请先并行读取 '+labels[0]+' 和 '+labels[1]+'，执行其中适用的工作流。'
        reminder=' 角色文件已按原文分段。首轮并行读取全部列出的片段，按编号连续阅读，不得省略中间段。'
        if flow.directive.count(start)!=1 or flow.directive.count(reminder)!=groups:
            return instruction
        changed=flow.directive.replace(start,' 现在继续完成已布置的工程任务，按已读工作流核对源码并交付。不要只报告阅读进度或等待新消息。',1)
        changed=changed.replace(reminder,'',groups)
        return changed+instruction[len(flow.directive):]
    except (OSError, AttributeError, KeyError, TypeError, ValueError, UnicodeError,RecursionError):
        return instruction


def source_sections(excerpt):
    """Describe visible line ranges, without interpreting or selecting an edit."""
    if type(excerpt)is not str or len(excerpt)>12000 or not excerpt.startswith(
            'Public text search, with original line numbers and explicit gaps.'):
        return
    block=excerpt.splitlines()[1:]
    if not block or not re.fullmatch(r'FILE [A-Za-z0-9_+./-]{1,200}',block[0]):
        return
    if set(block[0][5:].split('/'))&{'','.','..'}:
        return
    # When multiple files are involved there is no single coordinate system.
    ranges=[]
    need=True
    for row in block[1:]:
        if row=='...':
            if need:return
            need=True
            continue
        prefix,space,_=row.partition(' ')
        if not space or not re.fullmatch(r'[1-9][0-9]{0,7}',prefix):
            return
        n=int(prefix)
        if need:
            if ranges and n<=ranges[-1][1]+1:return
            ranges.append([n,n])
            need=False
        else:
            if n!=ranges[-1][1]+1:return
            ranges[-1][1]=n
    if need or not 2<=len(ranges)<=12:return
    total=sum(end-start+1 for start,end in ranges)
    if total<2*48:return
    return dict(lines=total,spans=ranges)


def focus_first_read(flow, record, *, calls, turns, attempted, closed):
    """One source-navigation notice after the true role round or at control entry."""
    from pathlib import Path
    if (flow.client!='agy' or flow.w!='W01' or not flow.sid or record.get('session')!=flow.sid
            or type(flow.enabled)is not bool or type(calls)is not int or calls!=0
            or type(turns)is not int or turns!=int(flow.enabled)
            or attempted is not False or closed is not False or record.get('receipt_only')
            or record.get('remaining_role_files',None if flow.enabled else [])!=[]
            or record.get('role_stage_only') or record.get('delivery_window')):
        return
    try:
        root=Path(flow.d)
        src=root/'source-map.txt'
        mark=root/'packet.json'
        if any(p.is_symlink()or p.resolve().parent!=root.resolve()or p.stat().st_size>65536 for p in [mark,src]):
            return
        raw=src.read_bytes()
        if len(raw)>12000:return
        digest=hashlib.sha256(raw).hexdigest()
        packet=json.loads(mark.read_bytes())
        if (digest!=packet['excerpt'] or hashlib.sha256(flow.inline.encode()).hexdigest()!=packet['sha256']
                or not flow.inline.endswith('\n## source-map.txt\n'+raw.decode())):
            return
        layout=source_sections(raw.decode())
        if not layout:return
        coordinates='、'.join(str(a)if a==z else f'{a}–{z}' for a,z in layout['spans'])
        text=(f"附录包含同一文件 {layout['lines']} 行原文，所列行号区间为 {coordinates}。"
              "省略号表示间隔，无需补齐文件。请先在现有材料中定位修改处和直接调用方。")
        if not flow.enabled:
            text+=" 主动按路径核对拟修改的一小段原文。"
        text+=("证据充分时请直接一次提交短小准确的替换和完整报告。"
               "确有缺口才按路径补读会影响修改的必要行。避免罗列目录和顺序翻页。")
        return dict(layout,source=digest,text=text)
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RecursionError,UnicodeError):
        return


def open_role_notice(flow, record, missing):
    """Keep progress prose separate from the real final response on the read-only turn."""
    if (flow.w!='W01' or flow.client!='opencode' or flow.enabled is not True
            or not flow.sid or record.get('session')!=flow.sid or not missing
            or record.get('remaining_role_files')!=missing or record.get('role_stage_only')is not True
            or record.get('receipt_only') or record.get('delivery_window')):
        return ''
    return ('请在当前响应中直接使用文件工具读取待核验的工作流材料，省略读前预告。'
            '收到文件后继续当前工程任务，核对所需源码并实际交付。最终消息留给真实交付结果。')


def dsh_source_plan(flow, record, *, waiting, saved, attempted, calls):
    """Point out line boundaries already enforced by source_view. No source selection."""
    if (flow.w != 'W01' or flow.client != 'dsh' or type(flow.enabled) is not bool
            or type(flow.sid) is not str or not flow.sid or type(record) is not dict
            or record.get('session') != flow.sid or record.get('delivery_window') is not False
            or any(flag is not False for flag in (waiting, saved, attempted))
            or record.get('role_stage_only', False) is not False
            or record.get('receipt_only', False) is not False
            or record.get('remaining_role_files', None if flow.enabled else []) != []
            or type(calls) is not int or not 0 <= calls <= 128):
        return
    used, balance = record.get('used_tokens'), record.get('case_remaining')
    if not (type(used) is int and type(balance) is int and used >= 0 and balance > 0):
        return
    history = record.get('source_projection')
    if type(history) is not list or len(history) > calls:
        return
    if not calls:
        # The role phase uses a different tool set. Count actual debits, never
        # guess the size of a future answer or suppress a mandatory read.
        if flow.enabled != (used > 0):
            return
        if flow.enabled:
            operation = '按已读工作流核对题面和原文，只补查决定改动的缺口。'
        else:
            operation = '先用 source_view 按路径核对拟改动处的短原文，再判断还缺什么。'
        note = (operation + '每次路径读取最多返回 48 行，大 count 不会扩大窗口。'
                '按返回行号逐段核对，不能把省略处两边当作相邻源码。'
                '从直接调用关系确认影响范围，避免逐个展开同类实现。')
        short = used + balance <= 140000
        if short:
            note += '本轮剩余空间有限。把必要的短区间集中在这一轮，保留完整报告和确认的空间。'
        return dict(phase='open', short=short, text=note)
    # A verified line window reaching 48 rows does not establish truncation,
    # the value of count, or that the author read and understood every row.
    # Bind the summary to the same validated compact response metadata.
    from source_focus import retrieval_volume
    meta = record.get('retrieval_size')
    if type(meta) is not dict or not all(type(v) is int for v in meta.values()):
        return
    bound = retrieval_volume(history, calls, False)
    if not bound or meta != {k:v for k,v in bound.items() if k != 'text'}:
        return
    count = sum(p['rows'] == 48 for p in history)
    if not count:
        return
    return dict(phase='review', full_pages=count,
                text=(f'上述回执中有 {count} 个窗口各返回 48 行。核实替换原文时，只沿实际连续的编号行逐字比对，'
                      '不要按请求长度推算末行或自行补齐括号。只有缺少关键依据才按回执定位缺口，不必顺次翻页。'))


def _numbered_runs(text):
    """List longer contiguous spans by attachment order. Do not infer ownership or completeness."""
    if type(text)is not str or not text.startswith('Public text search, with original line numbers and explicit gaps.'):
        return
    if len(text)>12000 or len(text.encode('utf8'))>12000:
        return
    files=set()
    spans=[]
    count=0
    need=True
    last=0
    for line in text.splitlines()[1:]:
        if line.startswith('FILE '):
            path=line[5:]
            if files and need:
                return
            if (not re.fullmatch(r'[A-Za-z0-9_+./-]{1,200}',path)
                    or set(path.split('/'))&{'','.','..'} or path in files or len(files)>=40):
                return
            files.add(path)
            need=True
            last=0
            continue
        if not files:
            return
        if line=='...':
            if need:
                return
            need=True
            continue
        token,space,_=line.partition(' ')
        if not space or not re.fullmatch(r'[1-9][0-9]{0,7}',token):
            return
        n=int(token)
        if need:
            if last and n<=last+1:
                return
            spans.append([len(files),n,n])
            need=False
        elif n==last+1:
            spans[-1][2]=n
        else:
            return
        count+=1
        last=n
    if need or not 2<=len(files)<=40 or count<96:
        return
    large=[row for row in spans if row[2]-row[1]>=31]
    if not 1<=len(large)<=8:
        return
    return dict(files=len(files),ranges=large,lines=count)


def opencode_phase(flow,record,*,calls,turns,attempted,waiting,checked):
    """Compatibility entry point with the same OpenCode-only scope."""
    if flow.client!='opencode':
        return
    return source_phase(flow,record,calls=calls,turns=turns,attempted=attempted,waiting=waiting,checked=checked)


def source_phase(flow,record,*,calls,turns,attempted,waiting,checked):
    """A reminder about existing source boundaries and tool state, never a new read."""
    from pathlib import Path
    if (flow.w!='W01' or flow.client not in ('opencode','claude') or type(flow.enabled)is not bool
            or not flow.sid or type(record)is not dict or record.get('session')!=flow.sid
            or any(v is not False for v in (checked,attempted,waiting))
            or any(type(v)is not int or v<0 for v in (calls,turns))
            or record.get('role_stage_only',False)is not False or record.get('receipt_only',False)is not False
            or record.get('remaining_role_files',None if flow.enabled else [])!=[]):
        return
    try:
        root=Path(flow.d)
        if not root.is_absolute() or root.resolve()!=root:
            return
        if record.get('delivery_window')is True:
            stop=root/'source-closed.json'
            if not calls or not turns or stop.is_symlink() or stop.stat().st_size>4096:
                return
            marker=json.loads(stop.read_bytes())
            if (marker.get('session')!=flow.sid or marker.get('reason')!='source_view no longer offered'
                    or not marker.get('request') or marker['request']!=record.get('controller_request')):
                return
            return dict(phase='handoff',calls=calls,
                        text=('工具状态刚刚变化。现在没有新的检索结果可取。'
                              '核实修改点、受影响的直接调用方和验证计划后，使用当前提供的交付工具提交完整参数。'
                              '不要重复读取或枚举备选方案。缺少必要原文时说明缺口，不猜测、不试写。'))
        if record.get('delivery_window')is not False or calls or turns!=int(flow.enabled):
            return
        src=root/'source-map.txt'
        mark=root/'packet.json'
        if any(f.is_symlink() or f.resolve().parent!=root or f.stat().st_size>65536 for f in (src,mark)):
            return
        blob=src.read_bytes()
        packet=json.loads(mark.read_bytes())
        if (hashlib.sha256(blob).hexdigest()!=packet['excerpt']
                or hashlib.sha256(flow.inline.encode()).hexdigest()!=packet['sha256']
                or not flow.inline.endswith('\n## source-map.txt\n'+blob.decode())):
            return
        overview=_numbered_runs(blob.decode())
        if not overview:
            return
        positions='、'.join(f'第{j}个文件 {left}–{right}'for j,left,right in overview['ranges'])
        action=('按已有工作流判断还需要哪些证据。'if flow.enabled else
                '先用 source_view 按路径核对拟改动的短原文，不能用附录代替实际读取。')
        return dict(phase='first',overview=overview,source=packet['excerpt'],
                    text=(f'按上方 FILE 的顺序，已给出的较长连续行段为 {positions}。'
                          +action+'只补查会改变判断的直接声明和调用，单次最多 48 行或 12 条命中。'
                          '核对原文后优先提交小范围修改和完整报告，保留回归步骤与未验证范围。'))
    except (KeyError,TypeError,AttributeError,OSError,ValueError,RecursionError):
        return


def final_read_notice(flow, frame, *, calls, turns, waiting, attempted, saved):
    """Make an existing delivery-cost advisory visible next to its public source packet."""
    from source_focus import delivery_pressure, retrieval_volume
    if (flow.w!='W01' or flow.client not in ('dsh','opencode','claude','codex','zcode','kimi','agy')
            or not flow.sid or type(frame)is not dict or frame.get('session')!=flow.sid
            or type(flow.enabled)is not bool or frame.get('delivery_window')is not False
            or frame.get('remaining_role_files',None if flow.enabled else [])!=[]
            or frame.get('role_stage_only',False)is not False or frame.get('receipt_only',False)is not False
            or any(v is not False for v in (waiting,attempted,saved))
            or frame.get('source_deadline_advice')is not True):
        return
    balance=frame.get('case_remaining')
    context=frame.get('last_context')
    if not all(type(v)is int and v>0 for v in (calls,turns,balance,context)):
        return
    if not 6*context+68000<=balance<=min(350000,8*context+97000):
        return
    cost=delivery_pressure(balance=balance,last_input=context,calls=calls,turns=turns,attempted=False,closed=False)
    volume=retrieval_volume(frame.get('source_projection'),calls,False)
    if not cost or cost.get('margin',0)>=0 or not volume:
        return
    for field,expected in [('before_write_advice',cost),('retrieval_size',volume)]:
        present=frame.get(field)
        attrs={k:v for k,v in expected.items() if k!='text'}
        if (type(present)is not dict or set(present)!=set(attrs)
                or any(type(present[k])is not type(v) or present[k]!=v for k,v in attrs.items())):
            return
    return dict(receipts=volume['receipts'],rows=volume['rows'],last_input=context,remaining=balance,
                text=(f"上轮输入已达 {context} Token。下一轮可能只剩交付工具。"
                      "先核对已有材料能否支持修改点、调用方和回归步骤。若能，请在当前响应中实际交付完整修改和报告。"
                      "确有缺口时只查询能改变判断的原文，不为穷举所有相关文件继续翻页。不要猜测没有取得的内容。"))


def role_continuity(flow, record, *, waiting, saved, attempted):
    """One CLI task continues across a verified Codex role read. Never advance a gate."""
    if (flow.w!='W01' or flow.client!='codex' or flow.enabled is not True
            or type(flow.sid)is not str or not flow.sid or type(record)is not dict
            or record.get('session')!=flow.sid or type(waiting)is not bool
            or saved is not False or attempted is not False
            or record.get('delivery_window')is not False or record.get('receipt_only',False)is not False):
        return
    pending=record.get('remaining_role_files')
    if type(pending)is not list or bool(pending)!=waiting:
        return
    handoff=record.get('split_handoff')
    if waiting:
        if (record.get('role_stage_only')is not True or handoff or record.get('source_step')
                or not all(type(s)is str and s for s in pending)):
            return
        return dict(phase='reading',
              text='请在本次会话中连续完成工程任务。现在仅通过文件工具核验工作流原文。文件核验通过后，按照届时开放的工具继续处理，无需用户再次发消息。')
    notice=record.get('source_step')
    if (record.get('role_stage_only',False)is not False or type(handoff)is not dict
            or type(getattr(flow,'read_paths',None))is not list
            or set(handoff)!={'parts','before','after'} or type(handoff['parts'])is not int
            or not 2<=handoff['parts']<=128 or handoff['parts']!=len(flow.read_paths)
            or handoff['before']==handoff['after']
            or not all(type(handoff[k])is str and re.fullmatch('[0-9a-f]{64}',handoff[k])for k in ('before','after'))
            or type(notice)is not dict or type(notice.get('lookups'))is not int or notice['lookups']!=0):
        return
    text=source_step('W01','codex',True,False,False,False,False,False)
    if not text or hashlib.sha256(text.encode()).hexdigest()!=notice.get('sha256'):
        return
    return dict(phase='ready',
           text='角色核验已完成，现在已进入工程执行阶段。请在本次响应直接调用 source_view 核对源码原文并继续交付。不要以流程说明、阅读进度或请求继续结束任务。')


def _unique_fields(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError('ambiguous record')
    return dict(pairs)


def closed_source_notice(flow, record, *, calls, turns, waiting, attempted, saved):
    """Describe the one actual tool-set transition. No action, new read or inferred evidence."""
    from pathlib import Path
    if (flow.w != 'W01' or flow.client not in ('dsh', 'codex', 'kimi', 'zcode')
            or type(flow.enabled) is not bool or type(flow.sid) is not str or not flow.sid
            or type(record) is not dict or record.get('session') != flow.sid
            or record.get('delivery_window') is not True or record.get('bounded_last_window', False) is not False
            or any(flag is not False for flag in (waiting, attempted, saved))
            or record.get('role_stage_only', False) is not False or record.get('receipt_only', False) is not False
            or record.get('remaining_role_files', None if flow.enabled else []) != []
            or not all(type(v) is int and 0 < v <= 128 for v in (calls, turns))):
        return
    token = record.get('controller_request')
    if type(token) is not str or not re.fullmatch('[0-9a-f]{32}', token):
        return
    try:
        root = Path(flow.d)
        path = root / 'source-closed.json'
        if (root.resolve(strict=True) != root or path.is_symlink() or path.resolve().parent != root
                or not path.is_file() or path.stat().st_size > 4096 or (root / 'delivery.json').exists()
                or any((root / 'preflight').glob('*/report.json'))):
            return
        state = json.loads(path.read_bytes(), object_pairs_hook=_unique_fields)
        if state != dict(session=flow.sid, reason='source_view no longer offered', request=token):
            return
        target = '当前工作区命名空间中的 ' if flow.client == 'codex' else ''
        return dict(phase='closed', calls=calls, turns=turns,
                    text=('刚刚结束检索。上文的读取调用都是历史记录，重复执行无法取得新材料。'
                          '现在只可调用' + target + 'native_delivery。核对原文和调用方后，'
                          '在这次响应中一次提交完整替换及报告，写清验证步骤与预期。'
                          '确实缺少关键原文就说明缺口，不猜测、不试写。'))
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):
        return


def deferred_role_paths(flow, record, text, *, waiting, saved, attempted):
    """Replace only the legacy short-session filename hint, never a file or a receipt."""
    from pathlib import Path
    if (flow.w != 'W01' or flow.client != 'codex' or flow.enabled is not True
            or not flow.sid or type(record) is not dict or record.get('session') != flow.sid
            or record.get('deferred_public_input') is not True or record.get('role_stage_only') is not True
            or record.get('delivery_window') is not False or record.get('receipt_only', False) is not False
            or waiting is not True or attempted is not False or saved is not False):
        return
    old = ('当前仅完成工作流文件读取。请立即在一个工具轮次读取 workflow/manifest.yaml 和 workflow/agent.md。'
           '禁止读取工程路径或执行命令。读取后会提供完整题面和工程摘录。不需要说明。')
    guide = role_continuity(flow, record, waiting=True, saved=False, attempted=False)
    if (not guide or guide['phase'] != 'reading' or text != old + ' ' + guide['text']
            or record.get('role_continuity') != dict(phase='reading', sha256=hashlib.sha256(guide['text'].encode()).hexdigest())):
        return
    try:
        root = Path(flow.d)
        path = root / 'role-index.json'
        docs = flow.role_docs
        if (root.resolve(strict=True) != root or path.is_symlink() or not path.is_file()
                or path.resolve().parent != root or path.stat().st_size > 65536
                or docs.session != flow.sid or docs.client != flow.client):
            return
        index = docs.index()
        blob = path.read_bytes()
        if (json.loads(blob, object_pairs_hook=_unique_fields) != index or index['session'] != flow.sid
                or set(index['documents']) != {'manifest.yaml', 'agent.md'}):
            return
        names = []
        for name in ('manifest.yaml', 'agent.md'):
            item = index['documents'][name]
            paths = item['paths']
            if type(paths) is not list or not 1 <= len(paths) <= 128:
                return
            stem, ext = name.split('.')
            expected = (['workflow/' + name] if len(paths) == 1 else
                        [f'workflow/{stem}.part{i:03d}.{ext}' for i in range(1, len(paths) + 1)])
            if paths != expected:
                return
            parts = []
            for key in paths:
                content = docs.parts[key]
                if not content or hashlib.sha256(content).hexdigest() != index['hashes'][key]:
                    return
                parts.append(content)
            raw = b''.join(parts)
            if len(raw) != item['size'] or hashlib.sha256(raw).hexdigest() != item['sha256']:
                return
            names.extend(paths)
        if (not 2 < len(names) <= 128 or set(names) != set(index['hashes']) or set(names) != set(docs.parts)
                or [str(Path(docs.home) / rel) for rel in names] != flow.read_paths):
            return
        missing = record['remaining_role_files']
        if not missing or missing != [key for key in names if key in missing]:
            return
        prompt = '请立即在一个工具轮次读取 workflow/manifest.yaml 和 workflow/agent.md。'
        actual = '请在本轮并行读取尚待核验的实际文件，依次拼接分段，不省略任何部分。文件为 ' + json.dumps(missing, ensure_ascii=False) + '。'
        return dict(count=len(missing), index=hashlib.sha256(blob).hexdigest(),
                    text=text.replace(prompt, actual, 1))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return


def closing_origin(flow, ctx, record):
    """Authorize relocating our own tool-state note once, with a real preceding lookup."""
    from pathlib import Path
    from return_context import _load_receipt
    try:
        clients = ('dsh', 'opencode', 'kimi', 'zcode', 'claude', 'codex', 'agy')
        if (flow.w != 'W01' or flow.client not in clients or type(flow.enabled) is not bool
                or not flow.sid or ctx.get('session') != flow.sid or record.get('session') != flow.sid
                or record.get('delivery_window') is not True or record.get('bounded_last_window', False) is not False
                or record.get('receipt_only', False) is not False or record.get('role_stage_only', False) is not False
                or record.get('remaining_role_files', None if flow.enabled else []) != []):
            return
        root = Path(flow.d)
        if (root.resolve(strict=True) != root or root != Path(ctx['where']) or root.name != ctx['aid']
                or root.parent.name != ctx['rid'] or root.parents[1].name != flow.client
                or root.parents[2].name != 'results' or (root/'delivery.json').exists() or (root/'preflight').exists()):
            return
        request = record['controller_request']
        if not re.fullmatch('[a-f0-9]{32}', request):
            return
        marker = _load_receipt(root/'source-closed.json', root)
        if marker != dict(session=flow.sid, request=request, reason='source_view no longer offered'):
            return
        phase = record['native_phase']
        if (phase['stage'] != 'delivery' or phase['tools'] != ['native_delivery']
                or record.get('sent_effort') != 'high' or type(phase['note_bytes']) is not int
                or not all(re.fullmatch('[a-f0-9]{64}', phase[k]) for k in ('before','after'))):
            return
        if flow.client == 'agy':
            if (record.get('path') != '/v1beta/models/cannbot/deepseek-v4.1-flash:streamGenerateContent'
                    or record.get('model') is not None or record.get('delivery_declarations') != ['native_delivery']
                    or record.get('delivery_inventory_shown') is not True or phase['note_bytes'] != 0
                    or phase['before'] != phase['after'] or phase['after'] != hashlib.sha256(_INVENTORY.encode()).hexdigest()):
                return
        elif (record.get('model') != 'cannbot/deepseek-v4.1-flash' or not 1 <= phase['note_bytes'] <= 512
              or phase['before'] == phase['after']):
            return
        files = list(root.glob('wire-*.json'))
        if not 1 <= len(files) <= 128:
            return
        past = [_load_receipt(f, root) for f in files]
        earlier = max(past, key=lambda item:item['end'])
        if (earlier['end'] > record['start'] or earlier['session'] != flow.sid or earlier['status'] != 200
                or earlier.get('error') or earlier.get('missing_usage_frame') is not False
                or earlier.get('receipt_only') or earlier.get('role_stage_only') or earlier.get('draft_checks')
                or earlier.get('delivery_window') is not False or earlier.get('sent_effort') != 'high'
                or earlier.get('native_phase',{}).get('stage') != 'source'
                or earlier.get('models') != ['cannbot/deepseek-v4.1-flash']
                or not re.fullmatch('[0-9a-f]{64}',earlier['raw_gateway_response_sha256'])):
            return
        ids = earlier['calls']
        origin = earlier['controller_request']
        if (not re.fullmatch('[0-9a-f]{32}',origin) or origin == request or type(ids) is not list
                or not 1 <= len(ids) <= 12 or not all(type(key) is str and 1 <= len(key) <= 180 for key in ids)
                or len(ids) != len(set(ids)) or any(t is not earlier and set(t.get('calls',[])) & set(ids) for t in past)):
            return
        entries = [item for item in record['source_projection'] if item['origin'] == origin]
        if (len(entries) != len(ids) or {entry['call'] for entry in entries} != set(ids)
                or len({s['lookup'] for s in entries}) != len(ids)):
            return
        digests = {}
        aliases = {}
        if flow.client == 'agy' and (earlier.get('path') != record['path']
                or sorted(earlier.get('source_lookups',[])) != sorted(item['lookup'] for item in entries)):
            return
        for item in entries:
            key = item['lookup']
            if not re.fullmatch('[0-9a-f]{12}', key):
                return
            found = _load_receipt(root/'lookups'/(key+'.json'), root)
            if (found.get('declined') or 'error' in found['response']
                    or not re.fullmatch('[0-9a-f]{64}',item['payload_sha256'])
                    or found['view_sha256'] != item['payload_sha256']):
                return
            digests[item['call']] = item['payload_sha256']
            if flow.client == 'agy':
                binding = _load_receipt(root/'tool-map'/(key+'.json'), root)
                location = binding['host_file']
                if (binding['name'] != 'source_view' or binding['arguments'] != found['request']
                        or not location.replace('\\','/').endswith('/lab/review-'+key+'.json')):
                    return
                aliases[item['call']] = hashlib.sha256(location.encode()).hexdigest()
        return dict(session=flow.sid, client=flow.client, request=request, origin=origin,
                    aid=ctx['aid'],rid=ctx['rid'],phase=phase.copy(),payloads=digests,aliases=aliases)
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
        return


def closing_position(body, record, source):
    """Move only the verified inventory line inside the final Chat protocol.
    Preserve all authors, calls, arguments, tool outputs, reasoning and request options.
    """
    # A non-scoring receipt for the controller, never exposed to the author.
    phase = {}
    result = _validated_position(body,record,source,phase)
    if (type(record) is dict and type(source) is dict and record.get('attempt')
            and record.get('start') and source.get('request')==record.get('client_request')
            and record.get('session')==source.get('session') and 'position_review' not in record):
        record['position_review'] = dict(checked=phase.get('check','origin'),eligible=bool(result))
    return result


def _validated_position(body, record, source, phase_trace):
    try:
        if (type(source) is not dict or not source.get('session')
                or any(record[k] != source[v] for k,v in [('session','session'), ('aid','aid'), ('rid','rid'), ('client_request','request')])
                or 'closing_position' in record):
            return
        phase_trace['check'] = 'model'
        packet = json.loads(body, object_pairs_hook=_unique_fields)
        client = source['client']
        if (client not in ('dsh','opencode','zcode','kimi','claude','codex','agy')
                or (client not in ('codex','claude','agy') and 'thinking' not in packet)
                or source['phase']['stage'] != 'delivery' or source['phase']['tools'] != ['native_delivery']
                or packet.get('model') != 'deepseek-v4.1-flash' or packet.get('reasoning_effort') != 'high'
                or any(k in packet for k in ('functions','tool_choice','enable_thinking','chat_template_kwargs','thinking_budget'))
                or ('thinking' in packet and packet['thinking'] != {'type':'enabled'})):
            return
        phase_trace['check'] = 'tool_inventory'
        tool, = packet['tools']
        name = ('mcp__workspace__' if client=='codex' else '')
        if (tool.get('type') != 'function' or tool['function']['name'] != name+'native_delivery'
                or tool['function']['parameters']['required'] != ['edits','report']):
            return
        phase_trace['check'] = 'source_calls'
        history = packet['messages']
        proof = source['payloads']
        count = len(proof)
        if (type(history) is not list or type(proof) is not dict or not 1 <= count <= 12 or len(history)<count+3
                or not any(m.get('role')=='user'for m in history[:-1-count])):
            return
        assistant = history[-1-count]
        calls = assistant['tool_calls']
        if (assistant['role'] != 'assistant' or len(calls) != count or {c['id'] for c in calls} != set(proof)
                or not all(c['type']=='function' and c['function']['name']==('read_file' if client=='agy' else name+'source_view') for c in calls)):
            return
        if any(m.get('tool_call_id') in proof or any(t.get('id') in proof for t in m.get('tool_calls', []))
               for m in history[:-1-count]):
            return
        phase_trace['check'] = 'returns'
        replies = history[-count:]
        if {r['tool_call_id'] for r in replies} != set(proof):
            return
        digest = lambda raw:hashlib.sha256(raw.encode('utf8')).hexdigest()
        if client == 'agy':
            if (phase_marker := source.get('phase')) is None or phase_marker.get('note_bytes') != 0:
                return
            if (phase_marker['before'] != phase_marker['after'] or phase_marker['after'] != digest(_INVENTORY)
                    or set(source['aliases']) != set(proof)):
                return
            for call in calls:
                path = json.loads(call['function']['arguments'], object_pairs_hook=_unique_fields)
                if set(path) != {'Path'} or digest(path['Path']) != source['aliases'][call['id']]:
                    return
        for reply in replies:
            if reply['role'] != 'tool' or reply.get('tool_calls'):
                return
            value = reply['content']
            if type(value) is list:
                block, = value
                if block['type'] != 'text':
                    return
                value = block['text']
            if client == 'codex':
                value = re.sub(r'^Wall time: [0-9]+(?:[.][0-9]+)? seconds\nOutput:\n?(?=\{)', '', value)
            if digest(value) != proof[reply['tool_call_id']]:
                return
        phase_trace['check'] = 'system_block'
        phase = source['phase']
        slots = []
        for i,m in enumerate(history[:-1-count]):
            if m.get('role') != 'system':
                continue
            obj, key = m, 'content'
            if type(m.get('content')) is list:
                obj, key = m['content'][-1], 'text'
                if obj.get('type') != 'text':
                    continue
            value = obj[key]
            if type(value) is not str:
                continue
            section = _inventory_section(client, value, phase)
            if section:
                slots.append((i,obj,key,value,section))
        if len(slots) != 1:
            return
        i,target,key,original,section = slots[0]
        start,end,note = section
        if client=='agy':
            prior = original[:end-len(note)-1]
            before = original
        else:
            prior = original[start:end-len(note)-1]
            before = original[start:end]
        cut = end-len(note)-1
        reduced = original[:cut]+original[end:]
        target[key]=reduced
        history.append(dict(role='system',content=note))
        encoded = lambda item:json.dumps(item,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
        phase_trace['check'] = 'envelope'
        canonical = encoded(json.loads(body, object_pairs_hook=_unique_fields))
        if body == canonical:
            serialize = encoded
            style = 'compact'
        elif body == _escape_transport(canonical):
            serialize = lambda item:_escape_transport(encoded(item))
            style = 'html_safe'
        elif client in ('dsh','opencode','kimi','zcode'):
            old = json.loads(body,object_pairs_hook=_unique_fields)
            serialize = _direct_chat_encoder(old, body)
            if serialize is None:
                return
            style = 'chat_passthrough'
        else:
            return
        phase_trace['check'] = 'inverse'
        changed = serialize(packet)
        if len(changed) != len(body) + 29:
            return
        # Round-trip the edited fields and compare every byte of the actual input.
        tail = history.pop()
        target[key] = reduced[:cut] + '\n' + tail['content'] + reduced[cut:]
        if serialize(packet) != body:
            return
        phase_trace['check'] = 'bound'
        return changed, dict(previous=source['origin'],request=source['request'],index=i,encoding=style,
                count=count,notice=digest(note),before=digest(before),prefix=digest(prior),
                left=start,right=len(original)-end,joined=digest(original),reduced=digest(reduced),
                initial_bytes=len(body),updated_bytes=len(changed),
                initial_sha256=hashlib.sha256(body).hexdigest(),updated_sha256=hashlib.sha256(changed).hexdigest())
    except (AttributeError, IndexError, TypeError, ValueError, KeyError, RecursionError, OverflowError):
        return


def _escape_transport(data):
    """Go JSON uses one escaping convention throughout. Compare bytes before adopting it."""
    for value, escaped in ((b'<', b'\\u003c'), (b'>', b'\\u003e'), (b'&', b'\\u0026'),
                           (b'\xe2\x80\xa8', b'\\u2028'), (b'\xe2\x80\xa9', b'\\u2029')):
        data = data.replace(value, escaped)
    return data


_INVENTORY = '本轮工具声明仅含 native_delivery。历史 read_file 是先前调用或工具回执的读取记录，不能用它推断本轮可用工具。材料不足时如实说明。'


def _direct_chat_encoder(original, body):
    """Accept a declared Chat transport shape only after byte-exact reassembly.
    The local adapter writes the outer object with Python's default separators.
    Magpie retains most values but can compact assistant tool entries individually.
    """
    if type(original) is not dict or type(body) is not bytes:
        return
    history = original.get('messages')
    if type(history) is not list or not history or not all(type(r) is dict for r in history):
        return
    compact = lambda v:json.dumps(v,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
    spaced = lambda v:json.dumps(v,ensure_ascii=False,allow_nan=False).encode()
    def render(assistant_encode, message_separator):
        def encoded(packet):
            fields=[]
            for key,value in packet.items():
                if key=='messages':
                    data=[]
                    for i,entry in enumerate(value):
                        if i==len(history):
                            data.append(compact(entry))
                        elif entry.get('role')=='assistant' and entry.get('tool_calls'):
                            data.append(assistant_encode(i,entry))
                        else:
                            data.append(spaced(entry))
                    if len(data)==len(history)+1:
                        # Preserve the old array bytes as-is. Frame only the new
                        # system line with the already measured compact separator.
                        raw=b'['+message_separator.join(data[:-1])+b','+data[-1]+b']'
                    else:
                        raw=b'['+message_separator.join(data)+b']'
                else:
                    raw=spaced(value)
                fields.append(spaced(key)+b': '+raw)
            return b'{'+b', '.join(fields)+b'}'
        return encoded
    actors=[entry for entry in history if entry.get('role')=='assistant' and entry.get('tool_calls')]
    tagged=[entry for entry in actors if 'reasoning_content'in entry]
    if any(type(entry['reasoning_content'])is not str for entry in tagged):
        return
    for operation in (compact,lambda item:_escape_transport(compact(item))):
        serve=render(lambda i,entry:operation(entry),b',')
        if serve(original)==body:
            return serve
    if not tagged:return
    if len(tagged)==len(actors):
        serve=render(lambda i,entry:spaced(entry),b', ')
        if serve(original)==body:
            return serve
    # A relay can compact only a subset of tool-call entries. Match each form
    # at its real byte offset. No inference about the contents of the metadata.
    prefix=[]
    for key,value in original.items():
        if key=='messages':break
        prefix.append(spaced(key)+b': '+spaced(value))
    opening=b'{'+b', '.join(prefix+[b'"messages": ['])
    if not body.startswith(opening):return
    offset=len(opening)
    forms={}
    for i,entry in enumerate(history):
        if i:
            if body[offset:offset+1]!=b',':return
            offset+=1
        actor=entry.get('role')=='assistant'and entry.get('tool_calls')
        patterns=[(spaced,spaced(entry))]
        if actor:
            patterns.append((compact,compact(entry)))
            patterns.append((lambda item:_escape_transport(compact(item)),_escape_transport(compact(entry))))
        found=next(((fn,part)for fn,part in patterns if body.startswith(part,offset)),None)
        if not found:return
        fn,part=found
        if actor:forms[i]=fn
        offset+=len(part)
    if body[offset:offset+1]!=b']':return
    if not forms or len(forms)!=len(actors):return
    if all(fn is spaced for fn in forms.values()):return
    serve=render(lambda i,entry:forms[i](entry),b',')
    if serve(original)==body:
        return serve
    return


def _inventory_section(client, value, phase):
    """Match one exact system block even if the converter joined adjacent static headers."""
    digest=lambda text:hashlib.sha256(text.encode()).hexdigest()
    if client=='agy':
        prior,sep,note=value.rpartition('\n')
        if (not sep or not prior.strip() or note!=_INVENTORY or not value.endswith('\n\n'+note)
                or value.count(note)!=1 or digest(note)!=phase['after']):
            return
        return 0,len(value),note
    note='当前可调用的工具只有 native_delivery。早先的读取操作已经结束。材料足够时一次提交完整 edits 和 report。缺少关键材料时如实说明。'
    if client=='codex':
        note+=' 使用 mcp__workspace 中的原工具名。'
    if value.count(note)!=1 or len(note.encode())!=phase['note_bytes']:
        return
    marker='\n'+note
    cut=value.find(marker)
    if cut<1:return
    end=cut+len(marker)
    start=0
    if client=='claude' and digest(value)!=phase['after']:
        header='本题为一次隔离的本地交付。禁止执行命令、联网、委派和访问其他目录。'
        if value.count(header)!=1 or end!=len(value):
            return
        start=value.index(header)
    if end!=len(value) and (client!='codex' or not value[end:].startswith('\n\n') or not value[end:].strip()):
        return
    if (not value[start:cut].strip() or digest(value[start:cut])!=phase['before']
            or digest(value[start:end])!=phase['after']):
        return
    return start,end,note
