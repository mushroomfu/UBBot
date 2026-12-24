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
   if rec['host_file']!=path or rec['name']not in ('source_view','native_delivery'):continue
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
def constrain(flow,packet,path,ctx,rec,balance):
 if flow.w not in ('W01','W05'):return
 rec['chat_tool_bindings_restored']=restore(packet,flow.d)
 if rec.get('receipt_only'):
  short_ack(packet,path,flow.d,rec)
 elif flow.w=='W05'and path.endswith('/chat/completions'):
  ops=packet.get('tools')or []
  if len(ops)==1 and ops[0].get('function',{}).get('name')=='native_delivery':
   packet['tool_choice']={'type':'function','function':{'name':'native_delivery'}}
   rec['must_finish_delivery']=True
