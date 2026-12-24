"""Reduce *old* Codex tool history for W03 after a successful preflight only.
Never synthesize input, tool output, session receipts, or a final response.
"""
import json,hashlib
def shorten_w03(request,record,d):
 history=request.get('input')
 if not isinstance(history,list) or len(history)<4 or not record.get('draft_reviewed') or not(d/'witness.json').is_file():return
 cid=record['draft_reviewed']
 folder=d/'preflight'/cid
 obj=json.loads((folder/'report.json').read_bytes())
 if not obj.get('ready') or obj['check_id']!=cid:return
 raw=(folder/'draft.txt').read_bytes()
 if hashlib.sha256(raw).hexdigest()!=obj['draft_sha256']:return
 index=[i for i,z in enumerate(history)if z.get('type')=='function_call'and z.get('name')=='ubbot_preflight']
 if not index:return
 pos=index[-1];op=history[pos]
 try:
  if json.loads(op['arguments'])['draft_json'].encode()!=raw:return
 except (KeyError,TypeError,ValueError,AttributeError):return
 if not any(v.get('type')=='function_call_output'and v.get('call_id')==op.get('call_id')and cid in str(v.get('output')) for v in history[pos+1:]):return
 head=[v for v in history[:pos]if v.get('role')in ('developer','system','user')]
 if not any(v.get('role')=='user'for v in head):return
 request['input']=head+history[pos:]
 record['verified_submission_history_removed']=pos-len(head)
