"""Restore only agent-initiated tool arguments, and only for calls backed by immutable local receipts."""
import json,re
def restore(packet,d):
 num=0
 for msg in packet.get('messages',[]):
  if msg.get('role')!='assistant':continue
  for c in msg.get('tool_calls',[]):
   f=c.get('function')or {}
   if f.get('name','').casefold()not in ('read','read_file'):continue
   try:a=json.loads(f.get('arguments','{}'))
   except (ValueError,TypeError):continue
   if type(a)is not dict:continue
   path=next((v for k,v in a.items()if k.lower()in ('path','file_path','filepath')and isinstance(v,str)),'')
   m=re.search(r'(?:^|[\\/])review-([a-f0-9]{12})\.json$',path)
   if not m:continue
   file=d/'tool-map'/(m[1]+'.json')
   if not file.is_file():continue
   rec=json.loads(file.read_bytes())
   if rec['host_file']!=path or rec['name']not in ('source_view','native_delivery','review_order'):continue
   f.update(name=rec['name'],arguments=json.dumps(rec['arguments'],ensure_ascii=False,separators=(',',':')))
   num+=1
 return num
def short_ack(packet,path,d,rec):
 seen=sorted((d/'preflight').glob('*/report.json'),key=lambda f:f.stat().st_mtime_ns)
 if not seen:return
 stamp=json.loads(seen[-1].read_bytes())
 key=stamp.get('check_id')
 if not key or not stamp['ready']or key not in str(rec.get('tools',[])):return
 # No generated text. Keep the user's original task and the actual last tool exchange.
 name='input'if path.endswith('/responses')else 'contents'if 'generatecontent'in path.lower()else 'messages'
 messages=packet.get(name)
 if not isinstance(messages,list):return
 def is_call(x):
  return (x.get('type')in ('function_call','custom_tool_call')or x.get('role')in ('assistant','model')
    and (x.get('tool_calls') or any(isinstance(p,dict)and(p.get('type')=='tool_use'or 'functionCall'in p or 'function_call'in p)for p in x.get('parts',x.get('content')if type(x.get('content'))is list else []))))
 marker=[i for i,x in enumerate(messages)if isinstance(x,dict)and is_call(x)]
 if not marker:return
 calls=marker[-1];tail=messages[calls:]
 if key not in str(tail):return
 first=next((i for i,x in enumerate(messages[:calls])if x.get('role')=='user'),None)
 history=[x for i,x in enumerate(messages[:calls])if i==first or x.get('role')in ('system','developer')]
 packet[name]=history+tail
 rec['earlier_turns_removed_for_ack']=len(messages)-len(packet[name])
def _record_delivery_tools(flow, packet, path, rec):
    """Keep the sent declaration list separate from previous read aliases."""
    if (flow.w != 'W01' or getattr(flow, 'client', None) != 'agy'
            or 'generatecontent' not in path.lower() or not rec.get('delivery_window')
            or rec.get('receipt_only')):
        return
    names = []
    groups = packet.get('tools', [])
    if not isinstance(groups, list):
        return
    for group in groups:
        if not isinstance(group, dict):
            return
        fields = [k for k in ('functionDeclarations', 'function_declarations') if k in group]
        if len(fields) != 1 or not isinstance(group[fields[0]], list) or set(group) != set(fields):
            return
        for fn in group[fields[0]]:
            if not isinstance(fn, dict) or not isinstance(fn.get('name'), str):
                return
            names.append(fn['name'])
    rec['delivery_declarations'] = names
    # The workflow can remove an earlier request for forced tool use when
    # changing phases. Record both the earlier request and the final state.
    if 'toolConfig' in packet or 'tool_config' in packet:
        return
    if 'pending_choice' in rec:
        rec['earlier_pending_choice'] = rec.pop('pending_choice')
    rec['delivery_choice'] = 'unset'
    if names != ['native_delivery']:
        return
    syskeys = [k for k in ('systemInstruction','system_instruction') if k in packet]
    if len(syskeys) != 1 or not isinstance(packet[syskeys[0]], dict):
        return
    parts = packet[syskeys[0]].get('parts')
    if not isinstance(parts, list) or not parts:
        return
    # Do not rewrite prior calls, responses, signatures or tool configuration.
    tip = {'text': '本轮工具声明仅含 native_delivery。历史 read_file 是先前调用或工具回执的读取记录，不能用它推断本轮可用工具。材料不足时如实说明。'}
    if tip not in parts:
        parts.append(tip)
    rec['delivery_inventory_shown'] = True


