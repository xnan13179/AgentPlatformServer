"""Validate model actions without adding tools or imposing an investigation workflow."""
import re
from .host_plan import TOOLS as HOST_TOOLS
from .network.plan import SPECS
from .network.selections import validate_selections

DONE = '__agent_done__'


def validate_action_plan(raw, mode, allow_credentials=False):
    if (not isinstance(raw, dict) or set(raw) != {'summary', 'steps'}
            or not isinstance(raw['summary'], str) or not isinstance(raw['steps'], list)
            or len(raw['steps']) > 128):
        raise ValueError('智能体动作记录格式无效')
    registered = HOST_TOOLS if mode == 'local' else SPECS
    seen, steps = set(), []
    for step in raw['steps']:
        if not isinstance(step, dict) or set(step) not in (
                {'id', 'tool', 'dependsOn', 'reason'}, {'id', 'tool', 'dependsOn', 'reason', 'targets'}):
            raise ValueError('智能体动作字段无效')
        ident, tool, deps = step['id'], step['tool'], step['dependsOn']
        if (not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', ident)
                or ident in seen or not isinstance(tool, str) or tool not in registered):
            raise ValueError('动作标识重复或工具未注册')
        # Credential attempts are opt-in: without the task-level flag the plan is invalid,
        # so neither the model nor a hand-crafted request can smuggle the tool in.
        if tool == 'credential_audit' and not allow_credentials:
            raise ValueError('默认口令验证未获任务级授权，动作无效')
        if not isinstance(deps, list) or any(not isinstance(dep, str) or dep not in seen for dep in deps):
            raise ValueError('动作依赖无效')
        if not isinstance(step['reason'], str) or not step['reason'].strip():
            raise ValueError('缺少动作依据')
        if 'targets' in step:
            if mode == 'local':
                raise ValueError('本机检查不接受远程目标')
            validate_selections(step['targets'])
        seen.add(ident)
        steps.append({**step, 'reason': step['reason'][:600]})
    return {'summary': raw['summary'][:1000], 'steps': steps}


def ready_actions(plan, results):
    done = {ident for ident, state in results.items() if state.get('status') in ('completed', 'partial', 'skipped')}
    return [step for step in plan['steps'] if step['id'] not in done and all(dep in done for dep in step['dependsOn'])]
