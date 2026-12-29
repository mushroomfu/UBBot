"""Persistent per-case admission. One run key per registered client, task, round and arm.
Caller reserves a hard upper bound before dispatch and settles with gateway input
(including cache) and output. A failed/late attempt remains outstanding until reconciled.
"""
from pathlib import Path
import sqlite3,hashlib,json
from contextlib import contextmanager
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':')).encode()).hexdigest()
class Limit(Exception):pass
class BudgetBook:
 def __init__(self,path,limits):
  if set(limits)!=set('W01 W02 W03 W04 W05'.split()):raise ValueError('five workflows required')
  if not all(type(x['token_limit'])is int and 0<x['token_limit']<=350000 and type(x['timeout_seconds'])is int and x['timeout_seconds']>0 for x in limits.values()):raise ValueError('invalid limits')
  self.path=Path(path);self.limits=json.loads(json.dumps(limits))
  with self.write()as c:
   c.execute('CREATE TABLE IF NOT EXISTS lock(id INTEGER PRIMARY KEY, hash TEXT NOT NULL)')
   c.execute('INSERT OR IGNORE INTO lock VALUES(1,?)',(digest(limits),))
   if c.execute('SELECT hash FROM lock WHERE id=1').fetchone()[0]!=digest(limits):raise Limit('different policy')
   c.execute('CREATE TABLE IF NOT EXISTS cases(rid TEXT PRIMARY KEY,work TEXT,binding TEXT)')
   c.execute('CREATE TABLE IF NOT EXISTS attempts(id TEXT PRIMARY KEY,rid TEXT NOT NULL,ms INTEGER)')
   c.execute('CREATE TABLE IF NOT EXISTS charges(local TEXT PRIMARY KEY,attempt TEXT NOT NULL,hold INTEGER,reply TEXT UNIQUE,tokens INTEGER)')
 @contextmanager
 def write(self):
  c=sqlite3.connect(self.path,timeout=10)
  try:
   c.execute('BEGIN IMMEDIATE');yield c;c.commit()
  except BaseException:c.rollback();raise
  finally:c.close()
 def open(self,card,attempt):
  w,rid=card['assessment'],card['run_id']
  if not rid or not attempt or w not in self.limits:raise ValueError('missing identity')
  if (not all(isinstance(v,str)and v and v.strip()==v for v in
          [card.get('client'),card.get('opaque_task_id'),card.get('arm'),rid,attempt])
          or type(card.get('round'))is not int or card['round']<1):raise Limit('invalid case binding')
  binding=digest({k:card[k]for k in ['client','opaque_task_id','round','arm','assessment']})
  with self.write() as c:
   if c.execute('SELECT 1 FROM cases WHERE binding=? AND rid<>? LIMIT 1',(binding,rid)).fetchone():raise Limit('identity already registered')
   c.execute('INSERT OR IGNORE INTO cases VALUES(?,?,?)',(rid,w,binding))
   if c.execute('SELECT binding FROM cases WHERE rid=?',(rid,)).fetchone()[0]!=binding:raise Limit('identity changed')
   if c.execute('SELECT count(*) FROM attempts WHERE rid=? AND ms IS NULL',(rid,)).fetchone()[0]:raise Limit('active attempt')
   if c.execute('SELECT count(*) FROM attempts a JOIN charges g ON g.attempt=a.id WHERE a.rid=? AND tokens IS NULL',(rid,)).fetchone()[0]:raise Limit('unsettled charge')
   c.execute('INSERT INTO attempts VALUES(?,?,NULL)',(attempt,rid))
 def remaining(self,c,attempt):
  result=c.execute('SELECT a.rid,b.work,a.ms FROM attempts a JOIN cases b USING(rid) WHERE a.id=?',(attempt,)).fetchone()
  if not result or result[2] is not None:raise Limit('inactive attempt')
  rid,work,_=result
  elapsed=c.execute('SELECT COALESCE(SUM(ms),0) FROM attempts WHERE rid=?',(rid,)).fetchone()[0]
  used=c.execute('SELECT COALESCE(SUM(COALESCE(tokens,hold)),0) FROM charges g JOIN attempts a ON a.id=g.attempt WHERE a.rid=?',(rid,)).fetchone()[0]
  return self.limits[work]['token_limit']-used,1000*self.limits[work]['timeout_seconds']-elapsed
 def reserve(self,attempt,request,upper_bound,elapsed_ms=0):
  if not request or type(upper_bound)is not int or upper_bound<=0 or type(elapsed_ms)is not int or elapsed_ms<0:raise ValueError('invalid reserve')
  with self.write() as c:
   available,remaining_ms=self.remaining(c,attempt)
   if available<upper_bound or remaining_ms<=elapsed_ms:raise Limit('case budget')
   c.execute('INSERT INTO charges VALUES(?,?,?,NULL,NULL)',(request,attempt,upper_bound))
 def settle(self,attempt,request,reply,actual):
  if not reply or type(actual)is not int or actual<0:raise ValueError('missing service evidence')
  with self.write() as c:
   old=c.execute('SELECT hold,reply,tokens FROM charges WHERE local=? AND attempt=?',(request,attempt)).fetchone()
   if not old:raise Limit('no reservation')
   if old[1] is not None:
    if old[1:]!=(reply,actual):raise Limit('conflicting settlement')
    return
   c.execute('UPDATE charges SET reply=?, tokens=? WHERE local=?',(reply,actual,request))
  if actual>old[0]:raise Limit('provider exceeded reservation; actual cost preserved')
 def close(self,attempt,ms):
  if type(ms)is not int or ms<0:raise ValueError('missing duration')
  with self.write()as c:
   amount,remaining_time=self.remaining(c,attempt)
   c.execute('UPDATE attempts SET ms=? WHERE id=?',(ms,attempt))
  if amount<0 or ms>remaining_time:raise Limit('over budget; observed cost preserved')
