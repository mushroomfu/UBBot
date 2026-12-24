"""Literal search and line windows. Only bytes with the respondent snapshot's SHA are available."""
import json, hashlib, re, uuid, subprocess
from pathlib import Path
LOOKUP="source_view"
SPEC=dict(type="object",properties=dict(
    query=dict(type="string",description="Literal text or up to twelve alternatives separated by |. Search source lines, or find files if names=true."),
    path=dict(type="string",description="Project-relative file for line view, or a directory/file limiting search."),
    start=dict(type="integer",description="1-based line for file read, 1-based match number for search."),
    count=dict(type="integer",description="At most 48 source lines or 12 search hits."),
    names=dict(type="boolean",description="Search file paths instead of contents.")))
HELP="Search public project sources or read a precise line window. query searches exact text ignoring case. path without query reads lines. start is 1-based. Returns explicit continuation positions; repeat only as needed."
def digest(data):return hashlib.sha256(data).hexdigest()
def cover_literals(hits, matches):
    """Surface one existing line for each available literal before repeated matches.

    Keep the first ranked hit, use only source text for coverage, and apply
    exactly the same permutation to every page of the same query.
    """
    if len(hits) < 2:
        return hits
    covered = set()
    first, rest = [], []
    for hit in hits:
        literals = matches[hit]
        if not covered.issuperset(literals):
            first.append(hit)
            covered.update(literals)
        else:
            rest.append(hit)
    return first + rest


def locate(job, params):
    cache=job.parent/"workspace"
    if not isinstance(params,dict):raise ValueError("parameters must be an object")
    path=(params.get("path") or "").replace("\\","/").removeprefix("project/").rstrip("/")
    if path=='project':path=''
    if path in (".","./"):path=""
    # Accept a client-provided absolute path only under this exact task directory.
    here=job.resolve().as_posix().rstrip('/')
    if path.casefold().startswith(here.casefold()+'/'):
        path=path[len(here)+1:].removeprefix("project/")
        if path=="project":path=""
    if path and (not re.fullmatch(r'[\w.+/-]+',path) or path.startswith('/') or '..' in path.split('/')):
        raise ValueError('project-relative paths only')
    words=[x.strip().casefold()for x in (params.get('query')or'').split('|')if x.strip()]
    if len(words)>12 or any(len(t)>128 for t in words):raise ValueError("at most twelve short terms")
    start=max(1,int(params.get('start',1)))
    names=bool(params.get('names',False))
    count=max(1,min(int(params.get('count') or (8 if words or names else 32)),12 if words or names else 48))
    index=json.loads((cache/'index.json').read_bytes())
    def content(rel):
        f=cache/rel
        if rel not in index or not f.resolve().is_relative_to(cache.resolve()):raise ValueError("not a public file")
        if not f.is_file():
            cfg=json.loads((cache/'origin.json').read_bytes())
            raw=subprocess.check_output(['git','-C',cfg['repo'],'cat-file','blob',cfg['parent']+':'+rel[8:]],timeout=15,stderr=subprocess.DEVNULL)
            if digest(raw)!=index[rel]:raise ValueError('public file hash mismatch')
            f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(raw)
        raw=f.read_bytes()
        if digest(raw)!=index[rel]:raise ValueError('snapshot mismatch')
        return raw.decode('utf8',errors='replace').splitlines()
    def page(seq):
        result=[];size=0
        for row in seq[start-1:start-1+count]:
            if result and size+len(row)>1650:break
            result.append(row);size+=len(row)
        end=start-1+len(result)
        return dict(rows=result,total=len(seq),next_start=end+1 if end<len(seq) else None)
    rel='project/'+path
    if not words and not names:
        if rel not in index:raise ValueError("Supply a known file path, or query for text or names=true to list paths")
        rows=content(rel)
        return dict(page([str(i)+' '+line for i,line in enumerate(rows,1)]),path=path,sha256=index[rel],start=start)
    keys=sorted(index if names else json.loads((cache/'local.json').read_bytes()))
    if rel in index:keys=[rel]
    if path:keys=[k for k in keys if k==rel or k.startswith(rel+'/')]
    if names:
        return dict(page([k[8:]for k in keys if not words or any(w in k.casefold() for w in words)]),scope="all indexed project file names")
    if not words:raise ValueError('provide a literal query')
    hits=[]
    scores={}
    coverage={}
    for k in keys:
        for i,line in enumerate(content(k),1):
            matched=[w for w in words if w in line.casefold()]
            if matched:
                entry=f'{k[8:]}:{i} {line}'
                hits.append(entry)
                coverage[entry]=matched
                scores[entry]=(len(matched),sum(len(w)for w in matched),sum(w in k.casefold()for w in words))
    hits.sort(key=lambda s:scores[s],reverse=True)
    if len(set(words))>1:hits=cover_literals(hits,coverage)
    return dict(page(hits),scope="one file" if rel in index else "cached UB directories and root Makefile; use names=true for the complete file index")
def run_lookup(job,folder,params):
    key=uuid.uuid4().hex[:12]
    try:result=locate(job,params)
    except (OSError,TypeError,ValueError,AttributeError,subprocess.SubprocessError)as exc:
        result=dict(error=str(exc)[:120] if isinstance(exc,ValueError) else "invalid arguments or unavailable source")
    folder.mkdir(parents=True,exist_ok=True)
    original=dict(result)
    result['calls_so_far']=1+sum(1 for _ in folder.glob('*.json'))
    if result['calls_so_far']>=5:result['budget_notice']='Use only missing evidence now, then call native_delivery with complete arguments.'
    payload=json.dumps(result,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode('utf8')
    receipt=dict(request=params,response=original,view_sha256=digest(payload))
    tmp=folder/(key+'.partial')
    tmp.write_bytes(json.dumps(receipt,ensure_ascii=False).encode('utf8'))
    tmp.replace(folder/(key+'.json'))
    return key,result