def constrain(flow,packet,path,ctx,rec,balance):
 if flow.w not in ('W01','W05'):return
 _record_delivery_tools(flow, packet, path, rec)
 rec['chat_tool_bindings_restored']=restore(packet,flow.d)
 if flow.w=='W01':show_native_phase(flow,packet,path,rec)
 if (flow.w=='W01' and rec.get('delivery_window') is True
     and not rec.get('receipt_only') and ctx and rec.get('native_phase')):
  from native_catalog import closing_origin
  source=closing_origin(flow,ctx,rec)
  if source:
   ctx.setdefault('closing_origin',{})[source['request']]=source
   rec['closing_origin']=dict(origin=source['origin'],count=len(source['payloads']))
 if rec.get('receipt_only'):
  short_ack(packet,path,flow.d,rec)
  verified_chat_receipt(flow,packet,path,rec)
 elif flow.w=='W05'and path.endswith('/chat/completions'):
  ops=packet.get('tools')or []
  if len(ops)==1 and ops[0].get('function',{}).get('name')=='native_delivery':
   packet['tool_choice']={'type':'function','function':{'name':'native_delivery'}}
   rec['must_finish_delivery']=True


# SPDX-License-Identifier: MulanPSL-2.0
"""W01 phase visibility. This code never adds a tool, alters a result, or forces a call."""

def _inventory(packet, path):
    if not isinstance(packet,dict) or not isinstance(path,str):
        return None
    tools=packet.get('tools')
    if type(tools) is not list or not tools or not all(type(t) is dict for t in tools):
        return None
    if path.endswith('/chat/completions'):
        if any(t.get('type')!='function' or not isinstance(t.get('function'),dict) for t in tools):
            return None
        names=[t['function'].get('name') for t in tools]
    elif path.endswith('/messages'):
        names=[t.get('name') for t in tools]
    elif path.endswith('/responses'):
        if len(tools)!=1 or tools[0].get('name')!='mcp__workspace':
            return None
        entries=tools[0].get('tools')
        if type(entries) is not list or any(type(t) is not dict for t in entries):
            return None
        names=[t.get('name') for t in entries]
    elif 'generatecontent' in path.lower():
        names=[]
        for group in tools:
            fields=[k for k in ('functionDeclarations','function_declarations') if k in group]
            if len(fields)!=1 or set(fields)!=set(group):
                return None
            entries=group[fields[0]]
            if type(entries) is not list or any(type(t) is not dict for t in entries):
                return None
            names.extend(t.get('name') for t in entries)
    else:
        return None
    if (not all(type(k) is str and k for k in names) or len(set(names))!=len(names)
            or 'native_delivery' not in names):
        return None
    return names

def _system_slot(packet,path):
    if path.endswith('/responses'):
        return packet,'instructions'
    if path.endswith('/messages'):
        value=packet.get('system')
        if isinstance(value,str):return packet,'system'
    elif path.endswith('/chat/completions'):
        records=packet.get('messages')
        if type(records) is not list:return None
        roles=[m for m in records if isinstance(m,dict) and m.get('role')=='system']
        if not roles:return None
        target=roles[-1]
        value=target.get('content')
        if isinstance(value,str):return target,'content'
    else:
        keys=[k for k in ('systemInstruction','system_instruction') if k in packet]
        if len(keys)!=1 or type(packet[keys[0]]) is not dict:return None
        value=packet[keys[0]].get('parts')
    if type(value) is list and value and isinstance(value[-1],dict) and value[-1].get('type','text')=='text':
        return value[-1],'text'
    return None

