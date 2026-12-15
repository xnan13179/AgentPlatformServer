"""Small, valid JSON views for conversation; raw evidence stays in task storage."""
import json
from collections import Counter
from .task_snapshot import asset_views, assessment_views, evidence_selection


def encode_view(value, budget=24000):
    def bounded(item, limit, depth=0):
        if depth > 10:
            return {'detailOmitted': True}
        if isinstance(item, str):
            return item if len(item) <= 1600 else item[:1600] + '…[内容省略，可按证据 ID 查询]'
        if isinstance(item, list):
            result = [bounded(child, limit, depth + 1) for child in item[:limit]]
            if len(item) > limit:
                result.append({'omittedItems': len(item) - limit})
            return result
        if isinstance(item, dict):
            return {str(key): bounded(child, limit, depth + 1) for key, child in list(item.items())[:100]}
        return item
    for limit in (64, 32, 16, 8, 4, 2, 1):
        result = json.dumps(bounded(value, limit), ensure_ascii=False)
        if len(result) <= budget:
            return result
    return json.dumps({'detailOmitted': True, 'message': '内容超出单次读取预算，请按资产或证据 ID 查询。'}, ensure_ascii=False)


def chat_snapshot(run):
    operations, evidence = run.get('operations', []), run.get('evidence', [])
    assets = asset_views(operations)
    coverage, _ = evidence_selection(evidence)
    assessments = assessment_views(operations)
    return {'scope': run['request']['scope'], 'status': run['status'], 'summary': run.get('summary', ''),
            'issueEvidence': [{'asset': item.get('asset', item.get('nodeId')), 'ip': item.get('ip'), 'findings': item['findings']}
                                for item in assessments if item.get('findings')],
            'siteId': run.get('siteId'), 'agentId': run.get('agentId'),
            'assetCounts': dict(Counter(asset.get('observationState', 'unknown') for asset in assets
                                      if asset.get('type') != '采集器' and asset.get('ip') != 'Agent' and not asset.get('external') and asset.get('id') != 'agent-observer')),
            'assetCategories': dict(Counter((asset.get('identity') or {}).get('category') or asset.get('groupKey') or asset.get('type', '主机')
                                           for asset in assets if asset.get('observationState') == 'responded' and asset.get('id') != 'agent-observer')),
            'assets': [{key: asset.get(key) for key in ('id', 'name', 'ip', 'type', 'groupKey', 'observationState', 'observationMethods')}
                       for asset in assets],
            'discoveryCoverage': coverage, 'evidenceCount': len(evidence), 'operationCount': len(operations),
            'evidenceIndex': [{key: item.get(key) for key in ('id', 'method', 'observedAt')} for item in evidence],
            'stepResults': [{ 'stepId': key, **{k: v for k, v in item.items() if k in ('status', 'summary', 'reason', 'error')}}
                            for key, item in run.get('stepResults', {}).items()],
            'healthCounts': dict(Counter(check.get('status', 'unknown') for item in assessments for check in item.get('checks', []))),
            'relatedTasks': [chat_snapshot(child) for child in run.get('relatedTasks', [])],
            'viewNote': '这是摘要，省略明细不表示没有执行；按资产 ID 或证据 ID 查询原始记录。未确认线索不等于在线资源。'}


def asset_detail(run, ident):
    assets = [asset for asset in asset_views(run.get('operations', [])) if asset['id'] == ident or asset.get('ip') == ident]
    identities = {asset['id'] for asset in assets}
    return {'assets': assets,
            'assessments': [op['assessment'] for op in run.get('operations', [])
                            if op.get('assessment', {}).get('nodeId') in identities]}


def find_assets(run, query, state, cursor):
    if not isinstance(query, str) or len(query) > 200 or state not in ('all', 'candidate', 'responded', 'unknown') or type(cursor) is not int or cursor < 0:
        raise ValueError('资产查询参数无效')
    matches = [asset for asset in asset_views(run.get('operations', []))
               if (state == 'all' or asset.get('observationState', 'unknown') == state)
               and any(query.casefold() in str(asset.get(key, '')).casefold() for key in ('id', 'name', 'ip'))]
    page = matches[cursor:cursor + 32]
    return {'total': len(matches), 'nextCursor': cursor + len(page) if cursor + len(page) < len(matches) else None,
            'assets': [{key: str(asset.get(key, ''))[:200] for key in ('id', 'name', 'ip', 'observationState')} for asset in page]}


def evidence_detail(run, ident):
    return next((item for item in run.get('evidence', []) if item.get('id') == ident), {'error': '当前任务没有该证据'})
