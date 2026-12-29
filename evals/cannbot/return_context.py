"""Remove only redundant assistant reasoning metadata on a completed tool return.
The actual transmittable messages, system instructions, file content, tool calls,
call IDs, user task and reply parameters are never substituted or synthesized.
"""
from pathlib import Path
import json,hashlib,re

def _digest(raw):
    return hashlib.sha256(raw).hexdigest()

def _unique(pairs):
    obj={}
    for k,v in pairs:
        if k in obj:raise ValueError('ambiguous JSON')
        obj[k]=v
    return obj

def ticket(d):
    records=sorted((d/'preflight').glob('*/report.json'),key=lambda p:p.stat().st_mtime_ns)
    if not records:return None
    p=records[-1];h=json.loads(p.read_bytes(),object_pairs_hook=_unique)
    if h.get('ready')is not True or h.get('apply_ok')is not True:return None
    if not re.fullmatch('[a-f0-9]{12}',p.parent.name)or p.parent.name!=h.get('check_id'):return None
    parts=[_digest(f.read_bytes())for f in sorted((p.parent/'patches').glob('*.patch'))]
    if not parts or parts!=h.get('ordered_sha256'):return None
    for name,key in [('report.md','report_sha256'),('draft.txt','draft_sha256')]:
        if _digest((p.parent/name).read_bytes())!=h.get(key):return None
    return h

def bounded(body,folder,record):
    data=json.loads(body,object_pairs_hook=_unique)
    history=data.get('messages')
    if data.get('tools') or type(history)is not list or len(history)<3:return body
    if not any(m.get('role')=='user'for m in history):return body
    prior,reply=history[-2:]
    if prior.get('role')!='assistant'or reply.get('role')!='tool':return body
    calls=prior.get('tool_calls')
    if type(calls)is not list or len(calls)!=1 or not calls[0].get('id')or calls[0]['id']!=reply.get('tool_call_id'):return body
    if not isinstance(prior.get('reasoning_content'),str)or not prior['reasoning_content']:return body
    try:h=ticket(Path(folder))
    except (OSError,ValueError):return body
    if not h:return body
    content=reply.get('content')
    if not isinstance(content,str):return body
    if h['check_id']not in content or h['draft_sha256']not in content or h['report_sha256']not in content:return body
    if any(d not in content for d in h['ordered_sha256']):return body
    removed=prior.pop('reasoning_content')
    new=json.dumps(data,ensure_ascii=False,separators=(',',':')).encode()
    if len(new)>=len(body):return body
    record.update(terminal_compaction=dict(original_bytes=len(body),transmitted_bytes=len(new),
                   prior_metadata_bytes=len(removed.encode()),ticket=h['check_id'],tool_call=calls[0]['id'],
                   original_sha256=_digest(body),projection_sha256=_digest(new)))
    return _format_short_receipt(new,folder,record)


def _load_receipt(path,root):
    if path.is_symlink() or not path.resolve().is_relative_to(root) or not path.is_file() or path.stat().st_size>2**22:
        raise ValueError('receipt not an isolated file')
    return json.loads(path.read_bytes(),object_pairs_hook=_unique)