def show_native_phase(flow,packet,path,rec):
    """Describe availability from the *final* request after role, budget and receipt gates."""
    import hashlib
    if (getattr(flow,'w',None)!='W01' or rec.get('receipt_only') or rec.get('remaining_role_files', [] if getattr(flow,'enabled',True) is False else None)!=[]
            or type(rec.get('delivery_window')) is not bool or 'native_phase' in rec):
        return
    names=_inventory(packet,path)
    if not names:return
    end=rec['delivery_window']
    if end:
        if names!=['native_delivery']:return
        phase='delivery'
        text='当前可调用的工具只有 native_delivery。早先的读取操作已经结束。材料足够时一次提交完整 edits 和 report。缺少关键材料时如实说明。'
    else:
        if 'source_view' not in names:return
        phase='source'
        text=('当前工具定义中有 source_view 和 native_delivery。早先的文件工具记录不能说明这两个操作是否可用。'
              '项目由检索工具提供。仅对尚缺的原文调用 source_view，材料齐全时用 native_delivery 提交。')
    if path.endswith('/responses'):
        text+=' 使用 mcp__workspace 中的原工具名。'
    slot=_system_slot(packet,path)
    if not slot:return
    target,field=slot
    before=target.get(field)
    if not isinstance(before,str) or not before.strip():return
    if end and rec.get('delivery_inventory_shown'):
        text=''  # Existing verified Gemini final delivery notice.
    after=before+'\n'+text if text else before
    digest=lambda data:hashlib.sha256(data.encode('utf8')).hexdigest()
    target[field]=after
    rec['native_phase']=dict(stage=phase,tools=sorted(names),before=digest(before),after=digest(after),
                             note_bytes=len(text.encode('utf8')))



def verified_chat_receipt(flow, packet, path, rec):
    """Ask for a JSON object at the Chat source only after a bound file delivery.
    Do not create, modify or interpret an answer. Fail closed on any mismatch.
    """
    if (flow.w != 'W01' or flow.client != 'zcode' or not path.endswith('/chat/completions')
            or rec.get('receipt_only') is not True or rec.get('session') != flow.sid or not flow.sid):
        return
    try:
        _format_completed_read(flow, packet, rec)
    except (OSError, AttributeError, KeyError, TypeError, ValueError, IndexError, RecursionError, OverflowError):
        return


