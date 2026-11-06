"""Observe -> decide -> dispatch, with durable checkpoints and an explicit fallback."""
import hashlib
import json
import threading
from .memory import EpisodeMemory
from .policy import eligible_steps
from .skills import available_skills
from ..application.operations import now


class AgentEngine:
    def __init__(self, database, assistant):
        self.db, self.assistant = database, assistant
        self.memory = EpisodeMemory(database)
        self.lock = threading.RLock()
        self.run_locks = {}

    def choose(self, run, capabilities):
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
                return self.db.get('decision', ident)['decision']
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
            except Exception:
                selected, source = candidates[0], 'fallback'
                reason = '模型决策不可用或选择无效，按已校验计划选择依赖就绪的操作；不冒充模型决策。'
            result = {'done': False, 'stepId': selected['id'], 'tool': selected['tool'], 'reason': reason,
                      'source': source, 'checkpoint': checkpoint, 'observedEvidence': len(run['evidence']),
                      'memoryReferences': [item['id'] for item in history], 'at': now()}
            self.db.put('decision', {'id': ident, 'runId': run['id'], 'decision': result})
            return result
