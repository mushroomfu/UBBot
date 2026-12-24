"""Verify a full native task packet, never a directory listing or a path mention."""
import hashlib
import re
from receipt_reads import read_pairs

def signature(data):return hashlib.sha256(data).hexdigest()

def view_matches(client,text,job,body,relative_path='packet.txt'):
    if client=='codex':
        return (type(body)is list and len(body)==2 and all(type(z)is dict and z.get('type')=='input_text'for z in body)
            and re.fullmatch(r'Wall time: [0-9]+(?:\.[0-9]+)? seconds\nOutput:',str(body[0].get('text',''))) is not None and body[1].get('text')==text)
    lines=text.removesuffix('\n').split('\n');n=len(lines)
    if client=='agy':
        return type(body)is dict and set(body)=={'output'} and body['output']==f'Showing lines 1-{n} of {n}\n'+'\n'.join(lines)
    if type(body)is not str:return False
    if client in ('opencode','dsh'):
        m=re.fullmatch(r'<path>([^\n]+)</path>\n<type>file</type>\n<content>\n?(.*?)\n\n\(End of file - total (\d{1,7}) lines\)\n</content>',body,re.S)
        if not m or int(m[3])!=n or m[1].replace('\\','/')!=job+'/'+relative_path:return False
        return m[2]=='\n'.join(f'{i}: {line}'for i,line in enumerate(lines,1))
    if client in ('claude','zcode'):
        return body=='\n'.join(f'{i}\t{line}'for i,line in enumerate(text.split('\n'),1))
    if client=='kimi':
        m=re.fullmatch(r'(.*?)\n<system>(\d{1,7}) lines read from file starting from line 1\. Total lines in file: (\d{1,7})\. Requested range complete\. Effective max_chars: \d+\. End of file reached\.</system>',body,re.S)
        return bool(m and int(m[2])==n==int(m[3])and m[1]=='\n'.join(f'{i}\t{line}'for i,line in enumerate(lines,1)))
    return False

def confirmed(client,job,raw,expected,session,wire,earlier):
    if not session or wire.get('session')!=session or not raw or signature(raw)!=expected:return None
    home=str(job).replace('\\','/').rstrip('/')
    for token,path,value in read_pairs(client,wire.get('tools',[])):
        if path not in ('packet.txt',home+'/packet.txt'):continue
        origin=[q for q in earlier if token in q.get('calls',[])and q.get('session')==session]
        if len(origin)!=1:continue
        q=origin[0]
        if q.get('status')!=200 or q.get('error')or not q.get('end') or q['end']>wire['start']:continue
        if not q.get('message_ids') or not re.fullmatch('[a-f0-9]{64}',q.get('raw_gateway_response_sha256')or ''):continue
        if view_matches(client,raw.decode('utf8'),home,value):
            return dict(call=token,origin=q['controller_request'],session=session,packet=expected)
    return None
