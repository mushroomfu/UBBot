"""Generate an inventory of declarations for directories matching public configuration names."""
import re
def source_map(cache,env):
    words={s.lower() for cfg in env.get('required_configs',[]) for s in re.findall(r'[a-zA-Z][a-zA-Z0-9]{2,}',cfg)}
    groups={}
    for f in sorted((cache/'project').rglob('*')):
        if not f.is_file() or f.suffix not in ('.c','.h'):continue
        rel=f.relative_to(cache/'project')
        grouping=set(part.lower()for part in rel.parent.parts)&words
        groups.setdefault(rel.parent,dict(weight=len(grouping),files=[]))['files'].append(f)
    decl=re.compile(r"^(?:(?:static|inline|extern|const|__always_inline)\s+)*(?:(?:struct|enum)\s+)?[a-zA-Z_]\w*(?:\s+|\s*\*+)([a-zA-Z_]\w*)\s*\(")
    names=sorted(groups,key=lambda x:(-groups[x]['weight'],x.as_posix()))
    peak=max([g['weight']for g in groups.values()]+[0])
    out=['Public configuration terms: '+', '.join(sorted(words)), 'Directory inventory (lexical overlap, then alphabetical)']
    out.extend(f"{groups[k]['weight']} {k.as_posix()} ({len(groups[k]['files'])} files)"for k in names)
    out.append('C declarations from the highest overlap directories (alphabetical; use source_view for exact lines)')
    for k in names:
        if not peak or groups[k]['weight']!=peak:continue
        for f in groups[k]['files']:
            rows=f.read_text(encoding='utf-8',errors='replace').splitlines()
            out.append(f.relative_to(cache/'project').as_posix())
            out.extend(f"  {i} {match[1]}"for i,row in enumerate(rows,1)if (match:=decl.match(row)))
    return '\n'.join(out)+'\n'
