# SPDX-License-Identifier: MulanPSL-2.0
"""Bounded preflight of a proposed source edit against the supplied snapshot.

This advisory neither compiles nor modifies files. Missing symbols in a sparse
snapshot still require a check against the actual dependency in the real build.
"""
from __future__ import annotations

from collections import Counter
import re
import hashlib


def _code(text):
    return re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'',
                  ' ', text, flags=re.S)


def _names(text):
    return set(re.findall(r"\b[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+\b", text))


def _case_results(text):
    # Only straight-line groups with a single symbolic return. Ignore groups
    # with a computation, conditional, macro invocation or nested block.
    label = r"case\s+([A-Z][A-Z0-9_]+)\s*:"
    pattern = re.compile(r"\b((?:case\s+[A-Z][A-Z0-9_]+\s*:\s*)+)return\s+([A-Z][A-Z0-9_]+)\s*;")
    for group in pattern.finditer(text):
        for item in re.findall(label, group[1]):
            yield item, group[2]


def _new_family_aliases(before, after):
    """Flag a new alias only if at least two old families establish a mapping."""
    original = Counter(_case_results(before))
    new = Counter(_case_results(after)) - original
    if not new:
        return
    # A symbolic result suffix of two or more components must occur between
    # a stable identifier prefix and a stable member suffix on both old rows.
    prefixes = {}
    for symbol, result in original:
        bits = result.split("_")
        for i in range(1, len(bits) - 1):
            tag = "_".join(bits[i:])
            base, sep, member = symbol.partition("_" + tag + "_")
            if sep and base and member:
                key = (base, member, "_".join(bits[:i]))
                prefixes.setdefault(key, {})[result] = tag
    seen = set()
    for symbol, result in new:
        for (base, member, destination), mapping in prefixes.items():
            if len(mapping) < 2 or result not in mapping:
                continue
            if not (symbol.startswith(base + "_") and symbol.endswith("_" + member)):
                continue
            tag = symbol[len(base) + 1: -len(member) - 1]
            pair = (base, tag, result)
            if not tag or tag == mapping[result] or pair in seen:
                continue
            seen.add(pair)
            yield symbol, result



def _straight_switches(text):
    """Index only unique, simple switches that return literal identifiers."""
    if type(text)is not str or len(text)>524288 or 'switch' not in text:
        return {}
    token = re.compile(r'\s*(?:case\s+(?P<case>[A-Z][A-Z0-9_]{1,95})\s*:|'
                       r'return\s+(?P<value>[A-Z][A-Z0-9_]{1,95})\s*;|(?P<other>default)\s*:)')
    header=re.compile(r'(?m)^(?!typedef\b)(?:[A-Za-z_]\w*[ \t]+){1,4}([A-Za-z_]\w*)\s*\([^();#{}]{0,512}\)\s*\{')
    names=Counter(h[1] for h in header.finditer(text))
    graph={}
    seen=set()
    switched=re.compile(r'\bswitch\s*\(\s*([A-Za-z_][A-Za-z0-9_]*(?:\s*\(\s*\w+\s*\))?)\s*\)\s*\{')
    for head in switched.finditer(text):
        candidates=list(header.finditer(text,max(0,head.start()-4096),head.start()))
        if not candidates or names[candidates[-1][1]]!=1:
            continue
        owner=candidates[-1]
        if re.search(r'[{}#]',text[owner.end():head.start()]):
            continue
        key=(owner[1],re.sub(r'\s+','',head[1]))
        if key in seen:
            graph.pop(key,None)
            continue
        seen.add(key)
        end=text.find('}',head.end(),head.end()+32768)
        if end<0:
            continue
        section=text[head.end():end].strip()
        paths={};held=[];fallback=None;start=0
        while start<len(section):
            match=token.match(section,start)
            if not match or fallback is not None:
                break
            if match['value']:
                if not held:
                    break
                if held==[None]:
                    fallback=match['value']
                else:
                    paths.update({symbol:match['value']for symbol in held})
                held=[]
            elif match['other']:
                if held:
                    break
                held=[None]
            else:
                label=match['case']
                if label in held or label in paths or None in held:
                    break
                held.append(label)
            start=match.end()
        if start==len(section) and fallback and not held and 8<=len(paths)<=256:
            graph[key]=(paths,fallback)
    return graph


def _parallel_return_alias(old, new):
    """Find a new cross-family merge when a variant has different source and result spellings.

    Use only sibling groups already in one unchanged selector. There is no
    claim that similar names imply any particular correct return value.
    """
    if old==new or 'case' not in new or new.count('case')<=old.count('case'):
        return
    prior=_straight_switches(old)
    if not prior:
        return
    for key,(updated,otherwise) in _straight_switches(new).items():
        if key not in prior:
            continue
        original,fallback=prior[key]
        if (otherwise!=fallback or not original.items()<=updated.items()
                or len(updated)-len(original)<2):
            continue
        fresh=sorted(updated.keys()-original.keys())
        destinations={updated[v]for v in fresh}
        if len(destinations)!=1:
            continue
        result,=destinations
        if result not in original.values():
            continue
        families={};prefixes=set();edges={};valid=True
        for name,outcome in original.items():
            words=outcome.rsplit('_',2)
            if len(words)!=3 or not all(words):
                valid=False;break
            target,group,version=words
            split=name.split('_'+group+'_')
            if len(split)!=2 or not split[0]:
                valid=False;break
            prefix,member=split
            variant,sep,suffix=member.partition('_')
            if not variant or not sep or not suffix:
                valid=False;break
            prefixes.add((prefix,target))
            if edges.setdefault(version,variant)!=variant:
                valid=False;break
            families.setdefault(group,{}).setdefault(version,set()).add(suffix)
        if not valid or len(prefixes)!=1 or len(families)<2 or len(edges)<2 or len(set(edges.values()))!=len(edges):
            continue
        prefix,_=next(iter(prefixes))
        if not all(set(group)==set(edges)for group in families.values()):
            continue
        common=set.intersection(*(members for group in families.values()for members in group.values()))
        if len(common)<2:
            continue
        refs=set();tails=set()
        for name in fresh:
            if not name.startswith(prefix+'_'):
                break
            parts=name[len(prefix)+1:].split('_',2)
            if len(parts)!=3 or not all(parts):
                break
            group,variant,member=parts
            refs.add((group,variant));tails.add(member)
        else:
            if len(refs)!=1 or not tails<=common or len(tails)!=len(fresh):
                continue
            group,variant=next(iter(refs))
            if group in families or variant not in edges.values() or variant==edges[result.rsplit('_',1)[-1]]:
                continue
            yield fresh[0],result


