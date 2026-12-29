"""Native client write tool. Deterministic file operations on complete model payloads."""
import difflib, re, json, tempfile, subprocess, hashlib, shutil, uuid
from pathlib import Path

def require(cond, msg):
 if not cond: raise ValueError(msg)

def digest(data):return hashlib.sha256(data).hexdigest()

"""Reject empty report stubs before the write tool can acknowledge delivery."""
def require_report(report):
    require(isinstance(report,str) and report.strip(), 'report is required')
    visible = re.sub(r'[\s_*#.\x60:;…\-]+','',report).casefold()
    require(visible not in {'', 'placeholder', 'todo', 'tbd', 'draft', 'temp', 'pending', 'n/a', '占位', '占位符', '待补', '待填写', '稍后补充'},
            'Report is a placeholder. Supply the complete report together with the requested file operations.')
    require(len(visible)>=24 and len(set(visible))>=6,
            'A report must provide a substantive change description and actual validation scope. File creation is not approval.')



def provisional_write(submission):
    """A report claiming it is still a probe cannot finalize an atomic write."""
    if not isinstance(submission, dict):
        return False
    report = submission.get("report")
    if not isinstance(report, str):
        return False
    compact = " ".join(report.split())
    pending = re.search(
        r"\b(?:report|submission|delivery|details|content)\s+(?:is\s+)?(?:still\s+)?"
        r"(?:pending|forthcoming|to follow|not final|in progress)\b"
        r"|\b(?:probing|testing)\s+(?:the\s+)?(?:delivery tool|source text|old/new|argument format|schema matching)\b"
        r"|\b(?:i|we)\s+(?:am|are|will|shall)\s+(?:still\s+)?"
        r"(?:investigating|(?:refine|complete|replace|finish|revise)\s+(?:it|this|the report))\b"
        r"|\b(?:temporary|placeholder|dummy|draft|probe)\s+(?:report|call|submission|delivery|write)\b"
        r"|(?:本次为误操作|此调用为误操作|仅作试写|正式报告见下|暂未编写|稍后提交正式)",
        compact, re.I)
    if len(compact) < 440 and pending:
        return True
    if isinstance(submission.get("edits"), list):
        for change in submission["edits"]:
            if not isinstance(change, dict):
                continue
            old, new = change.get("old"), change.get("new")
            if (isinstance(old, str) and isinstance(new, str) and old.count("\n") >= 3
                    and re.fullmatch(r"(?:x|placeholder|dummy|todo|tbd|\.\.\.|占位)", new.strip(), re.I)):
                return True
    return False


def declared_event_mismatches(report, events):
    """Validate an explicitly labelled event table against its public source.

    Other renderings remain subject to the normal submission and grade checks.
    The diagnostic identifies locations only. It never supplies corrected values.
    """
    keys = ("step", "commit", "ci", "review", "required_gates_present", "merged")
    if not isinstance(events, list) or not events or not all(
            isinstance(row, dict) and all(k in row for k in keys) for row in events):
        return []
    rows = report.splitlines()
    errors = []

    def cells(line):
        return [v.strip().strip(chr(96)).strip() for v in line.strip().strip("|").split("|")]

    def same(value, cell):
        if type(value) is bool:
            return cell.casefold() == str(value).lower()
        return cell == str(value)

    for i, line in enumerate(rows):
        if "|" not in line:
            continue
        header = [v.casefold() for v in cells(line)]
        if not all(k in header for k in keys):
            continue
        if any(header.count(k) != 1 for k in keys):
            errors.append("platform_events.header")
            continue
        order = [header.index(k) for k in keys]
        n = 0
        for j in range(i + 1, len(rows)):
            if "|" not in rows[j]:
                break
            fields = cells(rows[j])
            if j == i + 1 and all(re.fullmatch(r":?-{1,}:?", s) for s in fields):
                continue
            if len(fields) != len(header) or n >= len(events):
                errors.append("platform_events.row_count_or_width")
                break
            for name, column in zip(keys, order):
                if not same(events[n][name], fields[column]):
                    errors.append(f"platform_events[{n}].{name}")
            n += 1
        if n != len(events):
            errors.append("platform_events.row_count")
    return list(dict.fromkeys(errors))


