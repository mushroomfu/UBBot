"""Lexical retrieval for native read-only tasks. No historical answer or evaluator inputs.
Rank function declarations rather than treating every line as an independent window.
"""
import math,re,collections
from lookup_rank import GLOSSARY
DECL=re.compile(r'^(?!\s)(?!#)(?!typedef\b)(?:[\w]+\s+){1,7}\**([a-zA-Z_]\w{2,})\s*\(')
def lex(text):
    return set(re.findall(r'[a-z][a-z0-9]*',text.casefold()))
def source_excerpt(cache,task,env,module_name,limit=12000):
    # Only use the user-visible title and text plus configured build labels.
    text=' '.join(re.findall(r'\*\*(.*?)\*\*',task))+ ' '+str(env.get('requirement',''))
    goal={w.lower()for w in re.findall(r'[A-Za-z][a-zA-Z0-9]{1,}',text)}
    concepts={k:set(v.split())for k,v in GLOSSARY.items()if k in text}
    cfg=lex(' '.join(env.get('required_configs',[])))-set('arm arm64 static shared werror builtin release module enabled unset'.split())
    store={};tf=collections.Counter();hits=[]
    for f in sorted((cache/'project').rglob('*')):
        if not f.is_file()or f.is_symlink()or f.suffix not in ('.c','.h','.pod','.rst','.md','.cc','.hpp'):continue
        path=f.relative_to(cache/'project').as_posix()
        rows=f.read_text(encoding='utf8',errors='replace').splitlines()
        tf.update(lex('\n'.join(rows)));store[path]=rows
    def weight(key):return min(3.,1.+.45*math.log((len(store)+1)/(tf[key]+1)))
    def rank(tokens):
        return sum(max([weight(q)for q in vals&tokens]or[0])for vals in concepts.values())+sum(weight(q)+2.5 for q in goal&tokens)
    for path,rows in store.items():
        tags=lex(path)
        base=2.5*int(module_name.lower()in tags)+1.3*len(tags&cfg)+min(5,rank(tags))*.5
        in_fn=-1
        for i,line in enumerate(rows):
            if not (2<len(line)<270):continue
            m=DECL.match(line)
            if m and not line.rstrip().endswith(';')and not line.startswith(('extern ','return ')):
                start=i;end=next((j+1 for j in range(i+1,min(i+115,len(rows)))if rows[j].startswith('}')),min(i+18,len(rows)))
                if not any('{'in a for a in rows[i:min(i+7,end)]):continue
                in_fn=end
                tokens=lex(m[1]);headline=rank(tokens)
                body=rank(lex('\n'.join(rows[i:end])))
                if not headline and body<4:continue
                score=3*headline+1.05*body+base
                hits.append((score,path,start,min(end,start+70),m[1]))
            elif i>=in_fn or line.startswith('#'):
                tokens=lex(line)
                score=rank(tokens)
                if not score or not line.strip():continue
                hits.append((base+score*1.7,path,max(0,i-5),min(i+10,len(rows)),''))
    selected=collections.defaultdict(set)
    length=0
    def choose(path,left,right,cap):
        nonlocal length
        extra=set(range(left,right))-selected.get(path,set())
        if not extra:return False
        cost=sum(len(store[path][n].encode())+len(str(n+1))+2 for n in extra)+len(path.encode())+13
        if length+cost>cap:return False
        length+=cost;selected[path].update(extra);return True
    hits.sort(key=lambda v:(-v[0],v[1],v[2],v[3]))
    names=[]
    for score,path,start,end,name in hits:
        if len(names)>=4 or length>limit*.58:break
        if choose(path,start,end,int(limit*.73))and name:names.append(name)
    # Include a small number of literal call sites from the same public snapshot.
    if names:
        uses=[]
        rx=re.compile(r'\b('+'|'.join(map(re.escape,names))+r')\s*\(')
        for path,rows in store.items():
            for i,line in enumerate(rows):
                m=rx.search(line)
                if not m or DECL.match(line) or i in selected.get(path,set()):continue
                uses.append((names.index(m[1]),path,i))
        for _,path,i in sorted(uses):
            if length>limit*.80:break
            choose(path,max(0,i-3),min(i+4,len(store[path])),int(limit*.85))
    for score,path,start,end,name in hits:
        if length>limit-490:break
        choose(path,start,end,limit-400)
    out=['Public text search, with original line numbers and explicit gaps. All other source remains available by request.']
    for path,lines in selected.items():
        out.append('FILE '+path)
        prev=None
        for n in sorted(lines):
            if prev is not None and prev+1!=n:out.append('...')
            out.append(str(n+1)+' '+store[path][n]);prev=n
    return '\n'.join(out)+'\n'
