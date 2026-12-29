"""Lexical retrieval for native read-only tasks. No historical answer or evaluator inputs.
Rank function declarations rather than treating every line as an independent window.
"""
import math,re,collections
from lookup_rank import GLOSSARY
DECL=re.compile(r'^(?!\s)(?!#)(?!typedef\b)(?:[\w]+\s+){1,7}\**([a-zA-Z_]\w{2,})\s*\(')
def lex(text):
    return set(re.findall(r'[a-z][a-z0-9]*',text.casefold()))
_FAMILY = re.compile(r'^\s*case\s+([A-Z][A-Z0-9]+(?:_[A-Z0-9]+){2,})\s*:')
_MACRO = re.compile(r'^\s*#\s*define\s+([A-Z][A-Z0-9_]*)\b')
_TIME_API = re.compile(r'\b(?:gmtime|localtime|strftime|mktime|timegm|ctime|asctime)(?:_r|_s)?\s*\(')


def _symbol_windows(store,selected):
    """Only join multiple literal case labels to declarations in the same snapshot."""
    cases=set()
    for path,indices in selected.items():
        for i in indices:
            m=_FAMILY.match(store[path][i])
            if m:cases.add(m[1])
    if len(cases)<2:return
    by_family=collections.defaultdict(set)
    for name in cases:
        by_family['_'.join(name.split('_')[:2])+'_'].add(name)
    options=[]
    for path,rows in store.items():
        if not path.endswith(('.h','.hpp')):continue
        defs=[(i,m[1])for i,line in enumerate(rows)if (m:=_MACRO.match(line))]
        for prefix,group in by_family.items():
            if len(group)<2:continue
            near=[(i,name)for i,name in defs if name.startswith(prefix)]
            matching=[i for i,name in near if name in group]
            if len(matching)<2:continue
            first,last=near[0][0],near[-1][0]
            if last-first>75:
                first,last=min(matching),max(matching)
            if last-first<=75:options.append((-len(matching),path,first,last+1))
    for _,path,first,end in sorted(options):
        yield path,first,end


_RETURN = re.compile(r'^\s*return\s+([A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+)\s*;')
_LOCAL = re.compile(r'^\s*([A-Za-z_]\w*_t)\s+([A-Za-z_]\w*)\s*;')
_WRITE = re.compile(r'^\s*([A-Za-z_]\w*)\.([A-Za-z_]\w*)\s*=(?!=)')


def _related_windows(store,selected):
    """Join constants and local object assignments to exact header declarations."""
    returns=set()
    targets=collections.Counter()
    for name,indices in selected.items():
        rows=store[name]
        locals_by_name=collections.defaultdict(set)
        members=collections.defaultdict(set)
        for i in sorted(indices):
            m=_LOCAL.match(rows[i])
            if m:locals_by_name[m[2]].add(m[1])
            m=_RETURN.match(rows[i])
            if m:returns.add(m[1])
            m=_WRITE.match(rows[i])
            if m:members[m[1]].add(m[2])
        for var,fields in members.items():
            ty=locals_by_name[var]
            if len(ty)==1 and len(fields)>=2:targets[next(iter(ty))]+=len(fields)
    if not targets and len(returns)<2:return
    macros=[]
    definitions=collections.defaultdict(list)
    for name,rows in store.items():
        if not name.endswith(('.h','.hpp')):continue
        offsets=[]
        for i,line in enumerate(rows):
            m=_MACRO.match(line)
            if m and m[1]in returns:offsets.append((i,m[1]))
            finish=re.fullmatch(r'\s*}\s*([A-Za-z_]\w*_t)\s*;\s*',line)
            if finish and finish[1]in targets:
                for j in range(i-1,max(-1,i-26),-1):
                    if re.match(r'^\s*typedef\s+struct(?:\s+[A-Za-z_]\w*)?\s*\{\s*$',rows[j]):
                        definitions[finish[1]].append((name,j,i+1))
                        break
                    if re.search(r'[{}]',rows[j]):break
        if len({v for _,v in offsets})>=2 and offsets[-1][0]-offsets[0][0]<24:
            macros.append((-len(offsets),name,offsets[0][0],offsets[-1][0]+1))
    for _,name,begin,end in sorted(macros):
        yield name,begin,end
    for ty in sorted(definitions,key=lambda t:(-targets[t],t)):
        if len(definitions[ty])==1:yield definitions[ty][0]



