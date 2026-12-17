"""Read-only inspection summaries. No collector, task routing or chat context."""
import hashlib
import json
import threading
from datetime import datetime

from ..domain.errors import RequestError
from ..model.errors import ModelError
from ..model.analysis_profile import analysis_profile, guidance


def _time(value):
    try:
        stamp = datetime.fromisoformat(value)
        return int(stamp.timestamp() * 1000) if stamp.tzinfo else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _scope(run):
    request = run['request']
    return tuple(run.get(k) for k in ('siteId', 'networkId', 'agentId')) + (request['mode'], request['scope'])


def _profile(run):
    request = run['request']
    steps = (run.get('plan') or {}).get('steps', [])
    results = run.get('stepResults') or {}
    return ([sorted(request.get(k) or []) for k in ('ports', 'udpPorts')],
            [request.get(k) for k in ('timeout', 'extended', 'reverseDns')],
            sorted((step.get('tool', ''), results.get(step.get('id'), {}).get('status', '')) for step in steps))


def _observations(operations):
    # Rebuild only identity and finding keys. Do not send evidence, messages or model inputs.
    nodes, assessments = {}, {}
    for op in operations:
        change = op.get('change', {})
        node, patch = change.get('node'), change.get('patch')
        if node:
            nodes[node['id']] = dict(node)
        if patch and patch['id'] in nodes:
            nodes[patch['id']].update(patch)
        assessment = op.get('assessment')
        if assessment:
            assessments[assessment['nodeId']] = assessment
    for key, node in nodes.items():
        if (key == 'agent-observer' or node.get('type') == '采集器' or node.get('external')
                or node.get('ip') in (None, '', 'Agent') or node.get('observationState') == 'candidate'):
            continue
        assessment = assessments.get(key, {})
        facts = list(assessment.get('findings') or [])
        for check in assessment.get('checks') or []:
            if check.get('status') == 'review':
                facts.extend(check.get('findings') or [])
        fields = ('issueKey', 'detector', 'templateId', 'protocol', 'port', 'cves')
        yield {'ip': node['ip'], 'mac': node.get('mac') or '',
               'conflict': bool((node.get('identity') or {}).get('conflict')),
               'facts': [{k: f[k] for k in fields if k in f} for f in facts if f.get('issueKey')]}


def history(runtime, ident):
    current = runtime.get(ident)
    scope = _scope(current)
    operations = current.get('operations')
    start = operations and _time(operations[0].get('completedAt'))
    if not start or not all(scope) or current['status'] not in ('completed', 'partial'):
        return {'records': []}
    records = []
    for previous_id in runtime.db.inspection_candidates(scope, ident):
        previous = runtime.get(previous_id)
        ops = previous.get('operations')
        if not ops or _scope(previous) != scope or previous['status'] not in ('completed', 'partial'):
            continue
        end = _time(ops[-1].get('completedAt'))
        if not end or end >= start or not 0 < (_time(ops[0].get('completedAt')) or 0) <= end:
            continue
        devices = list(_observations(ops))
        if devices:
            records.append({'id': previous_id, 'at': end, 'partial': previous['status'] == 'partial',
                            'different': _profile(current) != _profile(previous), 'devices': devices})
        if len(records) == 5:
            break
    decisions = (current.get('agentState') or {}).get('decisions')
    result = {'records': records}
    if isinstance(decisions, list):
        result['modelDecisions'] = sum(1 for d in decisions if isinstance(d, dict) and d.get('source') == 'model')
    return result


METRICS = {
    'addresses': '本次响应地址', 'previous': '上次响应地址', 'added': '本次多见地址',
    'arrivals': '监测期新增接入', 'unlistedArrivals': '新增接入中清单外设备', 'registeredMacs': '登记有MAC的条目',
    'trackable': '本次有唯一标识的设备', 'comparable': '可跨次匹配设备',
    'missing': '本次未见地址', 'repeated': '连续出现的问题项',
    'listed': '基线条目', 'matched': '地址和设备标识均匹配', 'addressOnly': '仅地址匹配',
    'unknown': '身份待核实', 'unlisted': '清单外设备', 'moved': '登记地址变化',
    'conflict': '地址身份冲突', 'unseen': '基线本次未见',
    'issues': '问题项', 'verified': '有确认依据的漏洞项', 'suspected': '待核实漏洞项',
    'excluded': '复核排除项', 'urgent': '优先跟进项', 'open': '待跟进项', 'affected': '有待跟进问题的设备数',
    'exposure': '暴露项', 'configuration': '配置项', 'important': '重点设备待跟进项',
}
EVIDENCE_RULES = ('未提供的字段是未知值。基线指管理员导入的清单。'
               '部分完成或检查条件变化时只描述已观察到的正向差异。区分地址和设备，勿推断离线、入侵、'
               '违规、已修复或具体漏洞，勿将端口、配置或待核实项计为确认漏洞。使用纯文本。')