def _status_transitions(before, after):
    """Flag replacements of a literal status in calls to the same notifier."""
    pattern = re.compile(
        r"\b(\w+_(?:status|state))\s*\(\s*([A-Za-z_]\w*)\s*,\s*"
        r"(0|[A-Z][A-Z0-9]*_[A-Z0-9_]+)\s*\)\s*;")
    old, new = Counter(pattern.findall(before)), Counter(pattern.findall(after))
    removed = {(name, arg) for name, arg, val in old - new if val == "0"}
    for name, arg, val in sorted(new - old):
        if (name, arg) in removed and val != "0":
            yield name, val


def _result_family_proofs(old, new):
    """Infer sibling scope only from multiple existing result families."""
    previous = set(_case_results(old))
    current = set(_case_results(new))
    if not current - previous:
        return
    by_prefix = {}
    for identifier, result in previous:
        fields = result.split("_")
        for offset in range(1, len(fields) - 1):
            family = "_".join(fields[offset:])
            start, delim, end = identifier.partition("_" + family + "_")
            if start and delim and end:
                by_prefix.setdefault((start, "_".join(fields[:offset])), {}).setdefault(end, set()).add(result)
    emitted = set()
    for source, result in sorted(current - previous):
        for (prefix, result_key), old_suffixes in by_prefix.items():
            if not result.startswith(result_key + "_"):
                continue
            family = result[len(result_key) + 1:]
            group = prefix + "_" + family + "_"
            if not source.startswith(group) or group in emitted:
                continue
            common = {tail for tail, cases in old_suffixes.items() if len(cases) >= 2}
            if len(common) < 2 or source[len(group):] not in common:
                continue
            emitted.add(group)
            candidates = {group + tail for tail in common}
            matching = {label for label, code in current if code == result}
            yield result, {code for _, code in previous}, candidates - matching


def _only_initializer_changed(src, dst):
    # A declaration may be the whole change. Follow copying separately.
    pat = re.compile(r"\b((?:struct\s+\w+|\w+_t)\s+(\w+))\s*=\s*\{\s*0\s*\}\s*;")
    for m in pat.finditer(dst):
        without = dst[:m.start()] + m[1] + ";" + dst[m.end():]
        if without != src:
            continue
        tail = dst[m.end():].split("\n}", 1)[0]
        key = re.escape(m[2])
        copied = re.findall(r"\b"+key+r"\.\w+\s*=\s*(\w+)->\w+\s*;", tail)
        if (any(count >= 2 for count in Counter(copied).values()) and re.search(r"&"+key+r"\b",tail)
                and any(re.search(r"\b"+re.escape(origin)+r"->\w+\.\w+",tail)for origin in set(copied))):
            return True
    return False


def _only_message_changed(old, new):
    # Separate edits to diagnostics from changes to the option validation itself.
    pattern = re.compile(r'(?m)^\s*#\s*define\s+([A-Z][A-Z0-9_]*_MSG)\s+"[^"\n]+"\s*$')
    a, b = set(pattern.findall(old)), set(pattern.findall(new))
    if len(a-b) != 1 or len(b-a) != 1 or not re.search(r'\b(?:strcmp|strcasecmp|strncmp|strncasecmp|strstr|memcmp)\s*\(', _code(old)):
        return False
    renamed = re.sub(r"\b"+re.escape(next(iter(b-a)))+r"\b", next(iter(a-b)), _code(new))
    return " ".join(renamed.split()) == " ".join(_code(old).split())


def _direct_writes(source):
    """Bind simple non-pointer field assignments to a single local declaration."""
    for scope in re.split(r'(?m)^}',source):
        declarations = {}
        for match in re.finditer(r'(?m)^[ \t]*([a-zA-Z_]\w*_t)[ \t]+([a-zA-Z_]\w*)'
                                 r'[ \t]*(?:=[ \t]*\{[ \t]*0[ \t]*\})?[ \t]*;',scope):
            declarations.setdefault(match[2],[]).append((match[1],match.end()))
        for write in re.finditer(r'(?m)^[ \t]*([a-zA-Z_]\w*)\s*\.\s*([a-zA-Z_]\w*)\s*=(?!=)',scope):
            found = declarations.get(write[1],[])
            if len(found) == 1 and found[0][1] <= write.start():
                yield found[0][0],write[1],write[2]


def _collect_members(source, types, known, uncertain):
    """Record only plain typedef structs. Skip macros, nested layouts and duplicate types."""
    if 'typedef' not in source or not any(label in source for label in types):
        return
    for decl in re.finditer(r'\btypedef\s+struct(?:\s+\w+)?\s*\{([^{}]{1,4000})\}\s*(\w+)\s*;',source):
        ty=decl[2]
        if ty not in types:
            continue
        body=decl[1].strip()
        if not body.endswith(';'):
            uncertain.add(ty)
            continue
        fields=set()
        for item in body[:-1].split(';'):
            name=re.fullmatch(r'\s*(?:(?:const|volatile|unsigned|signed|struct|enum|long|short)\s+){0,3}'
                              r'[a-zA-Z_]\w*(?:\s+\**|\s*\*+\s*)([a-zA-Z_]\w*)\s*(?:\[\s*\d+\s*\])?\s*',item)
            if not name:
                uncertain.add(ty)
                break
            fields.add(name[1])
        if ty in known and known[ty]!=fields:
            uncertain.add(ty)
        known[ty]=fields


def _changed_return_only(before, after, requirement):
    """Only ask about the diagnostic when both it and validation are explicitly requested."""
    if not isinstance(requirement,str) or not re.search(r'诊断|错误提示|报错|diagnostic|error message',requirement,re.I):
        return False
    if not re.search(r'输入|参数|前缀|选项|input|argument|prefix|option',requirement,re.I):
        return False
    old,new=before.splitlines(),after.splitlines()
    if len(old)!=len(new):
        return False
    delta=[(a,b)for a,b in zip(old,new)if a!=b]
    if len(delta) != 1:
        return False
    pair = [re.fullmatch(r'\s*return\s+([-+]?\d{1,9})\s*;\s*', line) for line in delta[0]]
    return bool(all(pair) and int(pair[0][1]) != int(pair[1][1]))


# SPDX-License-Identifier: MulanPSL-2.0
"""Advisory evidence for narrow changes whose compound condition was left alone."""

def _delimiter_only(src, dst):
    # Only flag one literal separator change with otherwise identical C tokens.
    # Keep string contents intact, including escaped quotes and comment markers.
    tokens = re.compile(r'''//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[A-Za-z_]\w*|\d+|[^\s]''',re.S)
    def stream(code):
        return [m[0]for m in tokens.finditer(code)if not m[0].startswith(('/*','//'))]
    if 'strtok' not in src or 'strtok' not in dst:
        return False
    left,right=stream(src),stream(dst)
    if len(left)!=len(right):return False
    edits=[i for i,(a,b)in enumerate(zip(left,right))if a!=b]
    if len(edits)!=1:return False
    pos=edits[0]
    if not all(re.fullmatch(r'"[^\w"\\\r\n]{1,8}"',v) for v in (left[pos],right[pos])):return False
    if not set(left[pos][1:-1])<set(right[pos][1:-1]):return False
    if pos<4 or pos+1>=len(left) or left[pos+1]not in (',',')'):return False
    return (left[pos-4]in ('strtok','strtok_r')and left[pos-3]=='('and left[pos-1]==','
            and re.fullmatch(r'[A-Za-z_]\w*',left[pos-2])is not None)

