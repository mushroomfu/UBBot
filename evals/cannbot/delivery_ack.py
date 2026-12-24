"""Verify the model's acknowledgement against a real submitted delivery and a prior tool response."""
from pathlib import Path
import re
import json
from source_transport import _links,_unwrap,_loads,digest,encoded

def classify(text, key):
    if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{12}',key):return 'invalid_receipt'
    if not isinstance(text,str) or not text.strip():return 'no_output'
    s=text.strip(" \t\r\n")
    if s==key:return 'bare_identifier'
    if '｜｜DSML｜｜' in s:return 'unexecuted_tool_text'
    if '\n'in s or '\r'in s:return 'multiline'
    try:value=_loads(s)
    except (ValueError,TypeError,RecursionError):return 'invalid_json'
    if not isinstance(value,dict)or set(value)!={'check_id'}:return 'incorrect_fields'
    return 'exact' if value['check_id']==key else 'identifier_mismatch'

def bind(folder,job,client,sid,report,wire,answer):
    key=report.get('check_id')
    state=classify(answer,key)
    out=dict(format=state,bound=False,verified=False)
    def reject(why):return dict(out,reason=why)
    if state=='invalid_receipt' or not sid or report.get('ready')is not True or report.get('apply_ok')is not True:
        return reject('delivery_not_ready')
    staging=Path(folder)/'preflight'/key
    try:
        if _loads((staging/'report.json').read_bytes())!=report:return reject('ticket_changed')
        draft=(staging/'draft.txt').read_bytes()
        if digest(draft)!=report['draft_sha256']or digest((staging/'report.md').read_bytes())!=report['report_sha256']:return reject('report_digest')
        hashes=[digest(f.read_bytes())for f in sorted((staging/'patches').glob('*.patch'))]
        if not hashes or hashes!=report['ordered_sha256']:return reject('patch_digest')
        if 'diff'in report or 'diff_parts'in report:
            if 'diff'in report and 'diff_parts'in report:return reject('ambiguous_patch_echo')
            text=report['diff'] if 'diff'in report else ''.join(report['diff_parts'])
            if len(hashes)!=1 or digest(text.encode('utf8'))!=hashes[0]:return reject('patch_echo')
        if not wire or any(e.get('session')!=sid for e in wire):return reject('session')
        last=wire[-1]
        if not last.get('receipt_only')or last.get('status')!=200 or last.get('error')or last.get('calls')or not last.get('message_ids'):
            return reject('no_terminal_exchange')
        hits=[]
        for token,params,obj,attr in _links(client,last.get('tools',[]),'native_delivery'):
            host=None
            if client!='codex':
                host=str(job).replace('\\','/').rstrip('/')+'/lab/review-'+key+'.json'
                field={'dsh':'file_path','opencode':'filePath','claude':'file_path','zcode':'file_path','kimi':'path','agy':'Path'}[client]
                if set(params)!={field}or not isinstance(params[field],str)or params[field].replace('\\','/')!=host:continue
            decoded=_unwrap(client,obj[attr],host)
            if not decoded:continue
            if '(line truncated to 2000 chars)'in decoded and key in decoded:
                return reject('truncated_tool_result')
            if encoded(_loads(decoded))!=encoded(report):continue
            issued=[p for p in wire[:-1]if token in p.get('calls',[])]
            if len(issued)!=1:continue
            origin=issued[0]
            if origin.get('status')!=200 or origin.get('error')or not origin.get('message_ids') or origin['end']>last['start']:continue
            if not re.fullmatch('[0-9a-f]{64}',origin.get('raw_gateway_response_sha256')or ''):continue
            if client!='codex':
                if key not in origin.get('draft_checks',[]):continue
                mapping=_loads((Path(folder)/'tool-map'/(key+'.json')).read_bytes())
                if mapping['host_file'].replace('\\','/')!=host or mapping['name']!='native_delivery':continue
                params=mapping['arguments']
            candidate=params.get('draft_json',params)
            if isinstance(candidate,dict)and isinstance(candidate.get('edits'),str):
                candidate=dict(candidate,edits=_loads(candidate['edits']))
            if isinstance(candidate,str):
                if candidate.encode('utf8')!=draft:continue
            elif _loads(draft)!=candidate:continue
            hits.append((token,origin['controller_request']))
        if len(hits)!=1:return reject('unbound_delivery_result')
        out.update(bound=True,call_id=hits[0][0],request=hits[0][1],verified=state=='exact',reason=''if state=='exact'else state)
        return out
    except (OSError,ValueError,TypeError,AttributeError,KeyError,RecursionError):return reject('incomplete_binding')