def _boundary_links(store,selected,seeds,rank,affinity,cfg,normalize):
    """Find short, auditable links from source to its declarations and users.

    All symbols below come from the selected public lines. Never infer values,
    synthesize identifiers or consult a patch, a verifier or other submissions.
    """
    macros=set();actions=set();argtypes=set();local=set()
    calls=collections.Counter();families=set()
    for path,indices in sorted(selected.items()):
        rows=store[path]
        branches=[i for i in sorted(indices) if 'CONFIG_' in rows[i] and len(normalize(lex(rows[i]))&cfg)>=2]
        for i in branches:
            for j in range(i+1,min(i+9,len(rows))):
                if re.match(r'^\s*#\s*endif\b',rows[j]):break
                if j in indices and (m:=_MACRO.match(rows[j])):macros.add(m[1])
    for path,l,r,name in seeds:
        body='\n'.join(store[path][l:r])
        for i in range(l,r):
            row=store[path][i]
            if m:=_RETURN.match(row):actions.add(m[1])
            if m:=_FAMILY.match(row):families.add(m[1])
            if m:=_LOCAL.match(row):local.add(m[1])
        for ty,var in re.findall(r'\b(\w+_t)\s+\*\s*(\w+)',body.split('{')[0]):
            if len(re.findall(r'\b'+re.escape(var)+r'\s*->',body))>=2:argtypes.add(ty)
        for nm in set(re.findall(r'\b([A-Za-z]\w*_\w+)\s*\(',body))-{name}:
            if rank(lex(nm))>0:calls[nm]+=1
    sources=collections.defaultdict(list)
    for name,rows in store.items():
        if not name.endswith(('.h','.hpp')):continue
        for i,row in enumerate(rows):
            if (m:=re.fullmatch(r'\s*}\s*(\w+_t)\s*;\s*',row)) and m[1] in argtypes|local:
                for j in range(i-1,max(-1,i-35),-1):
                    if re.match(r'^\s*typedef\s+struct(?:\s+\w+)?\s*\{\s*$',rows[j]):
                        sources[m[1]].append((name,j,i+1));break
                    if '}' in rows[j]:break
    for ty in sorted(sources,key=lambda x:(x not in argtypes,x)):
        if len(sources[ty])==1:yield sources[ty][0]
    # A family of labels may also occur in independent dispatch functions.
    related=set()
    for name,idx in selected.items():
        if not name.endswith(('.h','.hpp')):continue
        defs={m[1] for n in idx if (m:=_MACRO.match(store[name][n]))}
        group={v for v in defs if any(v.startswith('_'.join(x.split('_')[:2])+'_') for x in families)}
        if len(group&families)>=2:related.update(group-families)
    if related:
        used=collections.Counter()
        for name,rows in store.items():
            for i,row in enumerate(rows):
                if (m:=_FAMILY.match(row))and m[1]in related and not used[m[1]]:
                    used[m[1]]+=1
                    yield name,max(0,i-4),min(i+5,len(rows))
    # Include peer uses and the exact role of an invocation across modules.
    for nm in sorted(calls,key=lambda x:(-rank(lex(x)),-calls[x],x))[:2]:
        matches=[];rx=re.compile(r'\b'+re.escape(nm)+r'\s*\(')
        for name,rows in store.items():
            for i,row in enumerate(rows):
                if nm not in row or not rx.search(row) or i in selected.get(name,set()) or row.lstrip().startswith(('*','//','/*')):continue
                if DECL.match(row):
                    if not row.rstrip().endswith(';'):
                        end=next((j+1 for j in range(i+1,min(i+38,len(rows)))if rows[j].startswith('}')),min(i+5,len(rows)))
                        matches.append((0,name,i,end))
                else:matches.append((1,name,max(0,i-4),min(i+5,len(rows))))
        for _,name,l,r in sorted(matches)[:5]:yield name,l,r
    # Expand return symbols to neighbouring declarations, then sibling uses.
    if actions:
        optional=set()
        for name,rows in store.items():
            for i,row in enumerate(rows):
                if (m:=_MACRO.match(row))and m[1] in actions:
                    left=max(0,i-5);right=min(i+6,len(rows))
                    yield name,left,right
                    optional.update(t[1]for s in rows[left:right]if (t:=_MACRO.match(s)) and '_' in t[1])
        for name in sorted({item[0]for item in seeds}):
            rows=store[name]
            for i,line in enumerate(rows):
                if (m:=_RETURN.match(line))and m[1]in optional and i not in selected.get(name,set()):
                    yield name,max(0,i-6),min(i+6,len(rows))
    # Follow up to two macro use edges, retaining all conditional branches.
    for _ in range(2):
        if not macros:break
        pattern=re.compile(r'\b(?:'+'|'.join(map(re.escape,sorted(macros)))+r')\b')
        uses=[];more=set()
        for name,rows in store.items():
            for i,line in enumerate(rows):
                if not pattern.search(line):continue
                if dec:=_MACRO.match(line):
                    if dec[1] in macros:continue
                    more.add(dec[1])
                uses.append((-affinity(name),name,i))
        for _,name,i in sorted(uses)[:6]:yield name,max(0,i-5),min(len(store[name]),i+8)
        macros=more



def _enclosing(rows,at,bound=60):
    """A small complete C definition including its signature, never fabricated context."""
    if not 0<=at<len(rows):return
    left=next((i for i in range(at,max(-1,at-bound),-1) if DECL.match(rows[i])
               and not rows[i].rstrip().endswith(';')and not rows[i].startswith('extern ')),None)
    if left is None:return
    right=next((j+1 for j in range(left+1,min(len(rows),left+bound))if rows[j].startswith('}')),None)
    if right is None or at>=right:return
    if not any('{'in t for t in rows[left:min(right,left+7)]):return
    return left,right


