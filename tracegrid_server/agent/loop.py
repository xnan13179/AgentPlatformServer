"""One model action at a time, persisted before execution or user interaction."""
import copy
import hashlib
import ipaddress
import json
from ..application.operations import now
from ..domain.agent_actions import validate_action_plan, ready_actions
from ..model.autonomous import available_actions
from ..model.responses import ModelError
from .skills import available_skills


def choose_action(engine, run, capabilities):
    steps = run.get('plan', {}).get('steps', [])
    pending = ready_actions(run.get('plan', {'steps': []}), run.get('stepResults', {}))
    if pending:
        step = pending[0]
        previous = next((item for item in reversed(run.get('agentState', {}).get('decisions', []))
                         if item.get('stepId') == step['id']), {})
        if previous.get('steeringVersion', 0) != run.get('steeringVersion', 0):
            return {'pending': True, 'replanRequired': True, 'plan': run['plan'],
                    'steeringVersion': run.get('steeringVersion', 0)}
        return {'done': False, 'stepId': step['id'], 'tool': step['tool'], 'reason': step['reason'],
                'source': 'model', 'checkpoint': previous.get('checkpoint', step['id']), 'plan': run['plan'],
                'steeringVersion': previous.get('steeringVersion', 0)}
    basis = {'steps': steps, 'results': run.get('stepResults', {}),
             'evidence': [item['id'] for item in run.get('evidence', [])], 'input': run.get('inputHistory', []),
             'steeringVersion': run.get('steeringVersion', 0)}
    checkpoint = hashlib.sha256(json.dumps(basis, sort_keys=True).encode()).hexdigest()
    ident = run['id'] + '-' + checkpoint
    try:
        saved = engine.db.get('decision', ident)['decision']
        return saved
    except KeyError:
        pass
    selected_tools = run.get('request', {}).get('selectedTools')
    if selected_tools:
        executed_tools = [step['tool'] for step in steps]
        remaining = [tool for tool in selected_tools if tool not in executed_tools]
        from ..domain.network.plan import SPECS
        tool_labels = {item['id']: item.get('name', item['id']) for item in capabilities}
        task_plan = [SPECS[t][1] if t in SPECS else tool_labels.get(t, t) for t in selected_tools]
        if not remaining:
            result = {'action': 'finish', 'done': True, 'source': 'user', 'checkpoint': checkpoint,
                      'steeringVersion': run.get('steeringVersion', 0),
                      'observedEvidence': len(run.get('evidence', [])), 'at': now(),
                      'reason': '用户自选功能已全部执行完成', 'taskPlan': task_plan, 'subgoal': '全部自选功能执行完毕'}
        else:
            tool = remaining[0]
            label = SPECS[tool][1] if tool in SPECS else tool_labels.get(tool, tool)
            step = {'id': 'a' + str(len(steps) + 1), 'tool': tool, 'dependsOn': [], 'reason': f'用户指定执行：{label}'}
            allowed_credentials = bool(run['request'].get('credentialAudit'))
            if tool == 'credential_audit' and not allowed_credentials:
                # The user picked a tool that is no longer authorized on this task (policy change
                # or a stale selection). Skip it with an explicit record instead of failing forever.
                result = {'action': 'execute', 'done': False, 'stepId': step['id'], 'tool': tool, 'source': 'user',
                          'checkpoint': checkpoint, 'steeringVersion': run.get('steeringVersion', 0),
                          'observedEvidence': len(run.get('evidence', [])), 'at': now(),
                          'reason': '默认口令验证未获本任务授权：已跳过该项并记录原因，其余自选功能继续',
                          'taskPlan': task_plan, 'subgoal': f'跳过未授权自选项：{label}',
                          'plan': {'summary': run['request'].get('note', '') or '按用户自选功能依次执行',
                                   'steps': steps + [{**step, 'reason': '用户自选项未授权，采集端将跳过并记录'}],
                                   'source': 'user'}}
            else:
                plan = validate_action_plan({'summary': run['request'].get('note', '') or '按用户自选功能依次执行',
                                             'steps': steps + [step]}, run['request']['mode'],
                                            allow_credentials=allowed_credentials)
                result = {'action': 'execute', 'done': False, 'stepId': step['id'], 'tool': tool, 'source': 'user',
                          'checkpoint': checkpoint, 'steeringVersion': run.get('steeringVersion', 0),
                          'observedEvidence': len(run.get('evidence', [])), 'at': now(),
                          'reason': step['reason'], 'taskPlan': task_plan, 'subgoal': f'执行自选功能：{label}',
                          'plan': {**plan, 'source': 'user'}}
        def persist_manual(value):
            if value['desiredStatus'] != 'running' or value.get('steeringVersion', 0) != run.get('steeringVersion', 0):
                return
            if result.get('plan'):
                value.update(plan=copy.deepcopy(result['plan']), total=len(selected_tools))
            state = value.setdefault('agentState', {})
            state['autonomousMode'] = False
            state['executionMode'] = 'manual'
            state['lastAction'] = result['reason']
            if result.get('tool'):
                state['lastTool'] = result['tool']
            state['actionCount'] = len(value.get('plan', {}).get('steps', []))
            state['actionLimit'] = len(selected_tools)
            state.update(taskPlan=result['taskPlan'], currentGoal=result['subgoal'])
            value['revision'] += 1
        saved = engine.db.change('run', run['id'], persist_manual)
        if saved.get('steeringVersion', 0) != run.get('steeringVersion', 0):
            return {'contextChanged': True}
        if saved['desiredStatus'] != 'running':
            return {'deferred': True}
        engine.db.put('decision', {'id': ident, 'runId': run['id'], 'decision': result})
        return result
    try:
        action = engine.assistant.act(run, capabilities, engine.memory.recall(run), available_skills(capabilities))
        if not isinstance(action, dict):
            raise ValueError('智能体动作格式无效')
        kind = action.get('action')
        reason = action.get('reason')
        if kind not in ('execute', 'ask_user', 'finish') or not isinstance(reason, str) or not reason.strip():
            raise ValueError('智能体没有返回有效行动和依据')
        result = {'action': kind, 'reason': reason[:600], 'source': 'model', 'checkpoint': checkpoint,
                  'steeringVersion': run.get('steeringVersion', 0),
                  'observedEvidence': len(run.get('evidence', [])), 'at': now(),
                  'taskPlan': action.get('taskPlan', []), 'subgoal': action.get('subgoal', '')}
        if kind == 'execute':
            tool = action.get('tool')
            if tool not in {item['id'] for item in available_actions(run, capabilities)}:
                raise ValueError('智能体选择了不可用工具')
            step = {'id': 'a' + str(len(steps) + 1), 'tool': tool, 'dependsOn': [], 'reason': reason[:600]}
            if action.get('targets'):
                step['targets'] = action['targets']
                scope = ipaddress.ip_network(run['request']['scope'])
                for endpoint in step['targets']:
                    if (ipaddress.ip_address(endpoint['target']) not in scope
                            or endpoint['port'] not in run['request']['ports']):
                        raise ValueError('智能体选择的端点超出任务范围')
            plan = validate_action_plan({'summary': run['request'].get('note', '') or '按实际观测逐步检查',
                                         'steps': steps + [step]}, run['request']['mode'],
                                        allow_credentials=bool(run['request'].get('credentialAudit')))
            result.update(done=False, stepId=step['id'], tool=tool, plan={**plan, 'source': 'model'})
        elif kind == 'ask_user':
            question, options = action.get('question'), action.get('options', [])
            if (not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000
                    or not isinstance(options, list) or len(options) > 6
                    or any(not isinstance(item, str) or not 1 <= len(item) <= 200 for item in options)):
                raise ValueError('智能体提问格式无效')
            result.update(deferred=True, blockedBy='user', question=question.strip(), options=options)
        else:
            result['done'] = True
    except Exception as error:
        if isinstance(error, ModelError):
            raise
        detail = str(error).strip()[:180] if isinstance(error, ValueError) else ''
        message = '智能体动作决策未完成，请恢复模型连接后继续。' + (f'（{detail}）' if detail else '')
        raise ModelError(message) from error

    def persist(value):
        if value['desiredStatus'] != 'running' or value.get('steeringVersion', 0) != run.get('steeringVersion', 0):
            return
        if result.get('plan'):
            value.update(plan=copy.deepcopy(result['plan']), total=len(result['plan']['steps']))
        state = value.setdefault('agentState', {})
        state['autonomousMode'] = True
        state['lastAction'] = result['reason']
        if result.get('tool'):
            state['lastTool'] = result['tool']
        state['actionCount'] = len(value.get('plan', {}).get('steps', []))
        state['actionLimit'] = 128
        state.update(taskPlan=result['taskPlan'], currentGoal=result['subgoal'])
        value['revision'] += 1
    saved = engine.db.change('run', run['id'], persist)
    if saved.get('steeringVersion', 0) != run.get('steeringVersion', 0):
        return {'contextChanged': True}
    if saved['desiredStatus'] != 'running':
        return {'deferred': True}
    engine.db.put('decision', {'id': ident, 'runId': run['id'], 'decision': result})
    return result