def _unchanged_numeric_gate(src,dst):
    # Recognize a direct numeric definition guarded by an unmodified
    # tristate test. Ignore nested blocks and changed guards.
    pattern=re.compile(r'(?m)^[ \t]*#\s*if[ \t]+IS_ENABLED[ \t]*\([ \t]*(CONFIG_[A-Z0-9_]+)[ \t]*\)[ \t]*\n'
                       r'[ \t]*#[ \t]*define[ \t]+([A-Z_][A-Z0-9_]*)[ \t]+([^\n\\]+)\n'
                       r'[ \t]*#[ \t]*else[ \t]*\n'
                       r'[ \t]*#[ \t]*define[ \t]+\2[ \t]+([^\n\\]+)\n'
                       r'[ \t]*#[ \t]*endif\b')
    def guards(text):
        out={}
        for row in pattern.finditer(text):
            key=row[1],row[2]
            if key in out:return {}
            out[key]=(row[3].strip(),row[4].strip())
        return out
    before,after=guards(src),guards(dst)
    for k in sorted(before.keys()&after.keys()):
        flag,quantity=k
        a,b=before[k];u,v=after[k]
        if b!=v or a==u:continue
        if not all(re.search(r'\b'+re.escape(flag)+r'\b',value) and re.search(r'\+|<<|>>|\*|/',value)for value in [a,u]):continue
        if not re.fullmatch(r'[A-Za-z0-9_ \t,.()+*/<>-]+',u):continue
        yield flag,quantity

def _review_local_transitions(before,after,requirement):
    for path,updated in sorted(after.items()):
        original=before.get(path)
        if not path.endswith(('.c','.cc','.h','.hpp'))or not isinstance(original,str)or original==updated:continue
        if (isinstance(requirement,str) and re.search(r'\b(?:invalid|reject|unsupported|diagnostics?|prefix(?:es)?)\b|诊断|错误|前缀|不支持|无效',requirement,re.I)
                and _delimiter_only(original,updated)):
            yield dict(path=path,level='warning',code='widened_separator_only',
                message='Only the tokenizer separator set grew. Verify whether this admits additional input. Trace an unsupported prefix, the exit status and the exact diagnostic option, then repeat for valid input.')
        for label,result in _unchanged_numeric_gate(_code(original),_code(updated)):
            yield dict(path=path,level='warning',code='numeric_config_selection',
                message=f'Check the existing IS_ENABLED({label}) condition as well as the arithmetic for {result}. Verify which branch is selected for a defined non-boolean value and for an absent option. Confirm the type in the configuration source.')



def _input_calls(source):
    """Count direct standalone calls by callee and argument text, ignoring comments.
    Do not infer signatures from macros, declarations, conditionals or fragments.
    """
    calls=Counter()
    for line in _code(source).splitlines():
        if len(line)>1024:continue
        match=re.fullmatch(r'\s*([a-z][a-zA-Z0-9_]{2,})\s*\(([^;{}]*)\)\s*;\s*',line)
        if not match or match[1] in ('if','for','return','while','switch','sizeof','assert','static_assert','typeof'):continue
        args=match[2]
        if args.count('(')!=args.count(')') or args.count('[')!=args.count(']'):continue
        # Ignore log-only literal or arity-free changes.
        if not re.search(r'\b[A-Za-z_]\w*\b',args):continue
        calls[(match[1],re.sub(r'\s+','',args))]+=1
    return calls


def missing_call_context(before,after,report):
    """Ask for a review of the author's own impact explanation. No report generation."""
    if not isinstance(report,str) or not report.strip():return []
    stated=set(re.findall(r'[A-Za-z_][a-zA-Z_0-9]*',report))
    notes=[]
    for name in sorted(before.keys() & after.keys()):
        if not name.endswith(('.c','.cc','.cpp','.h','.hpp')) or before[name]==after[name]:continue
        original=_input_calls(before[name])
        updated=_input_calls(after[name])
        added=updated-original;removed=original-updated
        left=Counter(k for k,_ in removed.elements())
        right=Counter(k for k,_ in added.elements())
        if any(left[fn]==right[fn]==1 and fn not in stated for fn in left):
            notes.append(dict(path=name,level='warning',code='input_flow_unexplained',
                message='A direct call retains its name but its input changed. Review the actual call in your edit. In your own report identify the exact caller and callee, the old and new input source, and the observable effect. If this relation does not apply, review the evidence before confirming.'))
    return notes


def _result_guards(text):
    """Look for a new sign check of a direct signed result in the same C file.

    This is a review hint, not an inference about runtime reachability. Avoid
    conversions, mixed/conditional declarations and nonliteral exit values.
    """
    if not isinstance(text, str) or len(text) > 512 * 1024:
        return set()
    code = _code(text)
    header = re.compile(
        r'(?m)^[ \t]*static[ \t]+(int[ \t]+|const[ \t]+char[ \t]*\*[ \t]*)'
        r'([A-Za-z_]\w*)\s*\([^();{}#]{0,500}\)\s*\{')
    assignment = re.compile(
        r'(?m)^[ \t]*(?P<var>[a-zA-Z_]\w*)\s*=\s*(?P<fn>[a-zA-Z_]\w*)\s*'
        r'\([^(){};#]{0,512}\)\s*;\s*'
        r'(?:if\s*\(\s*(?P=var)\s*==\s*0\s*\)\s*'
        r'(?:\{\s*continue\s*;\s*\}|continue\s*;)\s*)?'
        r'if\s*\(\s*(?P=var)\s*([<>])\s*0\s*\)\s*\{?\s*'
        r'return\s+[A-Za-z_]\w*\s*;')
    declarations = list(header.finditer(code))
    if not declarations or len(declarations) > 2048:
        return set()
    counts = Counter(m[2] for m in declarations)
    macros = set(re.findall(r'(?m)^[ \t]*#[ \t]*(?:define|undef)[ \t]+([A-Za-z_]\w*)', code))
    if macros.intersection({'int', 'if', 'return', 'continue'}):
        return set()
    directives = iter(re.finditer(r'(?m)^[ \t]*#[ \t]*(if|ifdef|ifndef|endif)\b', code))
    marker = next(directives, None)
    nesting = 0
    bodies = {}
    exits = {}
    for i, match in enumerate(declarations):
        name = match[2]
        while marker and marker.start() < match.start():
            nesting += -1 if marker[1] == 'endif' else 1
            if nesting < 0:
                return set()
            marker = next(directives, None)
        if nesting or counts[name] != 1 or name in macros:
            continue
        limit = declarations[i+1].start() if i+1 < len(declarations) else len(code)
        depth = 1
        for brace in re.finditer(r'[{}]', code[match.end():limit]):
            depth += 1 if brace[0] == '{' else -1
            if depth:
                continue
            body = code[match.end():match.end()+brace.start()]
            if '#' in body or '\\' in body or len(body) > 65536:
                break
            bodies[name] = body
            if match[1].strip() != 'int':
                break
            values = re.findall(r'\breturn\s+(-?\s*(?:0|[1-9]\d{0,3}))\s*;', body)
            if not values or len(values) != len(re.findall(r'\breturn\b', body)):
                break
            if not re.search(r'(?:\A|[;}])\s*return\s+-?\s*\d{1,4}\s*;\s*\Z', body):
                break
            exits[name] = {int(''.join(v.split())) for v in values}
            break
    guards = set()
    for caller, body in bodies.items():
        for match in assignment.finditer(body):
            var, callee, op = match.groups()
            if var in macros or caller == callee or callee not in exits:
                continue
            prefix = body[:match.start()]
            declaration = re.compile(r'(?m)^[ \t]*int\s+' + re.escape(var) + r'\s*;')
            if len(declaration.findall(prefix)) != 1:
                continue
            # Ambiguous declarations or a shadowed result make this inconclusive.
            typed = r'\b(?:int|long|short|unsigned|size_t|char|bool|u\d+|uint\d+_t)\s+' + re.escape(var) + r'\b'
            if len(re.findall(typed, body)) != 1:
                continue
            values = exits[callee]
            if (op == '>' and max(values) <= 0) or (op == '<' and min(values) >= 0):
                guards.add((caller, callee, op))
    return guards