def _links_for_reads(store,visible,seeds,rank):
    """Select existing branch contexts, argument declarations and their concrete readers.
    Scope is the selected public source files and exact lexical dependencies.
    """
    cases=[];macros=set();invoke=set();types=set()
    for path,idx in sorted(visible.items()):
        rows=store[path]
        for i in sorted(idx):
            if _FAMILY.match(rows[i]):
                focus=_enclosing(rows,i)
                if focus and not all(n in idx for n in range(*focus)):cases.append((path,*focus))
            if m:=_MACRO.match(rows[i]):macros.add(m[1])
    # Include the complete function around related switch labels. A case that
    # appears outside its predicate must not be mistaken for a different API.
    for item in sorted(set(cases),key=lambda v:(v[2]-v[1],v[0],v[1])):
        yield item
    for path,a,b,name in seeds:
        for line in store[path][a:b]:
            for fn in re.findall(r'\b([a-z]\w*_\w+)\s*\(',line):
                if fn!=name and rank(lex(fn))>0:invoke.add(fn)
            for tp in re.findall(r'\bstruct\s+([a-z]\w*_\w+)\b',line):
                if rank(lex(tp))>0:types.add(tp)
    identifiers=set();members=set();writers=set()
    top=sorted(invoke,key=lambda n:(-rank(lex(n)),n))[:3]
    if not top and not types:return
    for path,idx in sorted(visible.items()):
        rows=store[path]
        for i in sorted(idx):
            line=rows[i]
            if not any(n in line for n in top):continue
            if not any(re.search(r'\b'+re.escape(n)+r'\s*\(',line)for n in top):continue
            identifiers.update(re.findall(r'\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+){2,}\b',line))
            if (m:=DECL.match(line)) and m[1]in top and (f:=_enclosing(rows,i)):
                for t in rows[f[0]:f[1]]:
                    for field in re.findall(r'(?:->|\.)([a-z]\w*_\w+)\b',t):
                        if rank(lex(field))<=0:continue
                        members.add(field)
                        if '&'in t and (call:=re.search(r'\b([a-z]\w*_\w+)\s*\(\s*&',t)):
                            writers.add(call[1])
    if not identifiers and not members and not writers and not types:return
    located=[];fields=[];parents=[]
    tm=re.compile(r'\b(?:'+'|'.join(map(re.escape,sorted(types|writers|members|identifiers)))+r')\b')
    for path,rows in store.items():
        for i,line in enumerate(rows):
            if not tm.search(line):continue
            if (m:=_MACRO.match(line)) and m[1] in identifiers-macros:
                located.append((path,max(0,i-2),min(len(rows),i+3)))
            if (m:=DECL.match(line)) and m[1]in writers and (f:=_enclosing(rows,i,38)):
                located.append((path,*f))
            if (m:=re.match(r'^\s*(?:typedef\s+)?struct\s+(\w+)\s*\{\s*$',line)) and m[1] in types:
                end=next((j+1 for j in range(i+1,min(i+36,len(rows))) if re.match(r'^}\s*\w*\s*;',rows[j])),None)
                if end:parents.append((path,i,end))
            if i in visible.get(path,set()):continue
            if any(v in members for v in re.findall(r'(?:->|\.)([a-z]\w*_\w+)\b',line)):
                fields.append((path,max(0,i-5),min(i+7,len(rows))))
    for group,n in [(located,4),(fields,5),(parents,3)]:
        yield from sorted(set(group))[:n]




def _option_boundaries(store, selection):
    """Follow literal option tables to a unique local include of the caller.

    Prefer the declaration in the input tree. No inferred constant values.
    A name absent from the selected command parser cannot seed an expansion.
    """
    pattern=re.compile(r'\bgetopt(?:_long)?\s*\(\s*\w+\s*,\s*\w+\s*,\s*([A-Z][A-Z0-9_]+)\s*[,)]')
    if len(selection)!=1:
        return
    path,order=next(iter(selection.items()))
    if not path.endswith('.c') or path not in store:
        return
    lines=store[path]
    visible=[lines[i]for i in sorted(order)]
    tables={m[1]for row in visible if (m:=pattern.search(row)) and re.match(r'^\s*(?:while|if|for)\s*\(',row) and not re.search(r'"|//|/\*',row)}
    if len(tables)!=1:
        return
    selected=next(iter(tables))
    includes={}
    for number,row in enumerate(lines):
        match=re.fullmatch(r'\s*#\s*include\s+(?:<([a-zA-Z0-9_+./-]+\.h)>|"([a-zA-Z0-9_+./-]+\.h)")\s*',row)
        if not match:continue
        filename=match[1] or match[2]
        if set(filename.split('/'))&{'','.','..'}:continue
        choices=[p for p in store if p==filename or p.endswith('/'+filename)]
        if len(choices)==1:
            includes.setdefault(choices[0],[]).append(number)
    macro=re.compile(r'\s*#\s*define\s+([A-Z][A-Z0-9_]+)\s+(.+?)\s*')
    definitions=collections.defaultdict(list)
    for entry in sorted(includes):
        for i,row in enumerate(store[entry]):
            token=macro.fullmatch(row)
            if token:
                definitions[token[1]].append((entry,i,token[2]))
    if len(definitions[selected])!=1:
        return
    header,pos,raw=definitions[selected][0]
    if not re.fullmatch(r'"[A-Za-z0-9:+-]{1,120}"',raw):
        return
    if len(includes[header])!=1:return
    yield header,pos,pos+1
    location=includes[header][0]
    yield path,location,location+1
    tags=collections.Counter(v for row in visible for v in re.findall(r'\bstruct\s+([a-zA-Z_]\w*)\b',row))
    refs={word for row in visible for word in re.findall(r'\b[A-Z][A-Z0-9_]+\b',row)}
    data=store[header]
    for tag,hits in tags.most_common():
        if hits<2:continue
        opening=re.compile(r'\s*struct\s+'+re.escape(tag)+r'\s*\{\s*')
        choices=[i for i,line in enumerate(data)if opening.fullmatch(line)]
        if len(choices)!=1:continue
        first=choices[0]
        for end in range(first+1,min(first+30,len(data))):
            line=data[end]
            if line.strip()=='};':
                body='\n'.join(data[first:end+1])
                if len(body.encode())>900:break
                dependencies=refs & set(re.findall(r'\b[A-Z][A-Z0-9_]+\b',body))
                if not dependencies:break
                yield header,first,end+1
                for symbol in sorted(dependencies):
                    if len(definitions[symbol])!=1:continue
                    key,k,expr=definitions[symbol][0]
                    if key==header and re.fullmatch(r'(?:0x[0-9a-fA-F]+|[0-9]+)[uU]?',expr):
                        yield key,k,k+1
                return
            if any(ch in line for ch in ('#','{','}')):break



