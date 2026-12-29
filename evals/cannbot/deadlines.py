"""Cumulative wall checks around provider calls, without changing the budget book."""
import time,threading,socket
from contextlib import contextmanager
# Leave a local shutdown margin. Late service records must still be charged.
DRAIN_MS=12000
PRE_DISPATCH_MS=18000
def remaining_ms(ctx,now=None):
 end=ctx['started']+ctx['wall_ms']/1000
 return max(0,int(round((end-(time.monotonic() if now is None else now))*1000)))
def permit(ctx,now=None):
 return remaining_ms(ctx,now)>=PRE_DISPATCH_MS
def timeout(ctx):
 return max(.001,(remaining_ms(ctx)-DRAIN_MS)/1000)
@contextmanager
def bound(connection,ctx,record):
 """Cancel the local socket before the outer deadline. Never invent usage."""
 if ctx is None:
  yield;return
 channel=connection.sock
 if channel is not None:
  current=channel.gettimeout()
  channel.settimeout(min(timeout(ctx),current) if current is not None else timeout(ctx))
 def stop():
  record['deadline_interrupted']=True
  try:
   if channel is not None:
    channel.shutdown(socket.SHUT_RDWR)
  except OSError:pass
 kill=threading.Timer(timeout(ctx),stop)
 kill.daemon=True;kill.start()
 try:yield
 except (TimeoutError,OSError):
  if remaining_ms(ctx)<=DRAIN_MS+100:record['deadline_interrupted']=True
  raise
 finally:
  kill.cancel()
  kill.join()
  if channel is not None:
   try:channel.settimeout(current)
   except OSError:pass  # The call may have closed the socket.
