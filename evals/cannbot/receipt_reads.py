"""Strict file read evidence for W03, using each client's actual transport envelope.
Only transport delimiters/line numbers are removed. Never parse the contents
of a JSON source file to decide whether its bytes were read.
"""
import hashlib
import json
import re
from collections import Counter

def digest(b):
    return hashlib.sha256(b).hexdigest()

def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())

def _ids_ok(value):
    return isinstance(value, list) and bool(value) and all(_nonempty(item) for item in value)

def valid_receiver(incoming, sid):
    """Pending receivers may omit completion metadata, but supplied fields must be valid."""
    if not _nonempty(sid) or not isinstance(incoming, dict) or incoming.get('session') != sid:
        return False
    start = incoming.get('start')
    if not _nonempty(start):return False
    if 'end' in incoming and (not _nonempty(incoming['end']) or incoming['end'] < start):return False
    if 'controller_request' in incoming and not _nonempty(incoming['controller_request']):return False
    if 'message_ids' in incoming and not _ids_ok(incoming['message_ids']):return False
    if incoming.get('error') or ('status' in incoming and incoming['status'] != 200):return False
    return True

def origin_for(prior, token, sid, incoming):
    """Find exactly one occurrence, including occurrences in invalid origin records."""
    if not _nonempty(token) or not valid_receiver(incoming, sid) or not isinstance(prior, (list, tuple)):
        return None
    found = None
    for row in prior:
        if not isinstance(row, dict):return None
        if not _nonempty(row.get('session')):return None
        if row['session'] != sid:continue
        calls = row.get('calls')
        if not isinstance(calls, list) or not all(_nonempty(call) for call in calls):return None
        count = calls.count(token)
        if count:
            if count != 1 or found is not None:return None
            found = row
    if found is None:return None
    row = found
    start, end, request = row.get('start'), row.get('end'), row.get('controller_request')
    raw = row.get('raw_gateway_response_sha256')
    if (row.get('status') != 200 or row.get('error') or not _nonempty(request)
            or not _ids_ok(row.get('message_ids')) or not _nonempty(start) or not _nonempty(end)
            or not start <= end <= incoming['start'] or not isinstance(raw, str)
            or not re.fullmatch('[0-9a-f]{64}', raw)):
        return None
    if incoming.get('controller_request') == request:return None
    return row

def unique_tool_pair(client, messages, token):
    """Count IDs even on malformed or wrongly attributed native events."""
    if not isinstance(messages, list):return False
    calls = replies = 0
    for row in messages:
        if not isinstance(row, dict):continue
        if client == 'codex':
            calls += row.get('type') == 'function_call' and row.get('call_id') == token
            replies += row.get('type') == 'function_call_output' and row.get('call_id') == token
        elif client == 'agy':
            for item in row.get('parts') if isinstance(row.get('parts'),list) else ():
                if not isinstance(item,dict):continue
                op, rep = item.get('functionCall'), item.get('functionResponse')
                calls += isinstance(op,dict) and op.get('id') == token
                replies += isinstance(rep,dict) and rep.get('id') == token
        elif client == 'claude':
            for item in row.get('content') if isinstance(row.get('content'),list) else ():
                if not isinstance(item,dict):continue
                calls += item.get('type') == 'tool_use' and item.get('id') == token
                replies += item.get('type') == 'tool_result' and item.get('tool_use_id') == token
        else:
            for item in row.get('tool_calls') if isinstance(row.get('tool_calls'),list) else ():
                calls += isinstance(item,dict) and item.get('id') == token
            replies += row.get('role') == 'tool' and row.get('tool_call_id') == token
    return calls == replies == 1

def _json_unique(pairs):
    out = {}
    for k,v in pairs:
        if k in out:
            raise ValueError("duplicate argument")
        out[k] = v
    return out

def read_pairs(client, messages):
    """Match one unambiguous, ordered read invocation and response per ID."""
    calls, replies, call_count, reply_count = {}, {}, Counter(), Counter()
    allowed = {'opencode':'read','dsh':'read','kimi':'Read','zcode':'Read',
               'claude':'Read','codex':'read_file','agy':'read_file'}
    path_key = {'opencode':'filePath','dsh':'file_path','kimi':'path','zcode':'file_path',
                'claude':'file_path','codex':'path','agy':'Path'}
    if client not in allowed or not isinstance(messages, (list, tuple)):
        return
    def call(token, verb, args, ok=True):
        if not isinstance(token,str) or not token:
            return
        call_count[token]+=1
        if not ok or verb!=allowed[client]:
            return
        if isinstance(args,str):
            try:args=json.loads(args,object_pairs_hook=_json_unique)
            except (ValueError,RecursionError):return
        if not isinstance(args,dict):
            return
        if not all(isinstance(k,str) for k in args):return
        paths=[k for k in args if k.casefold() in ('file_path','filepath','path','absolutepath','targetfile','uri','file')]
        if paths!=[path_key[client]] or not isinstance(args[paths[0]],str):
            return
        calls[token]=args[paths[0]].replace('\\','/')
    def result(token,value,ok):
        if not isinstance(token,str)or not token:
            return
        reply_count[token]+=1
        if token in calls and ok:
            replies[token]=value
    for record in messages:
        if not isinstance(record,dict):
            continue
        if client=='codex':
            if record.get('type')=='function_call':
                call(record.get('call_id'),record.get('name'),record.get('arguments'),record.get('namespace')=='mcp__workspace')
            elif record.get('type')=='function_call_output':
                result(record.get('call_id'),record.get('output'),not record.get('is_error'))
        elif client=='agy':
            for item in record.get('parts',[]) if isinstance(record.get('parts'),list) else ():
                if not isinstance(item,dict):continue
                op=item.get('functionCall')
                if isinstance(op,dict):
                    call(op.get('id'),op.get('name'),op.get('args'),record.get('role')=='model')
                rep=item.get('functionResponse')
                if isinstance(rep,dict):
                    result(rep.get('id'),rep.get('response'),rep.get('name')==allowed[client] and record.get('role')=='model')
        elif client=='claude':
            for item in record.get('content',[]) if isinstance(record.get('content'),list) else ():
                if not isinstance(item,dict):continue
                if item.get('type')=='tool_use':
                    call(item.get('id'),item.get('name'),item.get('input'),record.get('role')=='assistant')
                if item.get('type')=='tool_result':
                    result(item.get('tool_use_id'),item.get('content'),record.get('role')=='user'and not item.get('is_error'))
        else:
            for op in record.get('tool_calls',[]) if isinstance(record.get('tool_calls'),list) else ():
                if not isinstance(op,dict):continue
                if not isinstance(op.get('function'),dict):
                    call(op.get('id'),None,None,False)
                    continue
                spec=op['function']
                call(op.get('id'),spec.get('name'),spec.get('arguments'),record.get('role')=='assistant' and op.get('type')=='function')
            if record.get('role')=='tool':
                result(record.get('tool_call_id'),record.get('content'),not record.get('is_error'))
    for key,payload in replies.items():
        if call_count[key]==reply_count[key]==1:
            yield key,calls[key],payload