def missing_delivery_fields(job, report):
    """Use only supplied public metadata. Provide field names, never corrected values."""
    environment = Path(job) / "environment.json"
    if not environment.exists():
        raise ValueError("Public delivery environment is unavailable.")
    require(environment.is_file() and not environment.is_symlink()
            and environment.resolve().is_relative_to(Path(job).resolve()), "Invalid environment path")
    spec = json.loads(environment.read_bytes()).get("delivery")
    require(isinstance(spec, dict) and bool(spec), "Delivery contract not found.")
    # Interpret Markdown quoting as presentation, retain original letter case
    # for branch names and signoffs, and compare complete identifiers.
    normalized = report.replace(chr(96), "").replace("**", "").replace("\\_", "_")
    def present(value):
        if not isinstance(value, str) or not value:
            return False
        pattern = re.escape(value)
        if re.match(r"[\w./-]", value[0]):
            pattern = r"(?<![a-zA-Z0-9_./-])" + pattern
        if re.match(r"[\w/-]", value[-1]):
            pattern += r"(?![a-zA-Z0-9_/-]|\.[a-zA-Z0-9_])"
        return bool(re.search(pattern, normalized))
    missing = []
    for name in ("original_author_signoff", "required_subsystem_prefix",
                 "source_fork_branch", "target_upstream_branch"):
        if not present(spec.get(name)):
            missing.append(name)
    configs = spec.get("required_build_configs")
    if not isinstance(configs, list) or not configs or not all(map(present, configs)):
        missing.append("required_build_configs")
    events = spec.get("platform_events")
    if not isinstance(events, list) or not events or not all(
            isinstance(row, dict) and present(row.get("commit")) for row in events):
        missing.append("platform_events.commit")
    else:
        missing.extend(declared_event_mismatches(normalized, events))
    task = Path(job) / "task.md"
    if task.is_file() and not task.is_symlink() and task.resolve().is_relative_to(Path(job).resolve()):
        requirement = task.read_text(encoding="utf8")
        if re.search(r"本地\s*PR\s*预览", requirement, re.I) and not re.search(
                r"(?<![A-Za-z0-9_])PR(?![A-Za-z0-9_])|pull\s+request|合并请求|合入申请", normalized, re.I):
            missing.append("local PR preview")
    return missing