def _bitmap_consumers(store, visible):
    """Follow an explicitly addressed member to bit readers in the same public unit.

    A write must already be visible; a symbol must have a unique declaration.
    Match literal member references, never guess a related name or a bit value.
    """
    write=re.compile(r'\b((?:\w+_)?(?:set|update)_bitmap)\s*\(\s*&\s*\w+(?:(?:->|\.)\w+)*(?:->|\.)([A-Za-z_]\w*)\s*\[[\w.\->]+\]\s*,\s*\w+\s*\)\s*;')
    read=re.compile(r'\b(test_bit|test_and_clear_bit)\s*\(\s*([A-Z][A-Z0-9_]+)\s*,\s*&\s*\w+(?:(?:->|\.)\w+)*(?:->|\.)([A-Za-z_]\w*)\s*\[\w+\]\s*\)')
    inputs=[]
    for path,positions in sorted(visible.items()):
        if not path.endswith('.c') or path not in store:continue
        for i in sorted(positions):
            line=store[path][i]
            if line.lstrip().startswith(('/*','*','//','#')) or '"' in line or len(line)>512:continue
            if m:=write.fullmatch(line.strip()):inputs.append((path,m[2]))
    if len(set(inputs))!=1:return
    path,field=inputs[0]
    rows=store[path]
    groups=collections.defaultdict(list)
    for i,line in enumerate(rows):
        if not re.match(r'^\s*if\s*\(',line) or len(line)>512 or re.search(r'"|//|/\*',line):continue
        match=read.search(line)
        if match and match[3]==field:
            groups[match[2]].append((match[1],i))
    for symbol,pair in sorted(groups.items()):
        if len(pair)!=2 or {kind for kind,_ in pair}!={'test_bit','test_and_clear_bit'}:continue
        defs=[]
        for header,body in sorted(store.items()):
            if not header.endswith('.h'):continue
            for i,line in enumerate(body):
                token=_MACRO.match(line)
                if token and token[1]==symbol:defs.append((header,i,line))
        if len(defs)!=1:continue
        header,i,line=defs[0]
        if not re.fullmatch(r'\s*#\s*define\s+\w+\s+(?:\([0-9]{1,3}\)|[0-9]{1,3})\s*',line):continue
        if any(re.match(r'^\s*#\s*(?:if|elif|else|endif)',stmt)
               for _,n in pair for stmt in rows[max(0,n-2):n+5]):continue
        yield header,i,i+1
        for kind,k in pair:
            yield path,max(0,k-2),min(len(rows),k+5)
        return



def _reader_groups(store, chosen, readers, explicit):
    """Consider complete bit-reader bodies instead of two cut-off conditional windows.

    Do not drop an existing heading unless one independent C excerpt suffices.
    Results are alternative sets of original indices; _enrich measures the exact
    rendered UTF-8 bytes before accepting any alternative.
    """
    if len(readers) != 3:
        return
    (header, macro, stop), (unit, a, b), (second, c, d) = readers
    if (unit != second or unit not in chosen or header not in chosen or not unit.endswith('.c')
            or not header.endswith('.h') or stop != macro+1 or macro not in chosen[header]
            or not 0 <= a < b <= c < d <= len(store[unit])
            or not (set(range(a,b)) | set(range(c,d))) <= chosen[unit]):
        return
    symbol = _MACRO.match(store[header][macro])
    if not symbol:
        return
    rows = store[unit]
    bodies = []
    kinds = set()
    fields = set()
    names = set()
    read = re.compile(r'\b(test_bit|test_and_clear_bit)\s*\(\s*' + re.escape(symbol[1]) +
                      r'\s*,\s*&\s*\w+(?:(?:->|\.)\w+)*(?:->|\.)(\w+)\s*\[\w+\]\s*\)')
    for left, right in ((a,b), (c,d)):
        hits = [(i,m) for i in range(left,right) if (m:=read.search(rows[i]))]
        if len(hits)!=1:
            return
        pos, match = hits[0]
        scope = _enclosing(rows,pos)
        if not scope:
            return
        lo, hi = scope
        if not lo <= left < right <= hi or (bodies and lo < bodies[-1][1]):
            return
        body = rows[lo:hi]
        if any(s.lstrip().startswith('#') or s.rstrip().endswith('\\') for s in body):
            return
        if body[-1].strip()!='}' or any(DECL.match(s) for s in body[1:]):
            return
        fn = DECL.match(rows[lo])[1]
        if sum(1 for s in rows if (m:=DECL.match(s)) and m[1]==fn)!=1:
            return
        if sum(len(s.encode()) for s in body) > 4096:
            return
        bodies.append(scope)
        kinds.add(match[1]);fields.add(match[2]);names.add(fn)
    if kinds!={'test_bit','test_and_clear_bit'} or len(fields)!=1 or len(names)!=2:
        return
    expanded=set(chosen[unit])
    for lo,hi in bodies:
        expanded.update(range(lo,hi))
    if expanded==chosen[unit]:
        return
    candidate=dict(chosen);candidate[unit]=expanded
    yield candidate
    # Retain all declarations, callers and direct references to the paired
    # bit, the underlying field, and every named function in the linked unit.
    protected=names|fields|{symbol[1]}
    protected.update(m[1] for n in expanded if (m:=DECL.match(rows[n])))
    protected.update(m[1] for n in chosen[header] if (m:=DECL.match(store[header][n])))
    alternatives=[]
    for path,indices in chosen.items():
        if path==unit or not path.endswith('.c') or not indices:
            continue
        lines=[store[path][i]for i in sorted(indices)]
        if not any(DECL.match(line)for line in lines):
            continue
        snippet='\n'.join(lines)
        if lex(path+'\n'+snippet)&explicit:
            continue
        if protected.intersection(re.findall(r'\b[A-Za-z_]\w*\b',snippet)):
            continue
        if any(s.lstrip().startswith('#')for s in lines):
            continue
        alternatives.append((len(snippet.encode()),path))
    for _,remove in sorted(alternatives):
        yield {k:v for k,v in candidate.items()if k!=remove}