def missing_result_path(before, after, report):
    """Compare a report's named interface with the proposed edit, never supply an edit."""
    if not isinstance(report, str) or not report.strip():
        return []
    names = set(re.findall(r'[A-Za-z_][A-Za-z_0-9]*', report))
    warnings = []
    for path in sorted(before.keys() & after.keys()):
        if not path.endswith('.c') or before[path] == after[path]:
            continue
        updated = _result_guards(after[path])
        if not updated:
            continue
        for caller, callee, op in sorted(updated - _result_guards(before[path])):
            if caller not in names or callee not in names:
                continue
            warnings.append(dict(
                path=path, level='warning', code='result_branch_unverified',
                message=f'Recheck the new result branch in {caller} against all explicit return values of {callee} in the submitted source. Trace each outcome through the caller. Reconcile the actual edits, user-visible effects and the claims in your report.'))
    return warnings



def unresolved_dependency(before, after, report):
    """Check an author's own unresolved header note against the changed C unit.

    Transitive visibility cannot be established reliably in a sparse checkout.
    Only raise an advisory when both a newly used name and the proposed header
    are explicitly identified in the same unresolved note.
    """
    if not isinstance(report,str) or len(report)>65536:
        return []
    unresolved=re.compile(
        r'未(?:确认|核实|验证|核对|确定)|尚待(?:确认|核实|核对)|不确定|待确认|'
        r'\b(?:unverified|uncertain|not (?:checked|verified|confirmed)|cannot confirm|unable to verify)\b',re.I)
    dependency=re.compile(
        r'未声明|声明可见|是否.*(?:引入|包含|声明)|需(?:要)?(?:补充|引入|包含|添加)|'
        r'\b(?:undeclared|declaration|needs? (?:a )?header|missing include|included)\b',re.I)
    header=re.compile(r'<([A-Za-z0-9_+/-]+\.h)>')
    candidates=[]
    for line in report.splitlines():
        if not 1<=len(line)<=800 or not unresolved.search(line) or not dependency.search(line):
            continue
        pending=header.findall(line)
        if len(pending)!=1 or set(pending[0].split('/'))&{'','.','..'}:
            continue
        names=set(re.findall(r'\x60([a-zA-Z_][a-zA-Z0-9_]{2,70})\x60',header.sub('',line)))
        if names:
            candidates.append((pending[0],names))
    if not candidates or len(candidates)>16:
        return []
    scan=re.compile(r'\b[A-Za-z_]\w*\b')
    include=re.compile(r'(?m)^[ \t]*#[ \t]*include[ \t]*[<"]([A-Za-z0-9_+./-]+\.h)[>"]')
    concerns=[]
    for path,source in sorted(after.items()):
        previous=before.get(path)
        if (not path.endswith(('.c','.cc','.cpp')) or not isinstance(previous,str)
                or previous==source or max(len(previous),len(source))>524288):
            continue
        updated=_code(source)
        used=set(scan.findall(updated))-set(scan.findall(_code(previous)))
        included_text=re.sub(r'//[^\n]*|/\*.*?\*/',' ',source,flags=re.S)
        includes=set(include.findall(included_text))
        for required,terms in candidates:
            if required in includes:
                continue
            stem=required.rsplit('/',1)[-1].split('.')[0]
            matches={term for term in terms & used if term==stem or term.startswith(stem+'_')}
            if not matches:
                continue
            if all(re.search(r'(?m)^[ \t]*#[ \t]*define[ \t]+'+re.escape(name)+r'\b',updated)for name in matches):
                continue
            concerns.append(dict(path=path,level='warning',code='unresolved_header_dependency',
                message='Your report leaves declaration visibility unresolved for a newly introduced name. Check the includes of this translation unit and its actual dependencies for every requested build. Reconcile the source and report before confirming.'))
            break
    return concerns



def _return_claims(report):
    """Only consider an explicit, completed change from one literal return to another."""
    if not isinstance(report, str) or len(report) > 65536:
        return []
    if '返回' not in report and 'return' not in report.lower():
        return []
    ident = r'[A-Za-z_][A-Za-z_0-9]{0,62}'
    number = r'-?(?:0|[1-9][0-9]{0,6})'
    subject = re.compile(
        r'(?:当|\b[Ww]hen\s+)\s*(' + ident + r')\s*\(\s*(' + ident +
        r'(?:\s*,\s*' + ident + r'){0,7})?\s*\)\s*(?:返回|returns?\b)\s*'
        r'(NULL|' + number + r')(?=$|[\s,，:：;；（(。]|时)')
    former = re.compile(
        r'(?:原(?:来|先|代码|实现|逻辑|分支)?|此前|之前|\bpreviously\b|\boriginally\b)'
        r'\s*(?:直接\s*)?(?:返回|return(?:ed)?\b)\s*(' + number +
        r')(?=$|[\s,，.。;；])', re.I)
    present = re.compile(
        r'(?:修改后|改为|修订后|已改为|现(?:在)?|修复后|\bnow\b|\bchanged to\b)'
        r'\s*(?:直接\s*)?(?:返回|return(?:s)?\b)\s*(' + number +
        r')\s*(?=$|[;,，。；]|\.(?![0-9]))', re.I)
    tentative = re.compile(
        r'并未|未(?:修改|改变|改为|实现)|没有(?:修改|改变|改为)|尚未|不再|仍然|仍旧|不应|'
        r'应该|建议|将来|计划|预计|拟将|待改|假设|示例代码|仅举例|若修改|如修改|本应|'
        r'\b(?:should|example|todo|proposed|not|might|would|could|later|plan)\b', re.I)
    claims = []
    fence = False
    for line in report.splitlines():
        if line.lstrip().startswith(('\x60\x60\x60', '~~~')):
            fence = not fence
            continue
        if fence or not 1 <= len(line) <= 800 or line.lstrip().startswith('>'):
            continue
        text = line.replace('\x60', '').replace('**', '')
        if tentative.search(text):
            continue
        events = list(subject.finditer(text))
        old = list(former.finditer(text))
        new = list(present.finditer(text))
        if len(events) != 1 or len(old) != 1 or len(new) != 1:
            continue
        event, previous, current = events[0], old[0], new[0]
        if not event.end() <= previous.start() < previous.end() <= current.start():
            continue
        if re.search(r'[。!?！？]|\.(?![0-9])', text[event.end():current.start()]):
            continue
        if re.match(r'\s*[-+*/%|&<>^?!=]', text[previous.end():]):
            continue
        if previous[1] == current[1] or '-0' in (event[3], previous[1], current[1]):
            continue
        claims.append((event[1], re.sub(r'\s+', '', event[2] or ''), event[3], previous[1]))
        if len(claims) > 8:
            return []
    return claims