def late_declarations(patches):
    """Find concrete C uses that precede a paired type and constant definition.

    Limit this diagnostic to declarations introduced together in headers.
    A forward declaration or a pointer alone does not require a complete type.
    """
    types = re.compile(r"^\s*struct\s+([a-zA-Z_]\w*)\s*\{", re.M)
    enums = re.compile(r"^\s*([A-Z][A-Z0-9_]+)\s*=\s*(?:0x[0-9a-fA-F]+|\d+)[uUlL]*\s*,", re.M)
    additions, existing = [], set()
    for raw in patches:
        header, code, old = [], [], []
        path = ""
        for line in raw.decode("utf-8", errors="replace").splitlines():
            if line.startswith("+++ b/"):
                path = line[6:].split("\t", 1)[0]
                continue
            if not path.endswith((".h", ".c")):
                continue
            if line.startswith("+"):
                (header if path.endswith(".h") else code).append(line[1:])
            elif line.startswith((" ", "-")):
                old.append(line[1:])
        previous = "\n".join(old)
        existing.update(types.findall(previous))
        existing.update(enums.findall(previous))
        additions.append(("\n".join(header), "\n".join(code)))
    declared = set(existing)
    for position, (header, body) in enumerate(additions, 1):
        declared.update(types.findall(header))
        declared.update(enums.findall(header))
        if not body or re.search(r"^\s*#\s*(?:if|else|elif)", body, re.M):
            continue
        body = re.sub(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"', " ", body, flags=re.S)
        uses = set(re.findall(r"^\s*struct\s+([A-Za-z_]\w*)\s+[A-Za-z_]\w*\s*(?:[;=]|\[)", body, re.M))
        names = set(re.findall(r"\b[A-Z][A-Z0-9_]+\b", body))
        for index, (later, _) in enumerate(additions[position:], position+1):
            candidates = (uses & set(types.findall(later))) - declared
            constants = (names & set(enums.findall(later))) - declared
            if candidates and constants:
                yield position, index, sorted(candidates)[0], sorted(constants)[0]


def write(job,w,obj,folder,script=None):
 advice=[]
 require(isinstance(obj,dict),'expected a JSON object')
 report=obj.get('report')
 require_report(report)
 require(not provisional_write(obj), 'This is an atomic final delivery. Inspect sources separately and provide the complete change and validation report.')
 project=job/'project'
 if not project.exists():project=job.parent/'workspace/project'
 patches=[]
 if w=='W05':
  order=obj.get('order')
  files={p.name:p for p in (job/'changes').glob('*.patch')}
  require(isinstance(order,list)and order and all(isinstance(x,str)for x in order),'order must be a list of patch names')
  order=[s.removeprefix('changes/') for s in order]
  require(len(files)==len(order) and set(files)==set(order),'use each available patch once')
  missing=missing_delivery_fields(job,report)
  require(not missing,'Check the required values against environment.json before submitting: '+', '.join(missing))
  patches=[files[k].read_bytes()for k in order]
  for use,definition,typename,symbol in late_declarations(patches):
   require(False, f'Check intermediate build dependencies. Step {use} uses struct {typename} by value and {symbol}, both declared in the headers added by step {definition}. Verify the proposed order before writing.')
 elif w=='W01':
  edits=obj.get('edits')
  require(isinstance(edits,list) and edits,'edits must be a nonempty list')
  originals={};changed={}
  for item in edits:
   file=item['path'].removeprefix('project/')
   require(re.fullmatch(r'[\w./-]+\.(?:c|h|pod|cc|hpp|md|rst)',file) and '..' not in file and not file.startswith('/'),'use a project-relative C or header file')
   src=project/file
   require(src.resolve().is_relative_to(project.resolve()) and src.is_file(),'missing source '+file)
   if file not in originals:originals[file]=changed[file]=src.read_bytes().decode('utf-8')
   old,new=item['old'],item['new']
   require(isinstance(new,str) and isinstance(old,str) and old and old!=new and '\r' not in new,'use literal LF strings for old and new')
   count=changed[file].count(old)
   require(count==1,f'{file}: old substring occurs {count} times. Use unique literal text and exact spaces/tabs.')
   changed[file]=changed[file].replace(old,new,1)
  patch=''
  for file,s in originals.items():
   require(changed[file].endswith('\n') and changed[file]!=s,'retain the terminal newline and submit real edits')
   patch+='diff --git a/'+file+' b/'+file+'\n'
   patch+=''.join(difflib.unified_diff(s.splitlines(True),changed[file].splitlines(True),'a/'+file,'b/'+file))
  patches=[patch.encode()]
  if script is not None:
   import runpy
   module=Path(script).with_name('native_edit_review.py')
   if not module.is_file():raise ValueError('native source preflight unavailable')
   check=runpy.run_path(str(module))['inspect_changes']
   sources=(p.read_text(encoding='utf8',errors='replace')for p in project.rglob('*')if p.suffix in ('.h','.c','.cc','.hpp')and p.is_file()and p.resolve().is_relative_to(project.resolve())and not p.is_symlink())
   requirement=''
   environment=Path(job)/'environment.json'
   if (environment.is_file() and not environment.is_symlink()
       and environment.resolve().parent==Path(job).resolve() and environment.stat().st_size<=2**20):
    try:
     values=json.loads(environment.read_bytes())
     if isinstance(values,dict):requirement=values.get('requirement','')
    except (OSError,ValueError,RecursionError):pass
   advice=check(originals,changed,sources,requirement=requirement,report=report)
   # Require a fresh explicit confirmation, or corrected content, for an actual warning.
   if advice:
    digest_id=hashlib.sha256(patches[0]).hexdigest()
    key=obj.get('reviewed_changes')
    past=folder.parent
    checked=False
    if type(key)is str and re.fullmatch('[0-9a-f]{12}',key):
     held=past/key/'report.json'
     if held.is_file():
      event=json.loads(held.read_bytes())
      checked=(event.get('review_patch')==digest_id and event.get('ready')is False and event.get('warnings')==advice)
    if not checked:
     return dict(ready=False,review_patch=digest_id,warnings=advice,
         error='Read the advisory. Verify against the source, then provide a corrected submission or confirm the identical patch with reviewed_changes set to this check_id.')
 else:raise ValueError('not a native task')
 with tempfile.TemporaryDirectory() as tmp:
  work=Path(tmp)
  for patch in patches:
   for f in re.findall(rb'^--- a/([^\r\n\t]+)',patch,re.M):
    name=f.decode()
    require('..' not in name and re.fullmatch(r'[a-zA-Z0-9_./-]+',name)and not name.startswith('/'),'invalid path')
    src=project/name
    if not (work/name).exists():
     (work/name).parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,work/name)
  for i,patch in enumerate(patches,1):
   p=subprocess.run(['git','-c','core.autocrlf=false','apply','--whitespace=nowarn','-'],input=patch,cwd=work,capture_output=True,timeout=12)
   require(not p.returncode,f'git apply failed at step {i}: '+p.stderr.decode(errors='replace')[:360])
 (folder/'patches').mkdir(parents=True)
 for i,patch in enumerate(patches,1):(folder/'patches'/f'{i:02}.patch').write_bytes(patch)
 (folder/'report.md').write_bytes(report.encode())
 return dict(ordered_sha256=[digest(p)for p in patches],report_sha256=digest(report.encode()),apply_ok=True)