def source_excerpt(cache,task,env,module_name,limit=12000):
    # Only use the user-visible title and text plus configured build labels.
    text=' '.join(re.findall(r'\*\*(.*?)\*\*',task))+ ' '+str(env.get('requirement',''))
    goal={w.lower()for w in re.findall(r'[A-Za-z][a-zA-Z0-9]{1,}',text)}
    concepts={k:set(v.split())for k,v in GLOSSARY.items()if k in text}
    cfg=lex(' '.join(env.get('required_configs',[])))-set('arm arm64 static shared werror builtin release module enabled unset'.split())
    title=lex(' '.join(re.findall(r'\*\*(.*?)\*\*',task)))
    topic={k for k in concepts if k in ''.join(re.findall(r'\*\*(.*?)\*\*',task))}
    cfg-=set('modular strict default debug release linux'.split())
    # Configuration names can abbreviate nouns used in actual #if expressions.
    def normalize(words):
        return {v.removesuffix('ment') if len(v)>=9 and v.endswith('ment') else v for v in words}
    cfg=normalize(cfg)
    wants_time=any(t in text for t in ('时区','本地时间','UTC','timezone'))
    wants_docs=any(t in text for t in ('说明','文档','手册','usage','man page'))
    if wants_time:
        concepts['clock']={'gmtime','localtime','mktime','timegm','strftime','ctime','asctime'}
    if wants_docs:concepts['history']={'history','historical'} if '历史'in text else set()
    store={};tf=collections.Counter();hits=[]
    for f in sorted((cache/'project').rglob('*')):
        if not f.is_file()or f.is_symlink()or not f.resolve().is_relative_to((cache/'project').resolve())or f.suffix not in ('.c','.h','.pod','.rst','.md','.cc','.hpp'):continue
        path=f.relative_to(cache/'project').as_posix()
        rows=f.read_text(encoding='utf8',errors='replace').splitlines()
        tf.update(lex('\n'.join(rows)));store[path]=rows
    def weight(key):return min(3.,1.+.45*math.log((len(store)+1)/(tf[key]+1)))
    def rank(tokens):
        return (sum(max([weight(q) for q in vals&tokens]or[0])*(1.45 if k in topic else 1.)
                    for k,vals in concepts.items())+
                sum(weight(q)+(4 if q in title else 2.5) for q in sorted(goal&tokens)))
    def affinity(path):
        tags=lex(path);base=lex(path.split('/')[-1].split('.')[0])
        return (10*int(module_name.lower()in tags)+2*len(tags&cfg)+
                8*len(goal&base)+min(5,rank(tags))*.7-
                10*int(bool(tags&{'test','tests','perftest','examples','example','samples','mock'})))
    for path,rows in store.items():
        tags=lex(path)
        base=affinity(path)
        in_fn=-1
        for i,line in enumerate(rows):
            if not (2<len(line)<270):continue
            m=DECL.match(line)
            if m and not line.rstrip().endswith(';')and not line.startswith(('extern ','return ')):
                start=i;end=next((j+1 for j in range(i+1,min(i+185,len(rows)))if rows[j].startswith('}')),min(i+18,len(rows)))
                if not any('{'in a for a in rows[i:min(i+7,end)]):continue
                in_fn=end
                tokens=lex(m[1]);headline=rank(tokens)
                body=rank(lex('\n'.join(rows[i:end])))
                if not headline and body<4:continue
                signature=rank(lex(' '.join(rows[i:i+2])))
                score=(3.1*headline+.72*body+base+.55*signature+
                       4*int(module_name.lower() in tokens)+2*len(tokens&cfg))
                hits.append((score,path,start,min(end,start+146),m[1]))
            elif i>=in_fn or line.startswith('#'):
                tokens=lex(line)
                score=rank(tokens)
                if not score or not line.strip():continue
                hits.append((base+score*1.7,path,max(0,i-5),min(i+10,len(rows)),''))
    # Small windows of definitions for configured build paths. Prefer a
    # line that actually mentions a build feature over a similar filename.
    featured=[]
    for path,rows in store.items():
        for i,line in enumerate(rows):
            if wants_time and _TIME_API.search(line):
                score=rank(lex(path))+rank(lex(line))
                featured.append((20+score,path,max(0,i-8),min(i+10,len(rows)),'clock'))
            if wants_docs and path.endswith(('.pod','.rst','.md')):
                score=rank(lex(line))
                if score>=3:
                    featured.append((score,path,max(0,i-2),min(i+4,len(rows)),'docs'))
            if path.endswith(('.h','.c','.hpp')) and 'CONFIG_' in line and line.lstrip().startswith('#'):
                overlap=cfg & normalize(lex(line))
                if len(overlap)<2:continue
                score=rank(lex(line))+len(overlap)*2+affinity(path)
                featured.append((20+score,path,max(0,i-4),min(i+10,len(rows)),'config'))
    # A literal API or preprocessor dependency is stronger than a match to
    # common words in an unrelated method. Keep adjacent implementation files.
    strong={p.rsplit('.',1)[0]for _,p,_,_,kind in featured if kind in ('config','clock')}
    def extra(path,left,right):
        if not strong or path.rsplit('.',1)[0] not in strong:return 0
        if wants_time:
            if any(_TIME_API.search(x)for x in store[path][left:right]):return 31
            if not rank(lex(path)):return 0
        return 15
    hits=[(score+extra(path,l,r),path,l,r,nm)for score,path,l,r,nm in hits]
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
    counts=collections.Counter()
    for score,path,left,right,kind in sorted(featured,key=lambda z:(-z[0],z[1],z[2])):
        if counts[kind]>=dict(clock=3,config=2,docs=2)[kind]:continue
        if choose(path,left,right,int(limit*.32)):counts[kind]+=1
    # Select the highest-ranked functions first. Non-code and sparse line hits
    # remain candidates but cannot crowd out a strong identifier match.
    names=[];seeds=[]
    for score,path,start,end,name in hits:
        if len(names)>=3 or length>limit*.41:break
        if not name:continue
        if choose(path,start,end,int(limit*.61)):
            names.append(name);seeds.append((path,start,end,name))
    for path,left,right in _symbol_windows(store,selected):
        if choose(path,left,right,int(limit*.87)):break
    # Link an actual CONFIG branch to its macro users in the same tree.
    for path,left,right in _related_windows(store,selected):
        choose(path,left,right,int(limit*.83))
    # Use a frozen copy so a linked symbol cannot seed unbounded traversal.
    # If a named source contains both a parser and returned diagnostic
    # constants, follow those returns before unrelated option handlers.
    for _,path,l,r,name in hits:
        if not name or path not in selected or path.split('/')[-1].split('.')[0].casefold() not in goal:continue
        if not any(_RETURN.match(x) for x in store[path][l:r]):continue
        if not (goal & lex(name)) or (path,l,r,name)in seeds:continue
        if choose(path,l,r,int(limit*.65)):seeds.append((path,l,r,name))
    initial={k:set(v) for k,v in selected.items()}
    for path,left,right in _boundary_links(store,initial,seeds,rank,affinity,cfg,normalize):
        if length>limit*.75:break
        choose(path,left,right,int(limit*.80))
    visible={k:set(v)for k,v in selected.items()}
    readers=[]
    if limit>=10000:
        readers=list(_bitmap_consumers(store,visible))
        for item in readers:
            choose(*item,int(limit*.85))
    # Include a small number of literal call sites from the same public snapshot.
    if names:
        uses=[]
        rx=re.compile(r'\b('+'|'.join(map(re.escape,names))+r')\b')
        for path,rows in store.items():
            for i,line in enumerate(rows):
                m=rx.search(line)
                if not m or DECL.match(line) or i in selected.get(path,set()):continue
                uses.append((names.index(m[1]),-affinity(path),path,i))
        for _,_,path,i in sorted(uses):
            if length>limit*.80:break
            choose(path,max(0,i-3),min(i+4,len(store[path])),int(limit*.85))
    # Keep the overall transport budget. Related declarations displace
    # only the lowest-priority lexical matches, never already selected text.
    room=min(limit-400,length+1000)
    for path,left,right in _related_windows(store,selected):
        choose(path,left,right,room)
    # For a command parser, include its actual dispatch and exit path.
    for path,start,end,name in seeds:
        if not (goal&lex(path.split('/')[-1])):continue
        for i,row in enumerate(store[path]):
            if re.match(r'^int\s+main\s*\(',row):
                last=next((j+1 for j in range(i+1,min(i+91,len(store[path]))) if store[path][j].startswith('}')),min(i+12,len(store[path])))
                choose(path,i,last,int(limit*.945))
    # Use only the unfilled share after selecting the parser and its entry point.
    if limit>=10000:
        for included,left,right in list(_option_boundaries(store,selected))[:6]:
            choose(included,left,right,limit-400)
    aligned={k for k in selected if k in {q[0] for q in seeds}}
    for score,path,start,end,name in sorted(hits,key=lambda v:(v[1] not in aligned, -v[0],v[1],v[2])):
        if length>limit-490:break
        if length>limit*.72 and path not in selected:continue
        if strong and length>limit*.62 and path.rsplit('.',1)[0]not in strong:continue
        choose(path,start,end,limit-400)
    # The conservative selector accounts for a full heading per lookup.
    # Use the measured residual once, without displacing any original line.
    links=_links_for_reads(store,visible,seeds,rank)
    return _enrich(store,selected,links,limit,readers,goal)