def _converted_high(root, client, prior, key, tool_name):
    """Bind the Messages/Responses projection to the registered high-thinking route.

    The verified converter can omit the Chat thinking field. Only an already
    observed high-thinking W01 turn in this session may restore it. No decision
    about identity, time or token eligibility is delegated to this helper.
    """
    expected = {'claude':('/v1/messages','native_delivery','thinking_tokens'),
                'codex':('/v1/responses','mcp__workspace__native_delivery','reasoning_tokens')}
    if client not in expected or root.parents[2].name!='results':
        return False
    route, operation, field = expected[client]
    if (prior.get('path')!=route or prior.get('sent_effort')!='high' or tool_name!=operation
            or prior.get('calls')!=[key] or prior.get('missing_usage_frame') is not False):
        return False
    batch=root.parents[3]
    policy=batch/'revisions/base/identity-authorization.json'
    if policy.resolve()!=policy:
        return False
    permit=_load_receipt(policy,batch)
    locked=_load_receipt(batch/'registration.json',batch)
    if locked['frozen'][policy.relative_to(batch).as_posix()]!=_digest(policy.read_bytes()):
        return False
    model=permit.get('requested')
    if (permit.get('scope')!='W01' or permit.get('provider')!='cannbot' or permit.get('high')is not True
            or permit.get('thinking')is not True or permit.get('allowed_fallback')is not False
            or model!='cannbot/deepseek-v4.1-flash' or prior.get('model')!=model or prior.get('models')!=[model]):
        return False
    raw=prior.get('usage_raw',{})
    amount=raw.get('output_tokens_details',{}).get(field)
    counts=(raw.get('input_tokens'),raw.get('output_tokens'))
    return (all(type(x)is int and x>0 for x in (*counts,amount))
            and amount<=counts[1] and list(counts)==prior.get('response_tokens'))

