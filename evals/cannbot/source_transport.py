"""Serialize receipt-bound source_view results once, without rewriting native content.

Call after archiving the unmodified client-facing tools and before tool name
restoration. Unsupported or incomplete envelopes remain byte-for-byte intact.
"""
import hashlib
import json
from collections import Counter
from pathlib import Path
import re

def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(',',':'), allow_nan=False)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def _unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:raise ValueError("duplicate")
        result[k]=v
    return result

def _loads(data):
    return json.loads(data,object_pairs_hook=_unique)

def _unwrap(client,text,expected_host=None):
    if not isinstance(text,str) or len(text)>65536:return
    if client=='codex':return text
    body=text
    if client=='agy':
        m=re.fullmatch(r'Showing lines 1-(\d{1,4}) of \1\n(.*)\n\(no newline at end of file\)',body,re.S)
        if not m or len(m[2].splitlines())!=int(m[1]):return
        return m[2].replace('\r\n','\n')
    split='\t'
    if client in ('dsh','opencode'):
        m=re.fullmatch(r'<path>([^\n]+)</path>\n<type>file</type>\n<content>\n?(.*?)\n\n\(End of file - total (\d{1,4}) lines\)\n</content>',text,re.S)
        if not m or m[1].replace('\\','/')!=expected_host:return
        body=m[2]
        if len(body.split('\n'))!=int(m[3]):return
        split=': '
    elif client=='kimi':
        m=re.fullmatch(r'(.*?)\n<system>(\d{1,4}) lines read from file starting from line 1\. Total lines in file: \2\. Requested range complete\. Effective max_chars: \d+\. End of file reached\.</system>',text,re.S)
        if not m or len(m[1].split('\n'))!=int(m[2]):return
        body=m[1]
    elif client not in ('claude','zcode'):return
    lines=[]
    for i,line in enumerate(body.split('\n'),1):
        key=str(i)+split
        if not line.startswith(key):return
        lines.append(line[len(key):])
    return '\n'.join(lines)

def _events(client,history):
    for row in history:
        if not isinstance(row,dict):continue
        role=row.get('role')
        if client=='codex':
            if row.get('type')=='function_call':
                yield 'call',row.get('call_id'),row.get('name')if row.get('namespace')=='mcp__workspace'else None,row.get('arguments')
            if row.get('type')=='function_call_output':
                out=row.get('output')
                if not isinstance(out,list)or len(out)!=2 or not all(isinstance(x,dict) and x.get('type')=='input_text' for x in out):continue
                if row.get('is_error')or not re.fullmatch(r'Wall time: [0-9]+(?:\.[0-9]+)? seconds\nOutput:',str(out[0].get('text',''))):continue
                yield 'result',row.get('call_id'),out[1],'text'
        elif client=='agy':
            for item in row.get('parts')or ():
                if not isinstance(item,dict)or role!='model':continue
                op=item.get('functionCall')
                if isinstance(op,dict):yield 'call',op.get('id'),op.get('name'),op.get('args')
                res=item.get('functionResponse')
                if isinstance(res,dict)and res.get('name')=='read_file'and isinstance(res.get('response'),dict)and set(res['response'])=={'output'}:
                    yield 'result',res.get('id'),res['response'],'output'
        elif client=='claude':
            if not isinstance(row.get('content'),list):continue
            for item in row['content']:
                if not isinstance(item,dict):continue
                if role=='assistant' and item.get('type')=='tool_use':
                    yield 'call',item.get('id'),item.get('name'),item.get('input')
                if role=='user' and item.get('type')=='tool_result'and not item.get('is_error'):
                    yield 'result',item.get('tool_use_id'),item,'content'
        else:
            if role=='assistant':
                for entry in row.get('tool_calls')or ():
                    if not isinstance(entry,dict):continue
                    fn=entry.get('function')
                    if entry.get('type')=='function'and isinstance(fn,dict):yield 'call',entry.get('id'),fn.get('name'),fn.get('arguments')
            if role=='tool'and not row.get('is_error'):yield 'result',row.get('tool_call_id'),row,'content'

def _links(client,history,operation='source_view'):
    methods={'zcode':'Read','opencode':'read','dsh':'read','agy':'read_file','claude':'Read','kimi':'Read','codex':operation}
    if client not in methods:return
    commands={};outputs={};counts=Counter()
    for kind,token,a,b in _events(client,history):
        if not token or not isinstance(token,str):continue
        counts[kind,token]+=1
        if kind=='call':
            if a!=methods[client]:continue
            try:arguments=_loads(b) if isinstance(b,str) else b
            except (ValueError,RecursionError):continue
            if type(arguments)is dict:commands[token]=arguments
        elif token in commands and isinstance(a.get(b),str):outputs[token]=(a,b)
    for token,output in outputs.items():
        if counts['call',token]==counts['result',token]==1:yield token,commands[token],*output