def _format_completed_read(flow, packet, rec):
    import hashlib
    from pathlib import Path
    from return_context import _unique, _load_receipt, ticket
    from source_transport import _unwrap

    if (packet.get('model') != 'cannbot/deepseek-v4.1-flash'
            or packet.get('reasoning_effort') != 'high' or packet.get('thinking') != {'type':'enabled'}
            or any(k in packet for k in ('tools', 'tool_choice', 'response_format', 'functions', 'function_call'))
            or 'bound_chat_receipt' in rec or type(rec.get('case_remaining')) is not int):
        return
    root = Path(flow.d)
    if (not root.is_absolute() or root.resolve() != root or (root/'delivery.json').exists()
            or root.parents[1].name != 'zcode'):
        return
    identity = _load_receipt(root/'receipt.json',root)
    if any(identity.get(k) != v for k,v in dict(client='zcode', assessment='W01', session_id=flow.sid,
            attempt_id=root.name, run_id=root.parent.name, execution_status='STARTED').items()):
        return
    history = packet['messages']
    if not isinstance(history,list) or len(history) < 4 or len(history)>64:
        return
    if not any(m.get('role') in ('developer','system') and 'json' in str(m.get('content','')).casefold() for m in history):
        return
    # Extra plain-text client notices must remain in the request. Never move a tool,
    # treat a subsequent operation as a receipt, or drop the user's instruction.
    ops = [i for i,m in enumerate(history) if m.get('role') in ('assistant','tool') or m.get('tool_calls') or m.get('function_call')]
    if len(ops)!=2 or ops[1]!=ops[0]+1 or not any(m.get('role')=='user' for m in history[:ops[0]]):
        return
    for i,m in enumerate(history):
        if i in ops:
            continue
        if m.get('role') not in ('user','system','developer') or m.get('tool_call_id'):
            return
        value=m.get('content')
        if not (isinstance(value,str) or (isinstance(value,list) and value and all(
                part.get('type')=='text' and isinstance(part.get('text'),str) for part in value))):
            return
    call, reply=history[ops[0]:ops[1]+1]
    if call.get('role')!='assistant' or reply.get('role')!='tool' or call.get('content') not in (None,''):
        return
    entry,=call['tool_calls']
    token=entry['id']
    if (not isinstance(token,str) or not token or reply.get('tool_call_id')!=token or entry.get('type')!='function'
            or entry['function'].get('name')!='native_delivery' or reply.get('tool_calls') or reply.get('function_call')):
        return
    directory=root/'preflight'
    if directory.resolve()!=directory or directory.is_symlink() or not directory.is_dir():
        return
    for folder in directory.iterdir():
        if folder.is_symlink() or not folder.is_dir() or folder.resolve()!=folder:
            return
        if any(f.is_symlink() or f.resolve()!=f for f in folder.iterdir()):
            return
        if any(f.is_symlink() or f.resolve()!=f for f in (folder/'patches').glob('*.patch')):
            return
    cert=ticket(root)
    if not cert:
        return
    key=cert['check_id']
    folder=root/'preflight'/key
    members=[folder/'report.json',folder/'draft.txt',folder/'report.md',*sorted((folder/'patches').glob('*.patch'))]
    if any(p.is_symlink() or p.resolve()!=p or not p.is_file() for p in members):
        return
    draft=_load_receipt(folder/'draft.txt',root)
    link=_load_receipt(root/'tool-map'/(key+'.json'),root)
    if (link['name']!='native_delivery' or link['arguments']!=draft or
            not link['host_file'].replace('\\','/').endswith('/lab/review-'+key+'.json')):
        return
    if json.loads(entry['function']['arguments'],object_pairs_hook=_unique)!=draft:
        return
    original,echo=rec['tools'][-2:]
    raw,=original['tool_calls']
    if (original.get('role')!='assistant' or raw['id']!=token or raw['function']['name']!='Read' or echo!=reply
            or json.loads(raw['function']['arguments'],object_pairs_hook=_unique)!={'file_path':link['host_file']}):
        return
    encode=lambda obj:json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
    decoded=_unwrap('zcode',reply['content'])
    if not decoded or encode(json.loads(decoded,object_pairs_hook=_unique))!=encode(cert):
        return
    prior,=[p for p in (_load_receipt(f,root) for f in root.glob('wire-*.json')) if token in p.get('calls',[])]
    if (prior['session']!=flow.sid or prior['status']!=200 or prior.get('error') or prior.get('receipt_only')
            or prior['calls']!=[token] or prior['draft_checks']!=[key] or prior['end']>rec['start']):
        return
    before=encode(history)
    changed=dict(packet,response_format=dict(type='json_object'))
    estimate=len(encode(changed))+4096+96*len(history)
    if estimate>rec['case_remaining']:
        return
    fact=dict(schema='json_object',call=token,request=prior['controller_request'],check=key,
        messages=hashlib.sha256(before).hexdigest(),receipt=hashlib.sha256((folder/'report.json').read_bytes()).hexdigest(),
        trailing=len(history)-1-ops[-1],remaining=rec['case_remaining'],local_minimum=estimate)
    packet['response_format']=changed['response_format']
    rec['bound_chat_receipt']=fact