def _bound_review(body,folder,record):
    """Fail closed for incomplete, unbound or ambiguous draft/feedback exchanges.
    No completion, answer, approval or provider usage may be inferred from this projection.
    """
    from source_transport import _unwrap
    root=Path(folder)
    if not root.is_absolute() or root.resolve()!=root or (root/'delivery.json').exists():return
    if root.name!=record['aid'] or root.parent.name!=record['rid']:return
    reg=_load_receipt(root/'receipt.json',root)
    if any(reg.get(k)!=record[v]for k,v in [('session_id','session'),('attempt_id','aid'),('run_id','rid')]):return
    if reg['assessment']!='W01' or reg['execution_status']!='STARTED' or reg['client']!=root.parents[1].name:return
    if not isinstance(record.get('remaining'),int) or record['remaining']<2048:return
    if _load_receipt(root/'source-closed.json',root)['session']!=record['session']:return
    paths=sorted((root/'preflight').glob('*/report.json'),key=lambda t:t.stat().st_mtime_ns)
    if not paths or len(paths)>24:return
    reports=[_load_receipt(p,root)for p in paths]
    if any(v.get('ready')is not False for v in reports):return
    p=paths[-1];review=reports[-1];check=review.get('check_id','')
    if p.parent.name!=check or not re.fullmatch('[a-f0-9]{12}',check):return
    if not review.get('error')or not review.get('warnings')or not re.fullmatch('[a-f0-9]{64}',review.get('review_patch','')):return
    if not all(type(w)is dict and w.get('level')=='warning' and w.get('code')for w in review['warnings']):return
    path=p.with_name('draft.txt')
    draft=_load_receipt(path,root)
    if _digest(path.read_bytes())!=review.get('draft_sha256')or type(draft)is not dict:return
    if not isinstance(draft.get('report'),str) or not draft['report'].strip() or not draft.get('edits'):return
    packet=json.loads(body,object_pairs_hook=_unique)
    history=packet.get('messages')
    if packet.get('model')!='deepseek-v4.1-flash' or packet.get('reasoning_effort')!='high':return
    reassert='thinking' not in packet
    if reassert:
        if reg['client'] not in ('claude','codex') or any(k in packet for k in ('reasoning','chat_template_kwargs','enable_thinking','thinking_budget')):return
    elif packet.get('thinking',{}).get('type')!='enabled':return
    if type(history)is not list or len(history)<3 or not any(m.get('role')=='user'for m in history):return
    allowed={'native_delivery','mcp__workspace__native_delivery'}
    tools=packet.get('tools')
    if type(tools)is not list or len(tools)!=1 or tools[0].get('type')!='function':return
    tool=tools[0].get('function',{})
    if tool.get('name')not in allowed or not {'edits','report'}<=set(tool.get('parameters',{}).get('required',[])):return
    prior,reply=history[-2:]
    if prior.get('role')!='assistant' or reply.get('role')!='tool':return
    calls=prior.get('tool_calls')
    if not isinstance(calls,list)or len(calls)!=1 or calls[0].get('type')!='function':return
    token=calls[0].get('id')
    if not isinstance(token,str)or not token or reply.get('tool_call_id')!=token:return
    fn=calls[0].get('function')
    if fn.get('name')!=tool['name']or not isinstance(fn.get('arguments'),str):return
    args=json.loads(fn['arguments'],object_pairs_hook=_unique)
    if json.dumps(args,sort_keys=True,allow_nan=False)!=json.dumps(draft,sort_keys=True,allow_nan=False):return
    client=reg['client'];host=None
    if client!='codex':
        meta=_load_receipt(root/'tool-map'/(check+'.json'),root)
        host=meta.get('host_file','').replace('\\','/')
        if not host.endswith('/lab/review-'+check+'.json')or meta.get('name')!='native_delivery' or meta.get('arguments')!=args:return
    proof=reply.get('content')
    if type(proof)is list:
        if len(proof)!=1 or proof[0].get('type')!='text':return
        proof=proof[0]['text']
    if not isinstance(proof,str):return
    if client=='codex':
        proof=re.sub(r'^Wall time: [0-9]+(?:[.][0-9]+)? seconds\nOutput:\n?(?=\{)','',proof)
    evidence=_unwrap(client,proof,host)
    if not evidence:return
    captured=json.loads(evidence,object_pairs_hook=_unique)
    if json.dumps(captured,sort_keys=True,allow_nan=False)!=json.dumps(review,sort_keys=True,allow_nan=False):return
    witness=[]
    for source in root.glob('wire-*.json'):
        issued=_load_receipt(source,root)
        if token in issued.get('calls',[]):witness.append(issued)
    if len(witness)!=1:return
    prior_wire=witness[0]
    if prior_wire['session']!=record['session'] or prior_wire['status']!=200 or prior_wire.get('error'):return
    if not prior_wire.get('delivery_window') or prior_wire.get('receipt_only') or prior_wire['end']>record['start']:return
    if client!='codex'and prior_wire.get('draft_checks')!=[check]:return
    if reassert:
        if not _converted_high(root, client, prior_wire, token, tool['name']):return
        packet['thinking']={'type':'enabled'}
    if type(prior.get('reasoning_content'))is not str or not prior['reasoning_content']:return
    # Only the duplicate metadata from the immediately preceding tool invocation
    # may be omitted. Keep every content block, instruction, call and tool result.
    field=prior.pop('reasoning_content')
    outbound=json.dumps(packet,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
    if len(outbound)>=len(body):return
    restored=json.loads(outbound,object_pairs_hook=_unique)
    if reassert and restored.pop('thinking')!={'type':'enabled'}:return
    restored['messages'][-2]['reasoning_content']=field
    if restored!=json.loads(body,object_pairs_hook=_unique):return
    return outbound,dict(check_id=check,prior_request=prior_wire['controller_request'],call=token,
        explicit_thinking_restored=reassert,
        draft_sha256=review['draft_sha256'],review_sha256=_digest(p.read_bytes()),
        original_bytes=len(body),transmitted_bytes=len(outbound),omitted_metadata_bytes=len(field.encode()),
        original_sha256=_digest(body),projection_sha256=_digest(outbound))



def _refused_read_group(body,folder,record):
    """Compact redundant reasoning metadata after a *real* closed read rejection.

    Invoked only after the ordinary admission failed. Never change source
    evidence, content, tool arguments or the distinction between a refused
    operation and a successful read. No fabricated call, result or score.
    """
    from source_transport import _unwrap
    root=Path(folder)
    if (not root.is_absolute() or root.resolve()!=root or root.name!=record['aid']
            or root.parent.name!=record['rid'] or root.parents[2].name!='results'
            or (root/'delivery.json').exists() or (root/'preflight').exists()
            or type(record.get('remaining'))is not int or record['remaining']<2048):
        return
    client=root.parents[1].name
    route={'claude':'/v1/messages','opencode':'/v1/chat/completions','dsh':'/v1/chat/completions','zcode':'/v1/chat/completions'}
    if client not in route:
        return
    reg=_load_receipt(root/'receipt.json',root)
    if any(reg.get(k)!=v for k,v in dict(client=client,assessment='W01',execution_status='STARTED',
             session_id=record['session'],attempt_id=record['aid'],run_id=record['rid']).items()):
        return
    gate=_load_receipt(root/'source-closed.json',root)
    if gate.get('reason')!='source_view no longer offered' or gate.get('session')!=record['session']:
        return
    wires=[_load_receipt(f,root) for f in root.glob('wire-*.json')]
    prior,=[w for w in wires if w['controller_request']==gate['request']]
    if (prior['session']!=record['session'] or prior['status']!=200 or prior.get('error')
            or prior.get('delivery_window')is not True or prior.get('receipt_only') or prior.get('role_stage_only')
            or prior.get('draft_checks') or prior.get('path')!=route[client] or prior.get('tool_names')!=['native_delivery']
            or prior.get('sent_effort')!='high' or prior.get('missing_usage_frame')is not False
            or not prior['end']<=record['start'] or prior['end']!=max(w['end']for w in wires)):
        return
    ids=prior['calls']
    keys=prior['source_lookups']
    if not (isinstance(ids,list)and isinstance(keys,list)and 1<=len(ids)<=6
            and len(ids)==len(set(ids))==len(keys)==len(set(keys))):
        return
    if any(not isinstance(v,str)or not v or len(v)>180 for v in ids):
        return
    if any(w is not prior and set(w.get('calls',[])) & set(ids) for w in wires):
        return
    # Previously recorded high-effort native turn and frozen W01 route are mandatory.
    batch=root.parents[3]
    path=batch/'revisions/base/identity-authorization.json'
    if path.resolve()!=path:return
    authorization=_load_receipt(path,batch)
    frozen=_load_receipt(batch/'registration.json',batch)['frozen']
    if frozen[path.relative_to(batch).as_posix()]!=_digest(path.read_bytes()):return
    model=authorization.get('requested')
    if (model!='cannbot/deepseek-v4.1-flash' or authorization.get('scope')!='W01' or authorization.get('provider')!='cannbot'
            or authorization.get('high')is not True or authorization.get('thinking')is not True
            or authorization.get('allowed_fallback')is not False or prior['model']!=model or prior['models']!=[model]):
        return
    raw=prior['usage_raw']
    if client=='claude':
        usage=(raw['input_tokens'],raw['output_tokens'],raw['output_tokens_details']['thinking_tokens'])
    else:
        usage=(raw['prompt_tokens'],raw['completion_tokens'],raw['completion_tokens_details']['reasoning_tokens'])
    if not all(type(v)is int and v>0 for v in usage) or usage[2]>usage[1] or list(usage[:2])!=prior['response_tokens']:
        return
    packet=json.loads(body,object_pairs_hook=_unique)
    if (packet.get('model')!='deepseek-v4.1-flash' or packet.get('reasoning_effort')!='high'
            or ('thinking'in packet and packet['thinking']!={'type':'enabled'})
            or any(k in packet for k in ('reasoning','chat_template_kwargs','enable_thinking','thinking_budget','functions','tool_choice'))):
        return
    tool,=packet['tools']
    if (tool['type']!='function' or tool['function']['name']!='native_delivery'
            or not {'edits','report'}<=set(tool['function']['parameters']['required'])):
        return
    history=packet['messages']
    if not isinstance(history,list) or len(history)<len(ids)+2 or not any(m.get('role')=='user' for m in history):
        return
    head=-1-len(ids)
    last=history[head]
    if last.get('role')!='assistant' or last.get('content')not in ('',None) or len(last['tool_calls'])!=len(ids):
        return
    if {x['id']for x in last['tool_calls']}!=set(ids):return
    if any(x.get('tool_call_id')in ids or any(y.get('id')in ids for y in x.get('tool_calls',[])) for x in history[:head]):
        return
    encode=lambda x:json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
    rejected={}
    for key in keys:
        if not re.fullmatch('[a-f0-9]{12}',key):return
        evt=_load_receipt(root/'lookups'/(key+'.json'),root)
        link=_load_receipt(root/'tool-map'/(key+'.json'),root)
        host=link['host_file'].replace('\\','/')
        if (not host.endswith('/lab/review-'+key+'.json') or link['name']!='source_view'
                or evt.get('declined')is not True or encode(evt['request'])!=encode(link['arguments'])
                or type(evt['request'])is not dict or not evt['request']
                or evt['response']!={'error':'source_view is closed for this delivery. No source was read. Rely only on previously verified evidence. Do not guess edits.'}
                or evt['view_sha256']!=_digest(encode(evt['response']))):
            return
        args=encode(evt['request'])
        if args in rejected:return
        rejected[args]=(key,host,evt['response'])
    pairs=[]
    replies=history[head+1:]
    if {m.get('tool_call_id')for m in replies}!=set(ids):return
    for call in last['tool_calls']:
        entry=call['function']
        if call['type']!='function' or entry['name']!='source_view':return
        args=json.loads(entry['arguments'],object_pairs_hook=_unique)
        key,host,original=rejected.pop(encode(args))
        reply,=[m for m in replies if m['tool_call_id']==call['id']]
        if reply.get('role')!='tool' or reply.get('tool_calls'):return
        value=reply.get('content')
        if isinstance(value,list):
            block,=value
            if block.get('type')!='text':return
            value=block['text']
        text=_unwrap(client,value,host)
        if not text or encode(json.loads(text,object_pairs_hook=_unique))!=encode(original):return
        pairs.append((call['id'],key))
    if rejected:return
    meta=last.get('reasoning_content')
    if type(meta)is not str or not meta.strip():return
    del last['reasoning_content']
    added='thinking'not in packet
    if added:packet['thinking']={'type':'enabled'}
    projected=json.dumps(packet,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
    if len(projected)>=len(body):return
    restored=json.loads(projected,object_pairs_hook=_unique)
    if added and restored.pop('thinking')!={'type':'enabled'}:return
    restored['messages'][head]['reasoning_content']=meta
    if encode(restored)!=encode(json.loads(body,object_pairs_hook=_unique)):return
    return projected,dict(prior_request=prior['controller_request'],pairs=pairs,explicit_thinking_restored=added,
        omitted_metadata_bytes=len(meta.encode()),original_bytes=len(body),transmitted_bytes=len(projected),
        original_sha256=_digest(body),projection_sha256=_digest(projected))


def bounded_review(body,folder,record):
    try:
        result=_bound_review(body,folder,record)
        if result:
            new,audit=result
            record['advisory_projection']=audit
            return new
        retry=_refused_read_group(body,folder,record)
        if retry:
            projected,proof=retry
            record['closed_read_projection']=proof
            return projected
    except (AttributeError,KeyError,ValueError,TypeError,IndexError,RecursionError,OSError,UnicodeError,OverflowError):
        pass
    return body


def receipt_format(body,folder,record):
    """Request a JSON object only for an already committed W01 tool receipt.
    Binding comes from the original local files and echoed tool result. The model
    must still choose the field and copy its value. No response value is inserted.
    """
    try:
        root=Path(folder)
        if not root.is_absolute()or root.resolve()!=root or root.name!=record['aid']or root.parent.name!=record['rid']:return body
        reg=_load_receipt(root/'receipt.json',root)
        if reg['assessment']!='W01'or reg['execution_status']!='STARTED':return body
        if any(reg[k]!=record[v]for k,v in [('session_id','session'),('attempt_id','aid'),('run_id','rid')]):return body
        packet=json.loads(body,object_pairs_hook=_unique)
        if packet.get('model')!='deepseek-v4.1-flash' or packet.get('reasoning_effort')!='high':return body
        if packet.get('tools') or packet.get('tool_choice') or 'response_format'in packet or packet.get('functions'):return body
        messages=packet.get('messages')
        if type(messages)is not list or len(messages)<3:return body
        if not any(m.get('role')=='user' for m in messages):return body
        if not any(m.get('role') in ('developer','system') and 'json' in str(m.get('content','')).casefold()for m in messages):return body
        call,reply=messages[-2:]
        if call.get('role')!='assistant' or reply.get('role')!='tool':return body
        entries=call.get('tool_calls')
        if type(entries)is not list or len(entries)!=1:return body
        entry=entries[0];token=entry.get('id')
        if type(token)is not str or not token or reply.get('tool_call_id')!=token:return body
        if entry.get('function',{}).get('name') not in ('native_delivery','mcp__workspace__native_delivery','read_file'):return body
        h=ticket(root)
        if not h:return body
        result=reply.get('content')
        if type(result)is list:
            if len(result)!=1 or result[0].get('type')!='text':return body
            result=result[0]['text']
        if type(result)is not str or any(v not in result for v in [h['check_id'],h['draft_sha256'],h['report_sha256'],*h['ordered_sha256']]):return body
        if not any(v in result for v in ('"ready": true','"ready":true')):return body
        prior=[]
        for f in root.glob('wire-*.json'):
            source=_load_receipt(f,root)
            if token in source.get('calls',[]):prior.append(source)
        if len(prior)!=1 or prior[0]['session']!=record['session'] or prior[0]['status']!=200 or prior[0].get('error') or prior[0]['end']>record['start']:return body
        if reg['client']!='codex'and prior[0].get('draft_checks')!=[h['check_id']]:return body
        if entry['function']['name']=='read_file':
            if reg['client']!='agy':return body
            trace=_load_receipt(root/'tool-map'/(h['check_id']+'.json'),root)
            args=json.loads(entry['function']['arguments'],object_pairs_hook=_unique)
            if trace['name']!='native_delivery'or trace['host_file']!=args.get('Path'):return body
        packet['response_format']={'type':'json_object'}
        proposed=json.dumps(packet,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()
        # Leave the native request untouched when adding framing could crowd out
        # the initial minimum output. The unmodified admission routine decides fees.
        if len(proposed)+4096+96*len(messages)>record['remaining']:return body
        record['json_receipt_request']=dict(format='json_object',check_id=h['check_id'],
            call=token,prior_request=prior[0]['controller_request'],original_bytes=len(body),transmitted_bytes=len(proposed),
            original_sha256=_digest(body),projection_sha256=_digest(proposed))
        return proposed
    except (AttributeError,KeyError,ValueError,TypeError,IndexError,RecursionError,OSError,UnicodeError,OverflowError):return body


def _format_short_receipt(compact, folder, record):
    """Re-evaluate the JSON transport after a real Codex receipt became small enough.

    No new request or model content is generated. Do not consume even a single
    token of the original reply allowance to add this optional framing.
    """
    try:
        root = Path(folder)
        if root.resolve()!=root or root.parents[1].name!='codex' or root.parents[2].name!='results':
            return compact
        if any(k in record for k in ('json_receipt_request','advisory_projection','closed_read_projection')):
            return compact
        previous = record['terminal_compaction']
        if (previous['projection_sha256']!=_digest(compact) or previous['transmitted_bytes']!=len(compact)
                or previous['original_bytes']<=len(compact) or type(record.get('remaining'))is not int):
            return compact
        original = json.loads(compact,object_pairs_hook=_unique)
        if (original.get('reasoning_effort')!='high' or original.get('model')!='deepseek-v4.1-flash'
                or any(k in original for k in ('response_format','reasoning','enable_thinking',
                         'chat_template_kwargs','thinking_budget','functions','function_call','tool_choice'))
                or ('thinking'in original and original['thinking']!={'type':'enabled'})):
            return compact
        reg = _load_receipt(root/'receipt.json',root)
        if reg.get('client')!='codex':
            return compact
        probe = dict(record)
        proposal = receipt_format(compact,folder,probe)
        mark = probe.get('json_receipt_request')
        if proposal==compact or not mark or mark['format']!='json_object':
            return compact
        if (mark['check_id']!=previous['ticket'] or mark['call']!=previous['tool_call']
                or mark['original_sha256']!=previous['projection_sha256']):
            return compact
        # Apply the same conservative framing rule as the external guard.
        if len(proposal)+2048+96*len(original['messages'])+32768 > record['remaining']:
            return compact
        wires=[_load_receipt(f,root) for f in root.glob('wire-*.json')]
        prior,=[t for t in wires if t['controller_request']==mark['prior_request']]
        if prior['end']!=max(t['end']for t in wires) or prior.get('receipt_only') or prior.get('role_stage_only'):
            return compact
        message,reply=original['messages'][-2:]
        call,=message['tool_calls']
        fn=call['function']
        if (call.get('type')!='function' or 'reasoning_content' in message
                or not _converted_high(root,'codex',prior,mark['call'],fn['name'])):
            return compact
        stage=root/'preflight'/mark['check_id']
        draft=_load_receipt(stage/'draft.txt',root)
        proof=_load_receipt(stage/'report.json',root)
        def normalized(data):
            return json.dumps(data,sort_keys=True,ensure_ascii=False,allow_nan=False)
        if normalized(draft)!=normalized(json.loads(fn['arguments'],object_pairs_hook=_unique)):
            return compact
        result=re.sub(r'^Wall time: [0-9]+(?:[.][0-9]+)? seconds\nOutput:\n?(?=\{)','',reply['content'])
        if normalized(json.loads(result,object_pairs_hook=_unique))!=normalized(proof):
            return compact
        updated=json.loads(proposal,object_pairs_hook=_unique)
        if updated.pop('response_format')!={'type':'json_object'} or normalized(updated)!=normalized(original):
            return compact
        record['json_receipt_request']=mark
        return proposal
    except (AttributeError,KeyError,ValueError,TypeError,IndexError,RecursionError,OSError,UnicodeError,OverflowError):
        return compact


def tight_read(body, folder, record, output):
    """Offer an optional smaller replay when the unchanged reserve leaves <8k for delivery.

    Only the original rejected-read proof can qualify. This has no access to
    the budget ledger and never changes instruction text or client limits.
    """
    if (type(output)is not int or not 2048<=output<8192 or type(record)is not dict
            or type(record.get('remaining'))is not int or not 0<record['remaining']<=350000
            or any(k in record for k in ('advisory_projection','json_receipt_request',
                         'closed_read_projection','terminal_compaction'))):
        return
    try:
        verified = _refused_read_group(body,folder,record)
        if not verified:
            return
        smaller, proof = verified
        original=json.loads(body,object_pairs_hook=_unique)
        updated=json.loads(smaller,object_pairs_hook=_unique)
        count=len(original['messages'])+len(original['tools'])
        frame=2048+96*count
        if (len(body)+frame+output!=record['remaining'] or len(smaller)+frame+8192>record['remaining']
                or original.get('max_tokens')!=updated.get('max_tokens')
                or original.get('max_completion_tokens')!=updated.get('max_completion_tokens')):
            return
        for key in ('max_tokens','max_completion_tokens'):
            if key in original and (type(original[key])is not int or original[key]<8192):
                return
        # The original guard still re-serializes, limits and reserves the actual
        # chosen request, without charging twice. Retain the original envelope.
        proof.update(initial_max_output=output,initial_reserve=record['remaining'],framing_bytes=frame)
        return smaller, proof
    except (AttributeError,KeyError,ValueError,TypeError,IndexError,RecursionError,OSError,UnicodeError,OverflowError):
        return