INSTRUCTION = ('仅依据输入的汇总数，用简体中文写三句不超过180字的值班摘要，分别说明变化、'
               '证据可信度和首要处置建议，引用关键数字。' + EVIDENCE_RULES)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class InspectionSummaries:
    """At most one tool-free request per new digest. Automatic calls share a daily network budget."""
    def __init__(self):
        self.lock = threading.Lock()
        self.pending = set()

    def generate(self, runtime, ident, body):
        metrics, auto = body.get('metrics'), body.get('automatic', False)
        profile = analysis_profile(body.get('analysisProfile'))
        if (set(body) - {'metrics', 'automatic', 'comparison', 'analysisProfile'} or type(auto) is not bool
                or not isinstance(metrics, dict) or not {'addresses', 'issues', 'open'} <= metrics.keys() <= METRICS.keys()
                or any(type(v) is not int or not 0 <= v <= 1000000 for v in metrics.values())
                or body.get('comparison') not in ('none', 'limited', 'full')):
            raise RequestError('巡检指标格式无效')
        run = runtime.get(ident)
        if run['status'] not in ('partial', 'completed') or run['request']['mode'] not in ('network', 'tcp'):
            raise RequestError('请等待本次网络体检结束')
        profile = profile or run.get('analysisProfile')
        data = {METRICS[k]: v for k, v in metrics.items()}
        data['完成度'] = '部分完成' if run['status'] == 'partial' else '已完成'
        data['历史参照'] = {'none': '无', 'limited': '覆盖有限', 'full': '同条件完整记录'}[body['comparison']]
        if (data['完成度'] == '部分完成' or body['comparison'] != 'full') and 'missing' in metrics:
            raise RequestError('覆盖有限，不能计算未见地址')
        model = runtime.settings.model
        instruction = INSTRUCTION if not profile else (
            '仅依据输入的汇总数，用简体中文写一份不超过 360 字的巡检解读。引用关键数字，从变化、'
            '证据和优先事项中挑选对读者最有用的信息。' + EVIDENCE_RULES + guidance(profile))
        key = _digest([ident, model, data, instruction])
        budget = _digest(_scope(run)[:2])
        today = datetime.now().date().isoformat()
        with self.lock:
            try:
                cached = runtime.db.get('inspectionSummary', key)
                return {'text': cached['text'], 'cached': True}
            except KeyError:
                pass
            if key in self.pending:
                raise RequestError('相同指标正在总结，请稍后查看')
            if auto:
                if not any(metrics.get(k) for k in ('added', 'missing', 'conflict', 'unlisted', 'moved', 'urgent')):
                    raise RequestError('未发现需自动总结的变化')
                try:
                    if runtime.db.get('inspectionBudget', budget)['day'] == today:
                        raise RequestError('本网络今日已自动总结，仍可手动生成')
                except KeyError:
                    pass
                runtime.db.put('inspectionBudget', {'id': budget, 'day': today})
            self.pending.add(key)
        try:
            inputs = [{'role': 'developer', 'content': instruction},
                      {'role': 'user', 'content': json.dumps(data, ensure_ascii=False)}]
            output = runtime.assistant.model.respond(inputs, [], max_output_tokens=1200)
            text = '\n'.join(p.get('text', '') for item in output if item.get('type') == 'message'
                             for p in item.get('content', []) if p.get('type') == 'output_text').strip()
            if not text:
                raise ModelError('模型没有返回巡检结论', code='empty_answer')
            saved = runtime.db.put('inspectionSummary', {'id': key, 'text': text[:2000]})
            return {'text': saved['text'], 'cached': False}
        finally:
            with self.lock:
                self.pending.discard(key)
