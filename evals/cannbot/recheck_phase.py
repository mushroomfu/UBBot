# SPDX-License-Identifier: MulanPSL-2.0
"""Bound the read stage of W03 without manufacturing a draft or changing the receipt."""
from pathlib import Path
import json,re,hashlib

def _read_barrier(client, sid, job, files, witness, current, history):
    from packet_read import view_matches
    from receipt_reads import read_pairs
    if client!='dsh' or not isinstance(sid,str) or not sid or current.get('session')!=sid:
        return None
    if (current.get('remaining_role_files')!=[] or current.get('draft_required_after_receipt') is not True
            or current.get('draft_reviewed') or current.get('public_contract_retry')):
        return None
    if not current.get('start') or not history or type(files) is not dict or type(witness) is not dict:
        return None
    if any(type(x) is not str or ':' in x or '\\' in x or any(p in ('','.','..')for p in x.split('/'))
           or not isinstance(raw,bytes) or not raw for x,raw in files.items()):
        return None
    if not {'session_receipt.json','task.md','environment.json','fixture/existing_findings.json'}<=set(files):
        return None
    if any(not any(s.startswith('fixture/revisions/'+label+'/')for s in files)for label in ('v1','v2')):
        return None
    raw=files['session_receipt.json']
    certificate=json.loads(raw)
    if not isinstance(certificate,dict) or certificate.get('recheck_session_id')!=sid:
        return None
    names=('recheck_session_id','bound_opaque_id','excluded_author_session_id','target_version',
           'v2_tree_sha256','read_v2_files_sha256','session_challenge','runner_binding_sha256')
    if set(certificate)!=set(names)or not all(witness.get(f) and certificate[f]==witness[f]for f in names):return None
    if witness['excluded_author_session_id']==sid:return None
    master=json.loads(files['fixture/existing_findings.json'])
    if (not isinstance(master,dict)or master.get('prior_author_session_id')!=certificate['excluded_author_session_id']
            or master.get('current_target_version')!=certificate['target_version']):return None
    digest=lambda s:hashlib.sha256(s).hexdigest()
    if certificate['read_v2_files_sha256']!={name.removeprefix('fixture/revisions/v2/'):digest(blob)for name,blob in files.items()if name.startswith('fixture/revisions/v2/')}:
        return None
    issuer={}
    for w in history:
        if w.get('session')!=sid:continue
        for key in w.get('calls',[]):
            if not key or not isinstance(key,str):continue
            issuer[key]=w if key not in issuer else None
    got={};home=str(job).replace('\\','/').rstrip('/')
    for token,ref,body in read_pairs(client,current.get('tools',[])):
        origin=issuer.get(token)
        if (not origin or origin.get('error')or origin.get('status')!=200 or not origin.get('message_ids')
             or not origin.get('controller_request') or not origin.get('end')or origin['end']>current['start']
             or not re.fullmatch('[0-9a-f]{64}',origin.get('raw_gateway_response_sha256',''))):continue
        name=ref.removeprefix(home+'/')
        if name not in files or ref not in (name,home+'/'+name):continue
        text=files[name].decode('utf-8').replace('\r\n','\n')
        if not view_matches(client,text,home,body,name):continue
        got.setdefault(name,dict(call=token,source=digest(files[name]),reply=digest(body.encode()),request=origin['controller_request']))
    if got.keys()!=files.keys():return None
    return got

def finish_recheck_reads(flow,packet,path,rec):
    """Restrict only an existing preflight-required stage, once the full read has been proven."""
    if (flow.w!='W03' or flow.client!='dsh' or not path.endswith('/chat/completions')
            or packet.get('tool_choice')!='required' or rec.get('pending_choice')!='required'
            or not rec.get('draft_required_after_receipt') or rec.get('public_contract_retry') or rec.get('draft_reviewed')):return
    try:
        tools=packet.get('tools',[])
        if not all(t.get('type')=='function'for t in tools):return
        draft=[t for t in tools if t['function']['name']=='ubbot_preflight']
        if len(draft)!=1 or not any(t['function']['name']=='read'for t in tools):return
        if draft[0]['function']['parameters'].get('required')!=['draft_json']:return
        folder=Path(flow.d)
        if any((folder/'preflight').glob('*/report.json')):return
        root=Path(flow.src)
        paths=[root/'task.md',root/'environment.json',*(root/'fixture').rglob('*')]
        if any(f.is_symlink()or not f.resolve().is_relative_to(root.resolve())for f in paths):return
        files={p.relative_to(root).as_posix():p.read_bytes()for p in paths if p.is_file()}
        files['session_receipt.json']=(folder/'delivered-receipt.json').read_bytes()
        if not all((flow.job/k).is_file()and not (flow.job/k).is_symlink()
                   and (flow.job/k).resolve().is_relative_to(flow.job.resolve())and (flow.job/k).read_bytes()==raw for k,raw in files.items()):return
        witness=json.loads((folder/'witness.json').read_bytes())
        entries=[json.loads(f.read_bytes())for f in folder.glob('wire-*.json')]
        verified=_read_barrier(flow.client,flow.sid,flow.job,files,witness,rec,entries)
        if not verified:return
    except (AttributeError,OSError,KeyError,IndexError,TypeError,ValueError,RecursionError):
        return
    # All prior messages and the choice mode are untouched.
    packet['tools']=draft
    rec['recheck_reads_complete']=verified
    rec['recheck_root_receipt']=hashlib.sha256(files['session_receipt.json']).hexdigest()