def _direct_return(source, claim):
    """Match a unique assignment, equality guard and literal return in a simple C body."""
    if not isinstance(source, str) or len(source) > 524288 or '\\\n' in source:
        return
    callee, arguments, sentinel, previous = claim
    code = _code(source)
    if len(re.findall(r'\b' + callee + r'\s*\(', code)) > 2:
        return
    header = re.compile(
        r'(?m)^[ \t]*(?:static[ \t]+)?int[ \t]+([A-Za-z_]\w*)\s*\([^();{}#]{0,500}\)\s*\{')
    heads = list(header.finditer(code))
    if not 1 <= len(heads) <= 1024:
        return
    assignment = re.compile(
        r'(?m)^[ \t]*([A-Za-z_][A-Za-z_0-9]*)\s*=\s*' + callee + r'\s*\(\s*' +
        r'\s*,\s*'.join(arguments.split(',')) + r'\s*\)\s*;\s*'
        r'if\s*\(\s*(?:\1\s*==\s*' + sentinel + r'|' + sentinel + r'\s*==\s*\1)\s*\)'
        r'\s*\{\s*return\s+' + previous + r'\s*;\s*\}')
    hits = list(assignment.finditer(code))
    if len(hits) != 1:
        return
    hit = hits[0]
    earlier = [d for d in heads if d.end() <= hit.start()]
    if not earlier:
        return
    decl = earlier[-1]
    caller = decl[1]
    if sum(d[1] == caller for d in heads) != 1:
        return
    names = {caller, callee, hit[1], 'if', 'return', 'int', sentinel, *arguments.split(',')}
    if names & set(re.findall(r'(?m)^[ \t]*#[ \t]*(?:define|undef)[ \t]+(\w+)', code)):
        return
    nesting = 0
    for directive in re.findall(r'(?m)^[ \t]*#[ \t]*(if|ifdef|ifndef|endif)\b', code[:decl.start()]):
        nesting += -1 if directive == 'endif' else 1
        if nesting < 0:
            return
    if nesting:
        return
    depth = 1
    for brace in re.finditer(r'[{}]', code[decl.end():decl.end()+65536]):
        depth += 1 if brace[0] == '{' else -1
        if depth:
            continue
        end = decl.end()+brace.start()
        body = code[decl.end():end]
        if hit.end() > end or '#' in body or re.search(r'\bgoto\b', body):
            return
        if len(re.findall(r'\b' + callee + r'\s*\(', body)) != 1:
            return
        return (caller, hit[1], re.sub(r'\s+', '', decl[0])), re.sub(r'\s+', '', body)


def unchanged_reported_exit(before, after, report):
    """The advisory compares only an author's own report, original file and proposed edits."""
    if type(before) is not dict or type(after) is not dict or len(after) > 32:
        return []
    warnings = []
    for claim in sorted(set(_return_claims(report))):
        callee = claim[0]
        files = [p for p in after if isinstance(p, str) and p.endswith('.c')
                 and isinstance(after[p], str) and isinstance(before.get(p), str)
                 and (callee in before[p] or callee in after[p])]
        if len(files) != 1:
            continue
        path = files[0]
        a, b = _direct_return(before[path], claim), _direct_return(after[path], claim)
        if not a or not b or a[0] != b[0] or a[1] == b[1]:
            continue
        caller = a[0][0]
        if not re.search(r'(?<![A-Za-z0-9_])' + caller + r'\s*\(', report):
            continue
        warnings.append(dict(path=path, level='warning', code='return_change_unmatched',
            message=f'The report describes a changed early return after {callee}. The same direct guard and return appear in both versions of {caller}. Check this branch and reconcile your actual edit with your report.'))
    return warnings



def _unreferenced_arguments(before, after):
    """Newly introduced bare arguments that have no other local reference."""
    id_rx = re.compile(r'\b[a-z][a-z0-9_]{2,47}\b')
    args = re.compile(r'[(,]\s*([a-z][a-z0-9_]{2,47})\s*(?=[,)])')
    candidates = []
    for name, source in sorted(after.items()):
        if (not name.endswith(('.c','.cc')) or before[name]==source
                or max(len(source),len(before[name]))>524288):
            continue
        src = _code(before[name])
        dst = _code(source)
        prior = set(id_rx.findall(src))
        counts = Counter(id_rx.findall(dst))
        for term, count in Counter(args.findall(dst)).items():
            if term not in prior and counts[term]==count and 1<=count<=4:
                if re.search(r'(?m)^[ \t]*#[ \t]*include[ \t]*[<"][^>"\n]*\b'+re.escape(term)+r'\.h[>"]',source):
                    continue
                candidates.append((name,term))
    if len(candidates)>16:
        return []
    return sorted(candidates)


def _peer_arguments(text, terms):
    """A peer supplies evidence only when it includes and uses the same name."""
    if type(text)is not str or len(text)>524288:
        return set()
    if not any(term+'.h' in text for term in terms):
        return set()
    code = _code(text)
    direct = set(re.findall(r'(?m)^[ \t]*#[ \t]*include[ \t]*<([a-z][a-z0-9_]{2,47})\.h>[ \t]*$',code))
    return terms & direct & set(re.findall(r'[(,]\s*([a-z][a-z0-9_]{2,47})\s*(?=[,)])',code))


