"""Bounded bilingual literal search in public native sources. No evaluator, task ids, prior answers or reference files."""
from pathlib import Path
import re,collections,hashlib,json
GLOSSARY={
 '版本':'version ver revision rev', '查询':'query get show', '显示':'show print display format',
 '存储':'storage store disk', '型号':'model id type', '硬件':'hw hardware',
 '链接':'link connect', '链路':'link', '历史':'history log record', '时间':'time timestamp',
 '辅助设备':'auxiliary adev auxdev', '探测':'probe detect', '等待':'wait pending',
 '状态':'status state', '通知':'notify update report', '清理':'cleanup remove',
 '导入':'import', '丢失':'lost missing', '远端':'remote', '策略':'policy', '配置':'config cfg',
 '字段':'field', '传递':'copy set', '默认':'default', '前缀':'prefix', '参数':'arg option param parse',
 '诊断':'error invalid message msg', '错误':'error invalid', '退出':'exit return', '命令':'cmd command',
 '时区':'timezone tm', '端口':'port', '事件':'event', '队列':'queue q', '页大小':'page',
 '对齐':'align alignment', '分配':'allocation alloc dma', '整数':'int', '能力':'cap capability'
}
def source_excerpt(cache,task,env,module_name,limit=10800):
 query=task.split('## 必测配置')[0]+'\n'+'\n'.join(v for v in task.splitlines()if not v.startswith(('- ','#','在 project','交付回归')))
 query=re.sub(r'TASK-P1-\d+','',query)
 words=set(t.lower()for t in re.findall(r'[A-Za-z][A-Za-z0-9]{2,}',query)if t.isupper()or t.islower())
 words-=set('and the are address engineering scenario focused this project patches patch test git report primary module responding use file task'.split())
 configuration=set(re.findall(r'[a-zA-Z]{3,}',' '.join(env['required_configs']).lower()))-set('release debug static shared arm kernel enable enabled builtin strict candidates modules modular werror unset'.split())
 groups=[set(value.split())for key,value in GLOSSARY.items()if key in query]
 docs={}
 occurrences=collections.Counter()
 code_pattern=re.compile(r'[a-z][a-z0-9]*')
 for q in sorted((cache/'project').rglob('*')):
  if not q.is_file()or q.is_symlink()or q.suffix not in ['.h','.c','.pod','.rst','.md']:continue
  path=q.relative_to(cache/'project').as_posix()
  src=q.read_text(encoding='utf-8',errors='replace').splitlines()
  docs[path]=src
  terms=set(code_pattern.findall('\n'.join(src).lower()))
  occurrences.update(terms)
 hits=[]
 for path,src in docs.items():
  path_tokens=set(code_pattern.findall(path.lower()))
  module=1.6*len(configuration&path_tokens)+2.2*len(words&path_tokens)+3.0*int(module_name.casefold()in path_tokens)
  for i,raw in enumerate(src):
   line=raw.strip()
   if len(line)<4 or len(line)>230:continue
   tokens=set(code_pattern.findall(line.lower()));direct=words&tokens
   matches=[g&tokens for g in groups if g&tokens]
   if not matches and not direct:continue
   score=sum(max(min(3.0,(len(docs)/max(occurrences[x],1))**.26)for x in t)for t in matches)
   score+=len(direct)*4+module+2*sum(1 for x in matches if len(x)>1)
   if line.startswith(('*','//','/*')):score*=.72
   if re.match(r'^(?:static\s+)?(?:inline\s+)?[a-zA-Z_][\w\s*]+?\s+\*?\w+\(',raw)or line.startswith(('#if','#define')):score+=1.6
   hits.append((score,path,i))
 hits.sort(key=lambda q:(-q[0],q[1],q[2]))
 segments=collections.defaultdict(set)
 cost=0;chosen=collections.Counter()
 for score,path,i in hits:
  if i in segments[path] or chosen[path]>=4 or cost>=limit-300:continue
  lines=docs[path];start=max(i-6,0);end=min(len(lines),i+12)
  if re.match(r'^(?:static\s+)?(?:inline\s+)?[a-zA-Z_][\w\s*]+?\s+\*?\w+\(',lines[i]):
   start=i;end=min(len(lines),i+30)
  new=set(range(start,end))-segments[path]
  extra=sum(len(lines[j].encode())+7 for j in new)+len(path)+24
  if extra+cost>limit:continue
  segments[path].update(new);cost+=extra;chosen[path]+=1
 out=['Lexical search from task text and public configuration. Original file lines, gaps marked by ... . Unlisted code is available via source_view.']
 for path,selected in segments.items():
  if not selected:continue
  out.append('FILE '+path)
  last=-1
  for i in sorted(selected):
   if last!=-1 and i>last+1:out.append('...')
   out.append(str(i+1)+' '+docs[path][i]);last=i
 return '\n'.join(out)+'\n'