def attach_patch_echo(view,raw):
 if not view.get('ready')or view.get('ordered_sha256')!=[digest(raw)]:
  raise ValueError('patch echo must be bound to the submitted bytes')
 text=raw.decode('utf8')
 # Some read clients clip display lines at 2000 characters. Keep transport
 # fragments well below that threshold even when quotes and tabs are escaped.
 if len(json.dumps(text,ensure_ascii=False).encode('utf8'))<=1650:
  view['diff']=text
  return
 parts=[];current=[];count=0
 for ch in text:
  size=len(json.dumps(ch,ensure_ascii=False).encode('utf8'))-2
  if current and count+size>1500:
   parts.append(''.join(current));current=[];count=0
  current.append(ch);count+=size
 if current:parts.append(''.join(current))
 if ''.join(parts).encode('utf8')!=raw:raise ValueError('non-reversible echo')
 view['diff_parts']=parts
def run_tool(job,folder,script,w,params):
 raw=params.get('draft_json',params)if type(params)==dict else None
 if isinstance(raw,dict) and isinstance(raw.get('edits'),str):
  try:raw['edits']=json.loads(raw['edits'])
  except ValueError:pass
 if not isinstance(raw,str):raw=json.dumps(raw,ensure_ascii=False)
 key=uuid.uuid4().hex[:12];d=folder/key;d.mkdir(parents=True)
 data=raw.encode();(d/'draft.txt').write_bytes(data)
 view=dict(check_id=key,draft_sha256=digest(data),ready=False)
 try:
  proof=write(job,w,json.loads(data),d,script)
  if proof.get('ready')is False:
   view.update(proof)
  else:view.update(proof,ready=True,note='The files have been saved. No further tools. Return exactly one single-line JSON object with the single string field check_id copied from this receipt. No bare identifier or markup.')
  if w=='W01'and view['ready']:attach_patch_echo(view,(d/'patches/01.patch').read_bytes())
 except Exception as e:view.update(ready=False,error=str(e)[:440])
 (d/'report.json').write_bytes(json.dumps(view,ensure_ascii=False).encode())
 return key,view
