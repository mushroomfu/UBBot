"""Technical classification based only on delivery status and telemetry, never grade."""
import threading
def category(slot):
    if slot['normal'] and slot['receipts'] and not slot.get('post_exit_requests'):return None
    if slot.get('post_exit_requests'):return 'transport_closed_before_response'
    if slot['guard']:return 'resource_reserve'
    if not slot['normal']:return 'process_or_delivery_interruption'
    if not slot['receipts']:return 'unreconciled_telemetry'
    raise AssertionError('unknown technical condition')
def buffered_stream(stream,downstream,send_comments,record,interval=18):
    """Only SSE comments while buffering. A comment never constitutes a completion."""
    done=threading.Event()
    def heartbeat():
        while not done.wait(interval):
            try:
                downstream.write(b': pending\n\n')
                downstream.flush()
                record['keepalive_comments']=record.get('keepalive_comments',0)+1
            except (OSError,ValueError):
                record['downstream_closed']=True
                break
    t=None
    if send_comments:
        t=threading.Thread(target=heartbeat,daemon=True);t.start()
    chunks=[]
    try:
        while block:=stream.read1(65536):chunks.append(block)
    finally:
        done.set()
        if t:t.join(timeout=2)
    return b''.join(chunks)