def _report_tail(after, report):
    """An unfinished inline identifier at the very end may indicate a cut-off report."""
    if type(report)is not str or not 100<=len(report)<=65536 or not after:
        return []
    last = report.rstrip().splitlines()[-1] if report.strip() else ''
    if not last or len(last)>1000 or last.lstrip().startswith(('>','~~~')) or '\\' in last:
        return []
    if '\x60\x60' in last or last.count('\x60')%2!=1:
        return []
    if not re.search(r'\x60[A-Za-z_][A-Za-z0-9_]{1,95}\Z',last):
        return []
    if sum(1 for line in report.splitlines()if line.lstrip().startswith(('\x60\x60\x60','~~~')))%2:
        return []
    return [dict(path=sorted(after)[0],level='warning',code='report_tail_unfinished',
                 message='The report ends inside an inline identifier. Verify the complete text, including impact, validation steps, expected observations and unverified scope, before confirming.')]



def _counted_index_changes(before, after):
    """Flag a replacement of a storage index bound by a cardinality bound.
    This only describes observed data flow. Either bound might be intended.
    """
    guard = re.compile(
        r'\bif\s*\(\s*([A-Za-z_]\w*)\s*>=\s*([A-Z][A-Z0-9_]+)\s*\)\s*'
        r'\{\s*return\s+[^;{}\n]{1,80};\s*\}\s*'
        r'([A-Za-z_]\w*)\s*\[\s*\1\s*\]\s*=\s*1\s*;')
    block = re.compile(
        r'(?m)^(?:static[ \t]+)?(?:inline[ \t]+)?(?:int|unsigned|size_t|long|u32|u64)\s+'
        r'([A-Za-z_]\w*)\s*\([^{};#]{0,320}\)\s*\{')
    index = re.compile(
        r'\bfor\s*\(\s*(?:int\s+)?([A-Za-z_]\w*)\s*=\s*0\s*;\s*\1\s*<\s*'
        r'([A-Z][A-Z0-9_]+)\s*;\s*(?:\1\s*\+\+|\+\+\s*\1)\s*\)\s*\{')
    select = re.compile(
        r'\b([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\s*\(\s*(&?[A-Za-z_]\w*)\s*\)\s*;\s*'
        r'if\s*\(\s*\1\s*>\s*([A-Z][A-Z0-9_]+)\s*\)')
    call = re.compile(r'(?<![\w.>])([A-Za-z_]\w*)\s*\(\s*(&?[A-Za-z_]\w*)\s*(?:,|\))')
    caller = re.compile(
        r'(?m)^(?:static[ \t]+)?(?:inline[ \t]+)?(?:const[ \t]+)?'
        r'(?:int|void|bool|unsigned|long|char|u32|size_t)[ \t]+\**([A-Za-z_]\w*)\s*\('
        r'[^#{};]{0,320}\)\s*\{')
    def examine(raw):
        if len(raw)>2**20 or '>=' not in raw or '[' not in raw:
            return {},set()
        if not guard.search(raw):return {},set()
        text=_code(raw)
        slots={};scope=set();loops={};duplicates=set()
        for item in block.finditer(text):
            name=item[1];start=item.end()
            end=text.find('\n}',start,start+16000)
            if end<0:continue
            body=text[start:end]
            if '#'in body or body.count('{')!=body.count('}'):continue
            if name in scope:duplicates.add(name)
            scope.add(name)
            for m in guard.finditer(body):
                key=(name,m[1],m[3])
                slots[key]=m[2] if key not in slots else None
            steps=list(index.finditer(body))
            if len(steps)!=1:continue
            step=steps[0];i=re.escape(step[1])
            # Require a literal array read and a matching accumulator in the same loop.
            hit=re.compile(r'\bif\s*\(\s*(?:[A-Za-z_]\w*\s*(?:->|\.)\s*)?[A-Za-z_]\w*'
                r'\s*\[\s*'+i+r'\s*\]\s*==\s*1\s*\)\s*\{\s*'
                r'((?:[A-Za-z_]\w*(?:->|\.))?[A-Za-z_]\w*)\+\+\s*;\s*\}')
            pos=step.end()
            acc=set()
            while pos<len(body):
                while pos<len(body)and body[pos].isspace():pos+=1
                part=hit.match(body,pos)
                if not part:break
                acc.add(part[1]);pos=part.end()
            if not acc or body[pos:pos+1]!='}':continue
            tail=body[pos+1:].strip()
            result=re.fullmatch(r'(?:(\w+)\s*=\s*([^;]+)\s*;\s*return\s+\1|return\s+([^;]+))\s*;',tail)
            if not result:continue
            expr=(result[2]or result[3]).strip()
            terms=[v.strip()for v in expr.split('+')]
            if set(terms)==acc and len(terms)==len(acc):
                loops[name]=step[2]
        slots={key:value for key,value in slots.items()if key[0]not in duplicates and value}
        comparisons=set()
        writers={k[0] for k in slots}
        if not writers or not loops:return {},set()
        # The same caller must supply the same object to the writer and to
        # the counting function. A shared macro name alone is insufficient.
        for heading in caller.finditer(text):
            start=heading.end()
            end=text.find('\n}',start,start+16000)
            if end<0:continue
            body=text[start:end]
            if '#'in body or body.count('{')!=body.count('}'):continue
            for item in select.finditer(body):
                count_fn=item[2]
                if count_fn not in loops or count_fn in duplicates:continue
                related={m[1]for m in call.finditer(body,0,item.start())
                         if m[1]in writers and m[2]==item[3]}
                if len(related)!=1:continue
                writer,=related
                comparisons.add((loops[count_fn],item[4],count_fn,writer,heading[1],item[3]))
        return slots,comparisons
    for path,source in sorted(after.items()):
        prior=before.get(path)
        if (type(prior)is not str or type(source)is not str or prior==source
                or not path.endswith(('.c','.h','.cc','.hpp')) or '>='not in prior or '>='not in source):
            continue
        old,selectors=examine(prior)
        if not old or not selectors:continue
        new,other=examine(source)
        common=selectors&other
        for key in sorted(old.keys()&new.keys()):
            if old[key]==new[key]:continue
            helpers={s[2]for s in common if s[3]==key[0] and s[:2]==(old[key],new[key])}
            if len(helpers)!=1:continue
            counter,=helpers
            yield dict(path=path, level='warning', code='index_count_boundary',
                  message=f'In {key[0]}, the bound for an array index changed from {old[key]} to {new[key]}. '
                          f'The latter is also checked against a count returned by {counter}. '
                          'Verify whether an index and the number of selected entries have the same range. '
                          'Check one high identifier and many distinct identifiers separately against the input contract.')


