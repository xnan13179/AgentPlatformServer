"""Final read-only analysis can retry without ever dispatching collection tools again."""
from time import sleep
from ..domain.snapshots import client_snapshot
from ..model.errors import failure_detail
from .operations import now, operation

MAX_ATTEMPTS = 3


def analyze_run(runtime, ident):
    with runtime.lock:
        if ident in runtime.active_analysis:
            return
        runtime.active_analysis.add(ident)
    try:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            run = runtime.get(ident)
            if run.get('desiredStatus') != 'running' or run['status'] != 'running' or run.get('aiSummary'):
                return
            status = run.get('collectionStatus', 'partial')
            try:
                answer = runtime.assistant.answer({**client_snapshot(run), 'status': status, 'collectionComplete': True},
                                                 '总结本次采集与体检，引用证据，说明站点、检查缺口和下一步建议。')
            except Exception as error:
                detail = {**failure_detail(error), 'at': now(), 'attempt': attempt}
                def record(value):
                    value.setdefault('analysisFailures', []).append(detail)
                    value.setdefault('agentState', {})['lastError'] = detail
                    if value['desiredStatus'] == 'running' and value['status'] == 'running':
                        value['error'] = detail['message'] + (f' 正在自动重试 AI 总结（{attempt}/{MAX_ATTEMPTS - 1}）；采集已结束，不会重新扫描。'
                                            if detail['retryable'] and attempt < MAX_ATTEMPTS else '')
                runtime.update(ident, record)
                if not detail['retryable'] or attempt == MAX_ATTEMPTS:
                    runtime._model_blocked(ident, 'analysis', 'AI 总结待重试：' + detail['message'] + ' 实际采集记录已保留；点击继续仅重新生成总结。')
                    return
                sleep(attempt)  # bounded backoff; each iteration rechecks user cancellation
                continue

            def save(value):
                if value['desiredStatus'] != 'running' or value['status'] != 'running' or value.get('aiSummary'):
                    return
                item = operation(value, 'AI 证据解读', answer, 'health', evidence='AI-' + ident)
                item['source'] = '控制中心 · 模型解释，非工具验证结果'
                value.update(aiSummary=answer, status=status, phase='finished', error='', summary=value['summary'] + '\n\n' + answer)
                state = value.setdefault('agentState', {})
                state['phase'] = 'finished'
                for key in ('blockedAt', 'message', 'lastError'):
                    state.pop(key, None)
            runtime.update(ident, save)
            return
    finally:
        with runtime.lock:
            runtime.active_analysis.discard(ident)
        runtime.agent.memory.remember(runtime.get(ident))
