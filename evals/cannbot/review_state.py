"""Transport phase selection uses only the current public tool response and budget."""
def retry_scope(workflow, report, count, missing, remaining, last_context):
    if count != 1 or missing or not isinstance(report,dict) or report.get('ready') is not False:
        return ''
    issues=report.get('issues')
    if not isinstance(issues,list):return ''
    if not isinstance(remaining,int) or not isinstance(last_context,int) or min(remaining,last_context)<0:
        return ''
    # A planning estimate only. Exact admission is made on the encoded request.
    if remaining < 2*last_context+24000:return ''
    keys={q.get('code')for q in issues if isinstance(q,dict) and q.get('level')=='error'}
    if workflow=='W03' and 'witness'in keys:return 'session_receipt.json'
    if workflow=='W04' and keys & {'hash_mismatch','missing_digest','digest'}:return 'observation_digests.json'
    if workflow in ('W02','W04') and keys:return 'public_contract'
    return ''

def format_notice(workflow):
    if workflow not in ('W02','W03','W04'):return ''
    return (' 最终答卷只提交一个合法 JSON 对象。最外层是花括号，不使用 Markdown 围栏、文本说明或工具标记。'
            'JSON 字符串内部的换行、引号与反斜杠必须转义。不要在终稿中重写已核实的事实或改动证据编号。')