def _conditional_local_changes(before, after):
    """Look for an unconditional first assignment moved into just one arm.

    Only handle complete, uniquely named C functions with a simple declaration
    prefix, a braced split, and an unchanged tail. This is a review hint, not
    a claim that a particular path is feasible.
    """
    function = re.compile(
        r'(?m)^(?:static[ \t]+)?(?:inline[ \t]+)?(?:const[ \t]+)?'
        r'(?:void|int|unsigned|long|short|char|bool|size_t|[us](?:8|16|32|64))'
        r'[ \t]+\**[ \t]*([A-Za-z_]\w*)\s*\([^{};#]{0,400}\)\s*\{')
    decl = re.compile(
        r'\s*(?:const\s+)?(?:(?:unsigned|signed)(?:\s+(?:long|short|int|char))?'
        r'|int|void|long|short|char|bool|size_t|[us](?:8|16|32|64)|[a-zA-Z_]\w*_t'
        r'|(?:struct|enum)\s+[a-zA-Z_]\w*)\s+\**\s*([a-zA-Z_]\w*)\s*;')
    identifier = re.compile(r'[a-zA-Z_]\w*')
    token = re.compile(r'\w+|->|==|!=|>=|<=|\+\+|--|&&|\|\||\S')
    unsupported = re.compile(r'#|\b(?:asm|goto|switch|longjmp|setjmp|__asm__|__attribute__)\b')

    def bodies(raw):
        if len(raw) > 2**20 or '\\\n' in raw or '??/' in raw:
            return {}
        code = _code(raw)
        result = {}
        for header in function.finditer(code):
            name = header[1]
            if name in result:
                result[name] = None
                continue
            result[name] = None
            start = header.end()
            end = code.find('\n}', start, start + 16384)
            if end < 0:
                continue
            body = code[start:end]
            if unsupported.search(body) or body.count('{') != body.count('}'):
                continue
            pos = 0
            locals_ = []
            while (hit := decl.match(body, pos)):
                locals_.append(hit[1])
                pos = hit.end()
            if not locals_ or len(set(locals_)) != len(locals_) or len(locals_) > 32:
                continue
            parts = token.findall(body[pos:])
            if not parts or len(parts) > 4096:
                continue
            result[name] = (token.findall(header[0] + body[:pos]), locals_, parts)
        return result

    def closing(parts, start, opening, close):
        if start >= len(parts) or parts[start] != opening:
            return None
        depth = 1
        for i in range(start + 1, len(parts)):
            depth += (parts[i] == opening) - (parts[i] == close)
            if not depth:
                return i
        return None

    def split(parts):
        if parts[0] != 'if':
            return
        test = closing(parts, 1, '(', ')')
        if not test or test <= 2 or not any(identifier.fullmatch(t) for t in parts[2:test]):
            return
        end = closing(parts, test + 1, '{', '}')
        if end is None:
            return
        yes, no = parts[test + 2:end], []
        if parts[end + 1:end + 2] == ['else']:
            other = closing(parts, end + 2, '{', '}')
            if other is None:
                return
            no, end = parts[end + 3:other], other
        return parts[2:test], yes, no, parts[end + 1:]

    def falls_through(arm, local):
        # Ignore an early return only inside a nested conditional with no
        # else. Labels, jumps, loops and non-braced exits are out of scope.
        if local in arm or set(arm).intersection(
                {'else', 'while', 'for', 'do', ':', '?', 'break', 'continue', 'abort', 'exit'}):
            return False
        i = 0
        while i < len(arm):
            if arm[i] == 'if':
                end = closing(arm, i + 1, '(', ')')
                if end is None or end <= i + 2:
                    return False
                close = closing(arm, end + 1, '{', '}')
                if close is None:
                    return False
                i = close + 1
            else:
                if not identifier.fullmatch(arm[i]) or arm[i] == 'return':
                    return False
                try:
                    end = arm.index(';', i)
                except ValueError:
                    return False
                stmt = arm[i:end]
                if '=' not in stmt or {'{', '}', 'return', 'if'}.intersection(stmt):
                    return False
                i = end + 1
        return True

    def reused_argument(tail, local, condition):
        # Require a direct value argument in the common suffix. A use in
        # sizeof, a member selector, an address or a conditional expression
        # is not this pattern. A repeated predicate may guard the read.
        if local not in tail:
            return False
        pos = tail.index(local)
        if pos < 2 or tail[pos - 1] != '(' or tail[pos + 1:pos + 2] not in ([','], [')']):
            return False
        callee = tail[pos - 2]
        if not re.fullmatch(r'[a-z_][a-z0-9_]*', callee) or callee in (
                'sizeof', 'if', 'for', 'while', 'return', 'typeof', '__typeof__', 'alignof'):
            return False
        prefix = tail[:pos - 2]
        if {'?', ':', '&&', '||', 'else', 'return', 'while', 'for', 'sizeof', 'typeof',
                '_Generic', 'do', 'break', 'continue', '->', '.'}.intersection(prefix):
            return False
        if any(t in prefix for t in condition if identifier.fullmatch(t)):
            return False
        if not prefix:
            return True
        if prefix[-1] in (';', '{', '}', '='):
            return True
        return prefix[-2:] == ['if', '(']

    for path, raw in after.items():
        if not path.endswith(('.c', '.h')) or raw == before[path] or 'if' not in raw:
            continue
        updated = bodies(raw)
        if not updated:
            continue
        previous = bodies(before[path])
        for name, new in updated.items():
            old = previous.get(name)
            if not old or not new or old[:2] != new[:2]:
                continue
            origin = old[2]
            if len(origin) < 4 or origin[0] not in old[1] or origin[1] != '=' or ';' not in origin:
                continue
            local = origin[0]
            lhs = origin[:origin.index(';') + 1]
            if local in lhs[1:] or {'{', '}', ':', '?', '&&', '||'}.intersection(lhs):
                continue
            parts = split(new[2])
            if not parts:
                continue
            condition, yes, no, tail = parts
            if local in condition or not tail or len(tail) > len(origin) - len(lhs):
                continue
            if origin[-len(tail):] != tail or origin[-len(tail) - 1] not in (';', '}'):
                continue
            has_yes, has_no = yes[:len(lhs)] == lhs, no[:len(lhs)] == lhs
            if has_yes == has_no or not falls_through(no if has_yes else yes, local):
                continue
            if reused_argument(tail, local, condition):
                yield dict(path=path, level='warning', code='conditional_local_initialization',
                           message=f'In {name}, the first assignment to {local} moved into one branch. '
                                   'Trace both paths to the later call that takes its value. Check initialization '
                                   'and early exits against the original source under the required warning flags.')


