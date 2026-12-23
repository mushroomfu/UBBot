"""Account for service events completed after the CLI has exited. Never credit an undelivered frame."""
from pathlib import Path
from collections import Counter
import json,datetime
def read(p):return json.loads(p.read_bytes())
def stamp(s):return datetime.datetime.fromisoformat(s).timestamp()
def key(x):return (x['session'],x.get('response_id'),x['status'])
def amount(x):return sum(x.get(k,0)or 0 for k in ('in','cache_read','cache_write','out'))
def reconcile(base):
 sessions={};events=[];late={}
 for receipt in base.glob('results/*/*/*/receipt.json'):
  body=read(receipt);d=receipt.parent
  if not (d/'usage.json').is_file():continue
  session=body['session_id'];assert session not in sessions
  sessions[session]=(body,d);events.extend(read(d/'usage.json'))
 index=[x for q in base.glob('gateway/*/index.json')for x in read(q)]
 original=Counter(map(key,events));observed=Counter(map(key,index))
 assert not (original-observed)
 for k,n in (observed-original).items():
  sid,rid,status=k;assert sid in sessions and n==1 and rid and status==200 and k not in original
  proc,d=sessions[sid];row,=[x for x in index if key(x)==k]
  frame,=[x for x in map(read,d.glob('wire-*'))if rid in x.get('message_ids',[])or rid in x.get('response_ids',[])]
  assert frame['session']==sid and frame['status']==status and frame['controller_request']
  assert stamp(frame['start'])<=stamp(proc['ended_at_utc'])<stamp(frame['end'])
  assert row['effort']=='high' and row['req']=='cannbot/deepseek-v4.1-flash'and row['served']=='deepseek-v4-1-flash-261214'and row['provider']=='cannbot'
  proof=dict(record=row,local_request=frame['controller_request'],response=rid,run_id=proc['run_id'],session=sid,post_exit_ms=round((stamp(frame['end'])-stamp(proc['ended_at_utc']))*1000),tokens=amount(row),accepted_as_client=False)
  late.setdefault(proc['run_id'],[]).append(proof)
 assert Counter(map(key,events))+Counter(key(x['record'])for g in late.values()for x in g)==observed
 return late
def save_late(b):
 out=reconcile(b)
 dest=b/'review/late-usage.json';dest.write_bytes((json.dumps(out,indent=2)+'\n').encode())
 return out
