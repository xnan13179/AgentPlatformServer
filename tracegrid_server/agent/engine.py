"""Observe -> decide -> dispatch. A missing model never authorizes a tool unless this process is explicitly started with TRACEGRID_BASELINE_WITHOUT_MODEL=1."""
import hashlib
import json
import os
import threading
from .memory import EpisodeMemory
from .policy import eligible_steps
from .skills import available_skills
from ..application.operations import now
from ..model.responses import ModelError
from ..domain.network.plan import validate_plan, SPECS


def _unconfigured(error):
    return _model_code(error) == 'unconfigured'


def _model_code(error):
    current = error
    for _ in range(8):
        if isinstance(current, ModelError):
            return current.code
        current = current.__cause__
        if current is None:
            return ''
    return ''


# A length cap or a dropped model reply must not freeze a plan that already names the next tool.
_CONTINUABLE = {'output_limit', 'timeout', 'incomplete', 'http', 'connection', 'interrupted'}


class AgentEngine:
    def __init__(self, database, assistant):
        self.db, self.assistant = database, assistant
        self.memory = EpisodeMemory(database)
        self.lock = threading.RLock()
        self.run_locks = {}

    def choose(self, run, capabilities):
        # A cached rule/fallback decision from an older version is not an AI decision.
        with self.lock:
            lock = self.run_locks.setdefault(run['id'], threading.RLock())
        with lock:
            try:
                run = self.db.get('run', run['id'])
            except KeyError:
                pass
            return self._choose(run, capabilities)

    def _choose(self, run, capabilities):
        if all(run.get('stepResults', {}).get(step['id'], {}).get('status') in ('completed', 'partial', 'skipped') for step in run['plan']['steps']):
            return {'done': True}
        observation_basis = [step['id'] for step in run['plan']['steps'] if step['tool'] != 'exposure_review'
                           and run.get('stepResults', {}).get(step['id'], {}).get('status') in ('completed', 'partial', 'skipped')]
        if run['request']['mode'] == 'network' and (not run.get('inspectionPlanned') or run.get('inspectionBasis') != observation_basis):
            pending_discovery = [step for step in run['plan']['steps']
                if SPECS[step['tool']][0] == '资源发现'
                and run.get('stepResults', {}).get(step['id'], {}).get('status') not in ('completed', 'partial', 'skipped')]
            if not pending_discovery:
                try:
                    checks = self.assistant.plan_checks(run, capabilities)
                    if not isinstance(checks, dict) or set(checks) != {'summary', 'steps'}:
                        raise ValueError('体检计划格式无效')
                    if any(step.get('tool') not in SPECS or SPECS[step['tool']][0] not in ('服务识别', '服务体检') and step['tool'] != 'response_verify' for step in checks['steps']):
                        raise ValueError('发现后只能添加已注册的服务检查')
                    available = {item['id'] for item in capabilities if item.get('available')}
                    if any(step['tool'] not in available for step in checks['steps']):
                        raise ValueError('不能安排当前不可用的服务工具')
                    # Replan remaining work after each result; completed steps and evidence are immutable.
                    kept = [step for step in run['plan']['steps'] if SPECS[step['tool']][0] == '资源发现'
                            or step['id'] in observation_basis]
                    review = {**next(step for step in run['plan']['steps'] if step['tool'] == 'exposure_review'),
                              'dependsOn': [step['id'] for step in checks['steps']]}
                    plan = validate_plan({'summary': checks['summary'], 'steps': kept + checks['steps'] + [review]})
                except Exception as error:
                    pending = [step for step in run['plan']['steps']
                               if run.get('stepResults', {}).get(step['id'], {}).get('status') not in ('completed', 'partial', 'skipped')]
                    # A bad replanning reply must not block a step the current plan already lists.
                    baseline = os.environ.get('TRACEGRID_BASELINE_WITHOUT_MODEL') == '1'
                    if (baseline and (_unconfigured(error) or pending)) or (pending and _model_code(error) in _CONTINUABLE):
                        def keep_plan(value):
                            value.update(inspectionPlanned=True, inspectionBasis=observation_basis)
                            value['revision'] = value.get('revision', 0) + 1
                        run = self.db.change('run', run['id'], keep_plan)
                    else:
                        raise ModelError('发现结果后的体检规划未完成；未启动后续检查，请恢复模型后继续。') from error
                else:
                    def save_plan(value):
                        value.update(plan={**plan, 'source': 'model'}, inspectionPlanned=True, inspectionBasis=observation_basis, total=len(plan['steps']))
                        value['revision'] = value.get('revision', 0) + 1
                    run = self.db.change('run', run['id'], save_plan)
        candidates = eligible_steps(run['plan'], run.get('stepResults', {}))
        if not candidates:
            pending = [step for step in run['plan']['steps'] if run.get('stepResults', {}).get(step['id'], {}).get('status') not in ('completed', 'partial', 'skipped')]
            if pending:
                raise ValueError('没有依赖就绪的操作，请检查计划；已有证据保留')
            return {'done': True}
        checkpoint = hashlib.sha256(json.dumps({'plan': run['plan'], 'states': run.get('stepResults', {}),
            'evidence': [item['id'] for item in run['evidence']]}, sort_keys=True).encode()).hexdigest()
        ident = run['id'] + '-' + checkpoint
        with self.lock:
            lock = self.run_locks.setdefault(run['id'], threading.RLock())
        with lock:
            try:
                saved = self.db.get('decision', ident)['decision']
                if saved.get('source') in ('model', 'baseline'):
                    return {**saved, 'plan': run['plan']}
            except KeyError:
                pass
            history = self.memory.recall(run)
            source = 'model'
            try:
                value = self.assistant.decide(run, candidates, capabilities, history, available_skills(capabilities))
                if not isinstance(value, dict) or set(value) != {'stepId', 'reason'}:
                    raise ValueError('决策格式无效')
                selected = next(step for step in candidates if step['id'] == value['stepId'])
                if not isinstance(value['reason'], str) or not value['reason'].strip():
                    raise ValueError('缺少执行依据')
                reason = value['reason'][:600]
            except Exception as error:
                baseline = os.environ.get('TRACEGRID_BASELINE_WITHOUT_MODEL') == '1'
                if not ((baseline and (_unconfigured(error) or isinstance(error, (ValueError, ModelError)))) or _model_code(error) in _CONTINUABLE):
                    raise ModelError('AI 动作决策未完成或返回无效；未执行下一项工具，请恢复模型后继续。') from error
                selected = candidates[0]
                reason = '尚未配置模型，按内置计划顺序执行' if _unconfigured(error) else '模型这次没有给出完整选择，按已排好的计划继续下一项'
                source = 'baseline'
            result = {'done': False, 'stepId': selected['id'], 'tool': selected['tool'], 'reason': reason,
                      'source': source, 'checkpoint': checkpoint, 'observedEvidence': len(run['evidence']),
                      'memoryReferences': [item['id'] for item in history], 'at': now()}
            self.db.put('decision', {'id': ident, 'runId': run['id'], 'decision': result})
            return {**result, 'plan': run['plan']}