def inspect_changes(before, after, public_sources, requirement="", report=None):
    """Accept dictionaries of full source strings and an iterable of public text."""
    if not isinstance(before, dict) or not isinstance(after, dict) or set(before) != set(after):
        raise ValueError("Expected the same changed paths before and after.")
    issues = []
    writes = []
    changed = {}
    families = []
    aliases = set()
    new_names = set()
    defined = set()
    for name, new in after.items():
        old = before[name]
        if not all(isinstance(item, str) for item in (old, new, name)):
            raise ValueError("Source buffers and paths must be text.")
        if not name.endswith((".c", ".h", ".cc", ".hpp")) or old == new:
            continue
        src, dst = _code(old), _code(new)
        for ty,var,field in sorted((Counter(_direct_writes(dst))-Counter(_direct_writes(src))).keys()):
            writes.append((name,ty,var,field))
        if len(after)==1 and _changed_return_only(old,new,requirement):
            issues.append(dict(path=name,level="warning",code="return_only",
                               message="Only a return value changed. Check whether invalid input reaches this branch and whether the requested diagnostic and valid paths are covered."))
        families.extend((name, code, known, other) for code, known, other in _result_family_proofs(src, dst))
        direct = r"(?m)^\s*#\s*define[ \t]+([A-Z][A-Z0-9_]+)[ \t]+\(?([A-Z][A-Z0-9_]+)\)?[ \t]*$"
        aliases.update(set(re.findall(direct, dst)) - set(re.findall(direct, src)))
        if len(before) == 1 and _only_initializer_changed(src, dst):
            issues.append(dict(path=name, level="warning", code="initialization_only",
                               message="Only initialization changed. Compare the non-default nested fields in the input and the object actually passed downstream. Verify both non-default and default cases."))
        if len(before) == 1 and _only_message_changed(old, new):
            issues.append(dict(path=name, level="warning", code="diagnostic_only",
                               message="The change renames a diagnostic while leaving the accepting predicate intact. Check exact valid and invalid inputs, exit status and which diagnostic is emitted."))
        for symbol, result in _new_family_aliases(src, dst):
            issues.append(dict(path=name, level="warning", code="family_alias",
                               message=f"Verify that {symbol} should share {result} with another family. Trace the result declaration and its consumer. A shared capability check proves eligibility for that feature only. For identity or version queries compare the observable result of one member from each family and the default. Check the old families independently. An absent label alone cannot justify reusing a different identity. Confirm an alias only when source evidence establishes that the two families intentionally share the same result."))
        if not any(r.get('path')==name and r.get('code')=='family_alias' for r in issues):
            for symbol, result in _parallel_return_alias(src,dst):
                issues.append(dict(path=name,level='warning',code='parallel_return_alias',
                    message=f'Check the proposed grouping of {symbol} with {result}. Compare the old input groups and the results observable by callers in this selector. Verify any new shared identity against independent evidence and explain its effect.'))
        for notifier, flag in _status_transitions(src, dst):
            issues.append(dict(path=name, level="warning", code="status_contract",
                               message=f"An existing call to {notifier} now passes {flag} instead of a literal. Verify the consumer contract, sibling callers and the state seen after failure, cleanup and retry. Check whether a new state is required."))
        names = _names(dst) - _names(src)
        new_names.update(names)
        changed[name] = names
        defined.update(re.findall(r"^\s*#\s*define\s+([A-Z][A-Z0-9_]+)", dst, re.M))
        for enum in re.findall(r"\benum\s*(?:\w+)?\s*\{([^{}]*)\}", dst):
            defined.update(_names(enum))
        # A tokenizer loop should consume the existing cursor after the first
        # iteration. Re-evaluating with the original input can restart parsing.
        opener = re.compile(r"\bwhile\s*\([^;{}]*?\bstrtok_r\s*\(\s*([A-Za-z_]\w*)\s*,[^{};]*?\{")
        prior = Counter(m.group(1) for m in opener.finditer(src))
        for found in opener.finditer(dst):
            var = found.group(1)
            if var == "NULL":
                continue
            if prior[var]:
                prior[var] -= 1
                continue
            depth = 1
            end = found.end()
            for pos in range(end, len(dst)):
                depth += (dst[pos] == "{") - (dst[pos] == "}")
                if depth == 0:
                    end = pos
                    break
            body = dst[found.end():end]
            if depth != 0 or re.search(r"\b" + re.escape(var) + r"\s*=(?!=)", body):
                continue
            issues.append(dict(path=name, level="warning", code="tokenizer_restart",
                               message=f"Check that {var} advances before the second iteration. Trace a valid input through two tokens and verify loop termination."))
    unknown = new_names - defined
    wanted = set().union(*(other for _, _, _, other in families))
    available = set()
    types = {ty for _,ty,_,_ in writes}
    known, uncertain = {}, set()
    for updated in after.values():
        if types:
            _collect_members(_code(updated),types,known,uncertain)
    candidates = _unreferenced_arguments(before,after)
    peer_evidence = {term:set()for _,term in candidates}
    counted = 0
    scanned = 0
    for text in public_sources:
        if peer_evidence and counted<128 and scanned<4*1024*1024:
            counted+=1
            scanned+=len(text) if isinstance(text,str) else 0
            remaining = {term for term,facts in peer_evidence.items() if len(facts)<2}
            for term in _peer_arguments(text,remaining):
                peer_evidence[term].add(hashlib.sha256(text.encode('utf8')).digest())
        if not unknown and not wanted and not types:
            if counted<128 and scanned<4*1024*1024 and any(len(hits)<2 for hits in peer_evidence.values()):
                continue
            break
        code = _code(text)
        unknown.difference_update(_names(code))
        if types:
            _collect_members(code,types,known,uncertain)
        if wanted:
            labels = set(re.findall(r"(?m)^\s*#\s*define[ \t]+([A-Z][A-Z0-9_]+)\b",code))
            available.update(wanted & labels)
            wanted.difference_update(labels)
    for path,ty,var,field in writes:
        if ty in known and ty not in uncertain and field not in known[ty]:
            issues.append(dict(path=path,level='warning',code='direct_member_absent',
                               message=f"Check the declaration of {var} ({ty}). Its visible layout does not declare a direct field named {field}. Verify the destination type and member path."))
    for path, result, prior, missing in families:
        if any(name == result and old in prior for name, old in aliases):
            issues.append(dict(path=path, level="warning", code="indirect_family_alias",
                               message="A newly introduced return label aliases another existing family. Verify distinct identity through its definition and check every prior mapping."))
        if missing & available:
            issues.append(dict(path=path, level="warning", code="partial_family",
                               message="Related identifiers from the same declared family have no matching result in this change. Compare each member, prior families and the default before confirming."))
    for path, names in changed.items():
        for symbol in sorted(names & unknown):
            issues.append(dict(path=path, code="unseen_symbol", level="warning",
                               message=f"Verify the declaration of {symbol} in the actual headers and configuration. It was absent from the supplied snapshot."))
    issues.extend(_review_local_transitions(before,after,requirement))
    issues.extend(_counted_index_changes(before,after))
    issues.extend(_conditional_local_changes(before,after))
    issues.extend(missing_call_context(before,after,report))
    issues.extend(missing_result_path(before,after,report))
    issues.extend(unresolved_dependency(before,after,report))
    issues.extend(unchanged_reported_exit(before,after,report))
    issues.extend(_report_tail(after,report))
    for path,name in candidates:
        if len(peer_evidence[name])>=2 and not any(note['path']==path and note['code']=='unresolved_header_dependency' for note in issues):
            issues.append(dict(path=path,level='warning',code='unverified_argument_dependency',
                       message=f'Check declaration visibility for newly used {name} in all required builds. Other source files use it with a matching direct include. Confirm the dependency in this file before submission.'))
    return issues