def _exact_path(request,job,name):
    if not isinstance(name,str) or not isinstance(request,str) or '\\' in name or ':' in name:
        return False
    if any(x in ('','.','..') for x in name.split('/')):
        return False
    prefix=str(job).replace('\\','/').rstrip('/')
    rel='fixture/revisions/v2/'+name
    return request.replace('\\','/') in (rel,prefix+'/'+rel)

def _matches(client,body,job,name,src):
    if client=='codex':
        if not isinstance(body,list)or len(body)!=2 or not all(isinstance(row,dict) and row.get('type')=='input_text'for row in body):
            return False
        if not re.fullmatch(r'Wall time: [0-9]+(?:\.[0-9]+)? seconds\nOutput:',str(body[0].get('text',''))):
            return False
        return body[1].get('text')==src
    # Other CLIs render a text file. These bindings do not claim the
    # line ending bytes were preserved by their line-oriented views.
    lines=src.removesuffix('\n').split('\n')
    size=len(lines)
    if client=='agy':
        return isinstance(body,dict) and set(body)=={'output'} and body['output']==f'Showing lines 1-{size} of {size}\n'+'\n'.join(lines)
    if not isinstance(body,str):
        return False
    if client in ('dsh','opencode'):
        m=re.fullmatch(r'<path>([^\n]+)</path>\n<type>file</type>\n<content>\n?(.*?)\n\n\(End of file - total (\d{1,7}) lines\)\n</content>',body,re.S)
        if not m or int(m[3])!=size or not _exact_path(m[1],job,name):return False
        return m[2]=='\n'.join(f'{i}: {txt}' for i,txt in enumerate(lines,1))
    if client in ('claude','zcode'):
        return body=='\n'.join(f'{i}\t{txt}' for i,txt in enumerate(src.split('\n'),1))
    if client=='kimi':
        m=re.fullmatch(r'(.*?)\n<system>(\d{1,7}) lines read from file starting from line 1\. Total lines in file: (\d{1,7})\. Requested range complete\. Effective max_chars: \d+\. End of file reached\.</system>',body,re.S)
        return bool(m and int(m[2])==size==int(m[3]) and m[1]=='\n'.join(f'{i}\t{txt}'for i,txt in enumerate(lines,1)))
    return False

def verified_reads(client,job,files,messages):
    out={}
    for key,path,body in read_pairs(client,messages):
        for name,raw in files.items():
            if not _exact_path(path,job,name) or not isinstance(raw,bytes) or not raw:continue
            try:source=raw.decode('utf8')
            except UnicodeDecodeError:continue
            if _matches(client,body,job,name,source):
                envelope=json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
                out[name]=dict(call_id=key,path=path,raw_sha256=digest(raw),result_sha256=digest(envelope),
                               binding='verbatim'if client=='codex'else'ordered_display_lines')
    return out

def source_proofs(client, job, files, incoming, prior, sid):
    """A source proof must refer to a distinct earlier service call in this very session."""
    if not valid_receiver(incoming, sid) or not isinstance(prior, (list, tuple)):
        return {}
    checked={}
    for name,meta in verified_reads(client,job,files,incoming.get("tools",[])).items():
        response=origin_for(prior, meta['call_id'], sid, incoming)
        if not response:continue
        raw=response['raw_gateway_response_sha256']
        checked[name]=dict(meta,request_id=response["controller_request"],response_digest=raw)
    return checked

def matches_component(report, *, task, sid, prior_author, version, patch):
    """Verify both internal consistency and the external identity of this request."""
    from engines.recheck_sources import verify_source_binding
    if not isinstance(report,dict) or not isinstance(patch,str) or not patch:
        return False
    expected = dict(change_id=task, source_commit=version,
                    recheck_session_id=sid, reviewer_session_id=prior_author,
                    patch_sha256=digest(patch.encode('utf8')),
                    assessment_code='W03',component='ubbot-public-recheck',
                    execution_mode='independent_recheck')
    if not all(expected.values()) or sid==prior_author or report.get('patch_valid')is not True:
        return False
    if any(report.get(k)!=v for k,v in expected.items()):
        return False
    return bool(verify_source_binding(report))