def _enrich(store,selected,links,limit,readers=(),explicit=frozenset()):
    def render(chosen):
        out=['Public text search, with original line numbers and explicit gaps. All other source remains available by request.']
        for path,lines in chosen.items():
            out.append('FILE '+path)
            prev=None
            for n in sorted(lines):
                if prev is not None and prev+1!=n:out.append('...')
                out.append(str(n+1)+' '+store[path][n]);prev=n
        return '\n'.join(out)+'\n'
    chosen={path:set(rows)for path,rows in selected.items()}
    result=render(chosen)
    if len(result.encode())>limit:return ''
    def add(path,first,end):
        nonlocal result
        if not 0<=first<end<=len(store[path]):return
        prev=chosen.get(path,set())
        extra=set(range(first,end))-prev
        if not extra:return
        if sum(len(store[path][n].encode()) for n in extra)>limit-len(result.encode())+6*len(extra):return
        proposal=dict(chosen)
        proposal[path]=prev|extra
        text=render(proposal)
        if len(text.encode())<=limit:
            chosen[path]=proposal[path]
            result=text
    for i,(path,first,end) in enumerate(links):
        if i>=30:break
        add(path,first,end)
    for path,indices in list(chosen.items()):
        ids=sorted(indices)
        for a,b in zip(ids,ids[1:]):
            if 1<b-a<=5:add(path,a+1,b)
    for proposal in _reader_groups(store,chosen,readers,explicit):
        text=render(proposal)
        if len(text.encode())<=limit:
            return text
    return result


def repeated_ranges(excerpt,records):
    """Count exact duplicate source lines. No content, paths or model outputs are returned."""
    if not isinstance(excerpt,str) or not isinstance(records,list) or not 1<=len(records)<=128:return
    if not excerpt.startswith('Public text search, with original line numbers and explicit gaps.'):return
    known={};name=None
    for row in excerpt.splitlines()[1:]:
        if row.startswith('FILE '):
            name=row[5:]
            if not name or '..' in name.split('/') or name.startswith(('/','\\')):return
            continue
        if row=='...':continue
        idx,sep,line=row.partition(' ')
        if not name or not sep or not idx.isdecimal() or len(idx)>8 or int(idx)<1:return
        if (name,idx) in known:return
        known[name,idx]=line
    total=overlap=0
    digests={}
    for packet in records:
        if type(packet)is not dict:return
        request=packet.get('request');data=packet.get('response')
        if type(request)is not dict or type(data)is not dict:return
        if request.get('query') or request.get('names')or 'error'in data:continue
        path=data.get('path');rows=data.get('rows');key=data.get('sha256')
        if not isinstance(path,str)or not path or '..'in path.split('/') or path.startswith(('/','\\')):return
        if not isinstance(key,str)or not re.fullmatch('[a-f0-9]{64}',key):return
        if digests.setdefault(path,key)!=key:return
        if type(rows)is not list or len(rows)>48 or type(data.get('start')) is not int:return
        for pos,row in enumerate(rows,data['start']):
            if not isinstance(row,str):return
            idx,sep,line=row.partition(' ')
            if not sep or pos<1 or idx!=str(pos):return
            total+=1
            if (path,idx)in known:
                if known[path,idx]!=line:return
                overlap+=1
            known[path,idx]=line
    if total and overlap:
        return dict(requested=total,overlap=overlap)


