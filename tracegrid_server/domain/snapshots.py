"""Validate incremental evidence and project site-scoped identities without rewriting raw records."""
import copy
from .run_state import retryable
from .discovery_report import discovery_report

STATES = {'running', 'paused', 'completed', 'partial', 'cancelled', 'failed'}


def accept_snapshot(job, snapshot):
    if not isinstance(snapshot, dict) or snapshot.get('status') not in STATES:
        raise ValueError('采集快照状态无效')
    revision = snapshot.get('revision')
    if type(revision) is not int or revision < 1:
        raise ValueError('快照版本无效')
    if revision <= job.get('workerRevision', 0):
        return False
    if snapshot.get('request') != job['executionRequest']:
        raise ValueError('采集目标或参数发生变化')
    previous_id = job.get('workerRunId')
    if previous_id and snapshot.get('id') != previous_id:
        raise ValueError('采集记录身份发生变化')
    if not isinstance(snapshot.get('id'), str) or not snapshot['id']:
        raise ValueError('采集记录缺少身份')
    operations, evidence = snapshot.get('operations'), snapshot.get('evidence')
    if not isinstance(operations, list) or not isinstance(evidence, list) or len(operations) > 100000 or len(evidence) > 100000:
        raise ValueError('证据或操作列表无效')
    before = job.get('workerSnapshot', {})
    if operations[:len(before.get('operations', []))] != before.get('operations', []) or evidence[:len(before.get('evidence', []))] != before.get('evidence', []):
        raise ValueError('已确认的原始证据不可覆盖或删除')
    if any(not isinstance(item, dict) or not isinstance(item.get('record'), dict) or not isinstance(item.get('id'), str) for item in evidence):
        raise ValueError('原始证据格式无效')
    if len({item['id'] for item in evidence}) != len(evidence):
        raise ValueError('证据标识重复')
    if any(not isinstance(item, dict) or item.get('index') != i or not isinstance(item.get('change'), dict) for i, item in enumerate(operations)):
        raise ValueError('操作顺序无效')
    for key in ('processed', 'total'):
        if type(snapshot.get(key)) is not int or snapshot[key] < 0:
            raise ValueError('进度无效')
    return True


def client_snapshot(run):
    result = copy.deepcopy(run)
    result['retryable'] = retryable(run)
    if run.get('request', {}).get('mode') == 'network':
        result['discoveryReport'] = discovery_report(run)
    for key in ('leaseToken', 'executionRequest', 'workerSnapshot', 'legacySnapshot', 'planning', 'submission'):
        result.pop(key, None)
    namespace = result.get('networkId')
    if not namespace:
        return result
    prefix = result['siteId'] + '/' + namespace + ':'
    def scoped(value):
        return prefix + value + (':' + result['agentId'] if value == 'agent-observer' else '') if isinstance(value, str) else value
    for op in result['operations']:
        if op.get('nodeId'):
            op['nodeId'] = scoped(op['nodeId'])
        change = op.get('change', {})
        for key in ('node', 'patch'):
            if change.get(key):
                change[key]['id'] = scoped(change[key]['id'])
                change[key].update(siteId=result['siteId'], networkId=namespace, agentId=result['agentId'])
        if change.get('link'):
            link = change['link']
            for key in ('id', 'source', 'target'):
                link[key] = scoped(link[key])
        if op.get('assessment'):
            op['assessment']['nodeId'] = scoped(op['assessment']['nodeId'])
        op.update(siteId=result['siteId'], agentId=result['agentId'])
    for item in result['evidence']:
        item.update(siteId=result['siteId'], networkId=namespace, agentId=result['agentId'])
    return result
