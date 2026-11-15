"""Comparable discovery coverage, without counting names or the observer as live devices."""
from collections import Counter
from .network.plan import SPECS


def discovery_report(run):
    assets = {}
    for operation in run.get('operations', []):
        change = operation.get('change', {})
        node, patch = change.get('node'), change.get('patch')
        if node:
            assets[node['id']] = dict(node)
        if patch and patch['id'] in assets:
            assets[patch['id']].update(patch)
    resources = [asset for asset in assets.values() if asset.get('id') != 'agent-observer' and asset.get('type') != '采集器']
    candidates = [asset for asset in resources if asset.get('observationState') == 'candidate']
    final = run.get('status') in ('completed', 'partial', 'cancelled', 'failed') or run.get('collectionStatus') in ('completed', 'partial')
    verification = Counter(asset.get('verification', {}).get('state', 'not_checked' if final else 'pending') for asset in candidates)
    methods = {}
    for item in run.get('evidence', []):
        record, method = item['record'], item.get('method', '')
        entry = methods.setdefault(method, {'tool': method, 'records': 0, 'responded': set(), 'states': Counter()})
        entry['records'] += 1
        entry['states'][record.get('status', 'unknown')] += 1
        entry['responded'].update(host['ip'] for host in record.get('hosts', []) if host.get('ip'))
        if record.get('reply') or any(port.get('status') in ('open', 'closed') for port in record.get('ports', []) if isinstance(port, dict)):
            if record.get('target'):
                entry['responded'].add(record['target'])
    tools = [{**entry, 'states': dict(entry['states']), 'addressesWithRecords': len(entry['responded']),
              'responded': None} for entry in methods.values()]
    for entry in tools:
        entry.pop('responded')
        entry['label'] = SPECS.get(entry['tool'], ('', entry['tool']))[1]
        step = next((step for step in run.get('plan', {}).get('steps', []) if step['tool'] == entry['tool']), None)
        entry['stepStatus'] = run.get('stepResults', {}).get(step['id'], {}).get('status', 'planned') if step else 'unknown'
    return {'responded': sum(asset.get('observationState') == 'responded' for asset in resources),
            'candidates': len(candidates),
            'verification': {state: verification[state] for state in ('no_response', 'limited', 'not_checked', 'pending')},
            'scope': run['request'].get('scope', ''), 'tools': tools,
            'note': '响应资源按实际协议响应去重；其他线索分别记录复核无响应、复核受限或缺少记录，无响应不能判定设备离线或不存在。'}