def delivery_pressure(*,balance,last_input,calls,turns,attempted,closed):
    """Early guidance only. Historical input is not a debit or permission to dispatch.
    The independent byte-level reserve remains the only token admission criterion.
    """
    if type(attempted)is not bool or type(closed)is not bool:return
    if not all(type(x)is int and x>=0 for x in (balance,last_input,calls,turns)):return
    if closed or attempted or not balance or not calls or not turns or not last_input:return
    # Forecast another full tool round, a first write, potential revision and ACK.
    # The proportional term includes repeated framing. Never change an actual allowance.
    planning=last_input*8+2*32768+24000
    if balance>planning and calls<12:return
    if balance<=last_input*3:return
    return dict(phase='review_before_write',last_input=last_input,lookups=calls,margin=balance-planning,
                text=('现在先核对完整交付需要什么。后续每次请求都会重发历史原文，网关还需按序列化字节预留空间。'
                      '请给审核后可能需要的修订和最终回执留出余量。材料已齐就本轮提交。'
                      '如确实缺原文，只查一个会直接改变方案的事实，避免展开整份头文件和无关的调用链。'))


def switch_scope(excerpt):
    """Count source-visible classifications only. Do not propose a value, identifier or patch."""
    if not isinstance(excerpt,str) or len(excerpt)>12000:return
    if not excerpt.startswith('Public text search, with original line numbers and explicit gaps.'):return
    cases=set();returns=set();labels=set();duplicated=set()
    seen=set();name=None;within=False;pending=set();used=set()
    for row in excerpt.splitlines()[1:]:
        if row.startswith('FILE '):
            name=row[5:]
            if not name or name in seen or '..'in name.split('/')or name.startswith(('/','\\')):return
            seen.add(name);within=False;pending.clear();continue
        if row=='...':
            within=False;pending.clear();continue
        n,space,line=row.partition(' ')
        if not name or not space or not n.isdecimal():return
        if name.endswith(('.h','.hpp')):
            if m:=_MACRO.match(line):
                if m[1]in labels:duplicated.add(m[1])
                labels.add(m[1])
            continue
        if not name.endswith(('.c','.cc')):continue
        if re.match(r'^\s*switch\s*\(.*\)\s*\{\s*$',line):
            within=True;pending.clear();used.clear()
        if not within:continue
        if line.strip()=='}':
            if len(used)>=2:
                cases.update(key for key,ret in used)
                returns.update(ret for key,ret in used)
            within=False;pending.clear();continue
        if m:=_FAMILY.match(line):
            pending.add(m[1]);continue
        if m:=_RETURN.match(line):
            for key in pending:used.add((key,m[1]))
        if line.strip():pending.clear()
    if len(cases)<3 or len(returns)<2 or not cases<=labels or not returns<=labels or duplicated&(cases|returns):return
    groups=collections.Counter('_'.join(t.split('_')[:2])+'_'for t in cases)
    for prefix,count in groups.items():
        if count<3:continue
        related={n for n in labels if n.startswith(prefix)}
        if not related-cases:continue
        note=dict(cases=len(cases),returns=len(returns),related_declarations=len(related),
                    text=('当前原文有多组分支标签和符号返回值。先核对各组输入如何分区、返回值在哪声明、实际消费者怎样区分它们。'
                          '一个条件表达式对两组输入同时为真，不能单独证明它们的标识相同。若多个输入合并为一个结果，必须有接口契约支持。'
                          '仅凭已有标签、同样的功能或编号相似不能证明等价。核对新增声明的兼容性及原有分支与缺省行为。'))

        contrast=partition_contrast(excerpt)
        if contrast:
            note['contrasting_groups']=contrast
            note['text']+=(' 摘录里存在同组输入在另一处分支对应不同返回常量值的反例。'
                           '在检索结束前，用这组已有输入检验自己的分类依据。检查结果类型、声明和下游按值判断。'
                           '已有常量的范围是否封闭需要证据，声明顺序也不能证明两个结果等价。')
        return note


def retrieval_volume(projected, calls, attempted):
    """Describe only measured tool text in an already verified source projection.

    This quantity is neither a token estimate nor a limit. It is used only to
    replace overlapping planning reminders during an open read phase.
    """
    if (attempted is not False or type(calls) is not int or not 8 <= calls <= 128
            or type(projected) is not list or not 6 <= len(projected) <= calls):
        return
    unique_calls = set()
    windows = set()
    count = size = 0
    fields = {'call', 'origin', 'lookup', 'original_sha256', 'payload_sha256', 'before', 'after', 'rows'}
    for item in projected:
        if not isinstance(item, dict) or set(item) != fields:
            return
        if not all(type(item[key]) is str for key in ('call','origin','lookup','original_sha256','payload_sha256')):
            return
        if (not 1 <= len(item['call']) <= 160 or item['call'] in unique_calls
                or item['lookup'] in windows or not re.fullmatch('[a-f0-9]{12}', item['lookup'])
                or not re.fullmatch('[a-f0-9]{32}', item['origin'])
                or not all(re.fullmatch('[a-f0-9]{64}', item[k]) for k in ('original_sha256','payload_sha256'))
                or item['original_sha256'] == item['payload_sha256']):
            return
        if (not all(type(item[k]) is int for k in ('before','after','rows'))
                or not 0 < item['after'] < item['before'] <= 65536 or not 0 <= item['rows'] <= 48):
            return
        unique_calls.add(item['call'])
        windows.add(item['lookup'])
        size += item['after']
        count += item['rows']
    if size < 10000 or count < 128:
        return
    message = (f'本轮历史内的 {len(windows)} 份检索回执含 {count} 行结果，序列化后共 {size} 字节，含重复行。'
               '后续调用会重发历史。先核对拟改的原文与直接调用方，证据已足就立即提交完整改动和报告。'
               '若仍缺证据，只补查会影响改动的一小段原文，给审核、修订与回执留出空间。')
    return dict(receipts=len(windows), rows=count, encoded_bytes=size, text=message)


