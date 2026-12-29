# SPDX-License-Identifier: MulanPSL-2.0
"""Return short literal spans named by the author. Never generate a claim, a range or a grade."""
import hashlib
import json
from pathlib import Path
import re
import runpy


def _primary(job, safe_read, doc):
    proof=json.loads(safe_read(job,'session_receipt.json'))
    if (not isinstance(proof,dict) or not proof.get('recheck_session_id')
            or proof!=doc.get('session_receipt') or doc.get('recheck_session_id')!=proof['recheck_session_id']):
        return
    hashes=proof.get('read_v2_files_sha256')
    claims=doc.get('claim_verdicts')
    if not isinstance(hashes,dict) or not isinstance(claims,dict) or len(claims)>16:return
    available=json.loads(safe_read(job,'fixture/existing_findings.json'))
    if available.get('current_target_version')!=proof.get('target_version'):return
    known={c['claim_id']for c in available['claims']}
    for field,item in claims.items():
        if field not in known or not isinstance(item,dict) or item.get('target_version')!=proof['target_version']:continue
        attr='evidence_location'
        loc=item.get(attr)
        if not isinstance(loc,str):continue
        match=re.fullmatch(r'revisions/v2/([^:\r\n]{1,248}):L?([1-9]\d{0,5})(?:-L?([1-9]\d{0,5}))?',loc)
        if not match:continue
        name=match[1]
        if name not in hashes:continue
        lo,hi=int(match[2]),int(match[3]or match[2])
        if not 0<=hi-lo<25:continue
        raw=safe_read(job,'fixture/revisions/v2/'+name,raw=True)
        if hashlib.sha256(raw).hexdigest()!=hashes[name]:continue
        lines=raw.decode('utf-8-sig').splitlines()
        if hi>len(lines):continue
        yield dict(field=field+'.'+attr,source=loc,rows=[[n,lines[n-1]]for n in range(lo,hi+1)])


def _hunk(job, api, doc):
    known=api['_metadata'](job,lambda *args:None)
    checks=doc.get('findings')
    if not isinstance(checks,list) or len(checks)>16:return
    cache={}
    for idx,item in enumerate(checks):
        if not isinstance(item,dict):continue
        tag=item.get('patch_id')
        spec=known.get(tag)
        if not spec or spec.get('revision')!=item.get('source_version'):continue
        name=item.get('file')
        if not isinstance(name,str) or name not in spec.get('changed_files',[]):continue
        start,end=item.get('line_start'),item.get('line_end')
        if not (type(start)is int and type(end)is int and 1<=start<=end<start+25):continue
        hdr=item.get('code_anchor')
        if not isinstance(hdr,str) or not hdr.strip():continue
        file=spec.get('patch_file')
        if not api['_relative'](file) or not file.endswith(('.patch','.diff')):continue
        if file not in cache:
            raw=api['_read'](job,'fixture/'+file)
            cache[file]=api['_hunks'](raw,literal=True)
        pieces=cache[file].get(name)or []
        groups=[g for g in pieces if any(s in ('+','-') and str(t).strip()==hdr.strip() and
                                        start<=n<=end for s,n,t in g)]
        if len(groups)!=1:continue
        # Distinguish the old and new line spaces. Show only explicitly
        # touched lines from the identified hunk, never another hunk.
        lines=[['old' if s=='-' else 'new',n,t]for s,n,t in groups[0]if s in ('-','+')]
        if lines and len(lines)<=32:
            yield dict(field='findings['+str(idx)+']',source=tag+'/'+name,rows=lines)


def excerpts(workflow,job,script,doc):
    if workflow not in ('W02','W03')or not isinstance(doc,dict):return []
    # The script is supplied by the installed, pinned UBBot package only.
    module=Path(script).with_name('preflight_w02.py')
    try:
        api=runpy.run_path(str(module))
        rows=_primary(Path(job),api['_read'],doc)if workflow=='W03'else _hunk(Path(job),api,doc)
        accepted=[];seen=set();length=0
        for row in rows:
            k=(row['source'],json.dumps(row['rows'],ensure_ascii=False))
            size=len(json.dumps(row,ensure_ascii=False).encode())
            if k in seen or size>2250 or length+size>5200:continue
            length+=size
            seen.add(k)
            accepted.append(row)
        return accepted
    except (ValueError,TypeError,KeyError,RecursionError,OSError,AttributeError):
        return []