class SourceWindow:
    def __init__(self,folder,session,client,job,*,legacy=False):
        self.legacy=legacy
        self.path=Path(folder)
        self.session=session
        self.client=client
        self.job=str(job).replace('\\','/').rstrip('/')
        self.by_key={}
        self.by_content={}
        self.origin={}
        self.scanned=set()
    def add(self,receipt):
        if receipt.get('session')!=self.session or receipt.get('status')!=200 or receipt.get('error'):return
        if not receipt.get('message_ids') or not re.fullmatch(r'[0-9a-f]{64}',receipt.get('raw_gateway_response_sha256') or ''):return
        if not isinstance(receipt.get('controller_request'),str)or not receipt.get('controller_request') or not receipt.get('end'):return
        if not isinstance(receipt.get('calls'),list) or not isinstance(receipt.get('source_lookups',[]),list):return
        for token in receipt.get('calls',()):
            if type(token)is not str:continue
            origin=(receipt['controller_request'],receipt['end'],tuple(receipt.get('source_lookups',[])))
            if token not in self.origin:self.origin[token]=origin
            elif self.origin[token]!=origin:self.origin[token]=None
    def load(self):
        for path in (self.path/'lookups').glob('*.json'):
            key=path.stem
            if not re.fullmatch('[0-9a-f]{12}',key) or key in self.scanned or path.is_symlink():continue
            try:
                item=_loads(path.read_bytes());req=item['request'];payload=item['response']
                if type(req)is not dict or type(payload)is not dict or 'error'in payload:continue
                if not isinstance(payload.get('rows'),list)or not all(type(t)is str for t in payload['rows']):continue
                if 'next_start'not in payload or 'total'not in payload:continue
                if self.client!='codex':
                    binding=self.path/'tool-map'/path.name
                    if binding.is_symlink():continue
                    meta=_loads(binding.read_bytes())
                    if meta['name']!='source_view'or meta['arguments']!=req:continue
                    if meta['host_file'].replace('\\','/')!=self.job+'/lab/review-'+key+'.json':continue
                self.scanned.add(key)
                self.by_key[key]=item
                self.by_content.setdefault(self._key(req,payload),[]).append(key)
            except (OSError,ValueError,KeyError,TypeError,RecursionError,AttributeError):continue
    @staticmethod
    def _key(args,payload):
        return digest(json.dumps([args,payload],ensure_ascii=False,sort_keys=True,separators=(',',':')).encode())
    def _project(self,token,request,original,at):
        info=self.origin.get(token)
        if not info or not at or info[1]>at:return
        key=None;host=None
        if self.client!='codex':
            name={'dsh':'file_path','opencode':'filePath','claude':'file_path','kimi':'path','zcode':'file_path','agy':'Path'}[self.client]
            if set(request)!={name}or not isinstance(request[name],str):return
            host=request[name].replace('\\','/')
            m=re.fullmatch(re.escape(self.job)+r'/lab/review-([a-f0-9]{12})\.json',host)
            if not m:return
            key=m[1]
            if key not in info[2]or key not in self.by_key:return
        raw=_unwrap(self.client,original,host)
        if raw is None:return
        payload=_loads(raw)
        if type(payload)is not dict:return
        count=payload.get('calls_so_far')
        if type(count)is not int or count<1:return
        if 'budget_notice'in payload:
            if count<5 or payload['budget_notice']!='Use only missing evidence now, then call native_delivery with complete arguments.':return
        data={k:v for k,v in payload.items()if k not in ('calls_so_far','budget_notice')}
        if key is None:
            matches=self.by_content.get(self._key(request,data),[])
            if len(matches)!=1:return
            key=matches[0]
        item=self.by_key[key]
        if encoded(item['response'])!=encoded(data):return
        if (not self.legacy or 'view_sha256'in item) and digest(encoded(payload).encode())!=item.get('view_sha256'):return
        # Preserve every JSON field including paging, full source paths, the
        # digest, notices, whitespace inside string values and repeated lines.
        compact=encoded(payload)
        if encoded(_loads(compact))!=encoded(payload):return
        if len(encoded(original).encode())<=len(encoded(compact).encode()):return
        return compact,dict(call=token,origin=info[0],lookup=key,
            original_sha256=digest(original.encode()),payload_sha256=digest(compact.encode()),
            before=len(encoded(original).encode()),after=len(encoded(compact).encode()),rows=len(payload['rows']))
    def project(self,history,session,start):
        if session!=self.session or not session or not isinstance(history,list):return []
        self.load()
        audit=[]
        for token,args,item,attr in _links(self.client,history):
            source=item[attr]
            try:
                hit=self._project(token,args,source,start)
            except (KeyError,ValueError,TypeError,RecursionError,UnicodeError):continue
            if not hit:continue
            item[attr],event=hit
            audit.append(event)
        return audit