def _partition_records(numbered):
    """Read a complete, gap-free, non-nested C switch with simple exits and a default."""
    if not 5 <= len(numbered) <= 256:
        return
    grouped = []
    separated = {}
    seen = set()
    pending = set()
    default = False
    terminal = False
    last = numbered[0][0]
    for index, raw in numbered[1:]:
        if index != last + 1:
            return
        last = index
        line = raw.strip()
        if not line:
            continue
        if terminal:
            if line == '}' and index == numbered[-1][0] and not pending:
                return grouped, separated
            return
        if default:
            if re.fullmatch(r'return\s+(?:false|[A-Z][A-Z0-9_]*)\s*;', line):
                terminal = True
                continue
            return
        if line == 'default:' and not pending and seen:
            default = True
            continue
        label = _FAMILY.fullmatch(line)
        if label:
            if label[1] in seen:
                return
            seen.add(label[1])
            pending.add(label[1])
            continue
        if not pending:
            return
        if line in ('break;', 'return true;'):
            if len(pending) > 2:
                grouped.append(frozenset(pending))
        elif result := _RETURN.fullmatch(line):
            separated.update({name: result[1] for name in pending})
        else:
            return
        pending.clear()


def partition_contrast(excerpt):
    """Check an inference using only existing labels and explicit literal declarations.

    Return no source tokens or example answers. Do not infer a result for an unmatched input.
    """
    if (not isinstance(excerpt, str) or len(excerpt) > 12000
            or not excerpt.startswith('Public text search, with original line numbers and explicit gaps.')):
        return
    files = set()
    defined = set()
    literals = {}
    groups = collections.defaultdict(list)
    returns = collections.defaultdict(list)
    current = None
    points = []
    control = None
    previous = 0
    for row in excerpt.splitlines()[1:]:
        if row.startswith('FILE '):
            current = row[5:]
            if (not re.fullmatch(r'[a-zA-Z0-9_+./-]+', current) or current in files
                    or set(current.split('/')) & {'', '.', '..'}):
                return
            files.add(current)
            points = []
            previous = 0
            continue
        if row == '...':
            points = []
            continue
        number, space, line = row.partition(' ')
        if not current or not space or not re.fullmatch('[1-9][0-9]{0,7}', number):
            return
        n = int(number)
        if n <= previous:
            return
        previous = n
        if current.endswith(('.h', '.hpp')):
            macro = _MACRO.match(line)
            if not macro:
                continue
            symbol = macro[1]
            if symbol in defined:
                return
            defined.add(symbol)
            rhs = line[macro.end():].strip()
            if rhs.startswith('(') and rhs.endswith(')'):
                rhs = rhs[1:-1].strip()
            m = re.fullmatch(r'(0[xX][a-fA-F0-9]{1,8}|0|[1-9][0-9]{0,8})[uU]?', rhs)
            if m:
                literals[symbol] = int(m[1], 0)
            continue
        if not current.endswith('.c'):
            continue
        m = re.fullmatch(r'\s*switch\s*\(\s*([a-zA-Z_]\w*(?:\([a-zA-Z_]\w*\)|->\w+)?)\s*\)\s*\{\s*', line)
        if m:
            if points:
                return
            points = [(n, line)]
            control = (current, m[1])
            continue
        if points:
            points.append((n, line))
            if line.strip() != '}':
                continue
            event = _partition_records(points)
            points = []
            if not event:
                continue
            shared, results = event
            if shared and not results:
                groups[control].extend(shared)
            if results and not shared:
                returns[control].append(results)
    contrasts = set()
    for kind in groups.keys() & returns.keys():
        for siblings in groups[kind]:
            if not siblings <= literals.keys() or len({literals[k] for k in siblings}) != len(siblings):
                continue
            for mapping in returns[kind]:
                common = siblings & mapping.keys()
                if len(common) < 2 or common == siblings or not {mapping[x] for x in common} <= literals.keys():
                    continue
                if len({literals[mapping[k]] for k in common}) >= 2:
                    contrasts.add((kind, siblings))
    if contrasts:
        return len(contrasts)


def brief_recovery(*, active, elapsed_turns, read_count, used, balance, last_input,
                   waiting, closed, drafting, receipt):
    """Guidance for the initial read in a small carried-over window only.
    This neither changes tool availability nor estimates a payable token amount.
    """
    if type(active) is not bool or any(v is not False for v in (waiting, closed, drafting, receipt)):
        return
    if not all(type(v) is int and v >= 0 for v in (elapsed_turns,read_count,used,balance,last_input)):
        return
    if read_count or balance < 2048 or balance + used > 140000:
        return
    if active:
        if elapsed_turns != 1 or not 6500 <= last_input <= used or balance > 120000:
            return
        plan = ('先确认题面附带的源码能否支持一份完整改动。证据充足就直接交付。'
                '如确需查缺，只读会改变决定的短区间，避免向多个方向并行展开。')
    else:
        if elapsed_turns or used or last_input or balance > 95000:
            return
        plan = ('请先用 source_view 按路径核对拟修改的短区间。'
                '把重复搜索和额外追查省下来，核对清楚即提交完整修改和报告。')
    return dict(initial=balance+used,previous_context=last_input,
                text=('剩余预算还需覆盖每次重发的输入、完整输出和确认。'
                      '下一轮的输入预留可能超过余额。'+plan+
                      '保留工具取证和验证步骤，缺少依据时不能猜测或声称已验证。'))
