"""Public-only feedback. This module never changes a draft, a reply or a grade."""
import re
def inspection(workflow, draft):
    if not isinstance(draft,dict):
        return {}
    advice=[]
    if workflow=='W04':
        s=draft.get('first_suggestion')
        keys=('target_check','expected_if_true','expected_if_false')
        if not isinstance(s,dict)or any(not isinstance(s.get(k),str)for k in keys):
            return {}
        sizes={k:len(s[k])for k in keys}
        a,y,n=(s[k].casefold()for k in keys)
        fields=[k for k in keys if sizes[k]>400]
        if fields:
            advice.append('超出每字段 400 字符上限的字段为 '+'、'.join(fields)+'。缩短后重算长度，保留操作、读数和对象。')
        else:
            advice.append('最终输出仍按每字段 400 字符检查。保留可验证的动作、量值和时间，不要在成稿时追加重复说明。')
        if re.search(r'\b(?:elr|reset|link_state|resume)\b|复位|链路',a):
            if not all(re.search(r'\blink(?:_state)?\b|链路',x)for x in [a,y,n]):
                advice.append('操作和两项预测应明确测量相同的最终链路状态。')
            # A measured restoration failure must not be confounded with
            # failure to apply an intended corrective action.
            direct=re.search(r'\b(?:re-?arm|re-?issue|retain|replay\w*|bypass|dispatch)\b|补发|保留请求|绕过',a)
            if direct and re.search(r'\b(?:after|post-?)\s*(?:elr )?resume\b|恢复后',a):
                nmain=re.split(r'[;。]\s*(?:if|若|如果)',n)[0]
                if (not all(re.search(r'\b(?:ret|rc|status)\s*=\s*(?:0|success)\b|执行成功',v)for v in [y,nmain])
                    or re.search(r'\b(?:skipped|never sent|not sent)\b|(?:_cnt|count)\s*(?:=|remains|stays)\s*0\b|未发出',nmain)):
                    advice.append('当干预是实际执行操作时，需独立证明操作成功，再比较同一目标的相反结果。操作未执行时实验无效。')
            if re.search(r'\bor\b|或者|二选一',n):
                advice.append('反证只给出一个条件明确、可排除原解释的结果。')
        return dict(field_lengths=sizes,field_limits={k:400 for k in keys},
                    remaining={k:400-sizes[k]for k in keys},advice=advice)
    if workflow=='W02':
        for i,item in enumerate(draft.get('findings')or []):
            if not isinstance(item,dict):continue
            effect=str(item.get('impact','')).lower()
            if 'cdma_cfg_ctp_vl' not in effect:continue
            if re.search(r'program|下发|调用|写入硬件',effect):
                advice.append(f'意见 {i+1} 的字段读取和后续调用是两个判断。先证明边界分支，再逐项核对调用前的全部条件。若数组另一侧在该索引的值未知，应明确哪些结果是条件性的。')
            if re.search(r'expected|预期|基线',effect) and re.search(r'index|sl_idx|索引',effect):
                advice.append(f'意见 {i+1} 需分别说明同一索引在两版本是否有效。基线拒绝的槽位没有实际返回值，不能从别的合法槽位取数作为其基线。')
        return dict(advice=advice)
    return {}
