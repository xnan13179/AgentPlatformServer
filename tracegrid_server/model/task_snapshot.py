"""Prepare bounded evidence views without discarding any stored collection records."""
from collections import Counter
import ipaddress


def asset_views(operations):
    assets = {}
    for operation in operations:
        change = operation.get('change', {})
        asset = change.get('node')
        if asset:
            assets[asset['id']] = dict(asset)
        patch = change.get('patch')
        if patch and patch['id'] in assets:
            assets[patch['id']].update(patch)
    return list(assets.values())


def assessment_views(operations):
    latest = {op['assessment']['nodeId']: op['assessment'] for op in operations if op.get('assessment')}
    return list(latest.values())


def decision_snapshot(run):
    """Current facts for the next action, without replaying every historical assessment.

    This is a view only. Raw operations, assessments, tool responses and remediation
    remain available through the existing evidence tools and the final report.
    """
    operations, evidence = run.get('operations', []), run.get('evidence', [])
    assets, assessments = asset_views(operations), assessment_views(operations)
    coverage, _ = evidence_selection(evidence)
    findings = []
    for assessment in assessments:
        for finding in assessment.get('findings', []):
            facts = finding.get('evidenceSummary') or finding.get('description', '')
            findings.append({**{key: finding[key] for key in
                ('id', 'title', 'port', 'kind', 'severity', 'confidence', 'evidence', 'detector', 'issueKey', 'status') if key in finding},
                'target': assessment.get('ip'), 'facts': facts[:700]})
    return {'id': run.get('id'), 'scope': run['request']['scope'], 'status': run['status'],
        'phase': run.get('phase'), 'collectionComplete': run.get('collectionComplete', False),
        'assetCount': len(assets), 'findingCount': len(findings),
        'assets': [{**{key: asset[key] for key in ('id', 'ip', 'name', 'type', 'groupKey', 'observationState', 'openPorts', 'services') if key in asset},
                    'identityCategory': asset.get('identity', {}).get('category'),
                    'identityConfidence': asset.get('identity', {}).get('confidence', 'unknown'),
                    'identitySummary': asset.get('identity', {}).get('summary', '')[:400]} for asset in assets],
        'findings': findings,
        'checkCounts': dict(Counter(check.get('status', 'unknown') for assessment in assessments for check in assessment.get('checks', []))),
        'steps': [{**step, 'result': {key: value for key, value in run.get('stepResults', {}).get(step['id'], {}).items()
                                    if key in ('status', 'cursor', 'failures', 'reason', 'summary')}}
                  for step in run.get('plan', {}).get('steps', [])],
        'discoveryCoverage': [{**{key: value for key, value in item.items() if key != 'positiveAddresses'},
                               'positiveAddressCount': len(item.get('positiveAddresses', []))} for item in coverage],
        'evidenceCount': len(evidence), 'operationCount': len(operations),
        'recentOperations': [{key: op[key][:400] if isinstance(op[key], str) else op[key]
                              for key in ('id', 'title', 'output', 'evidence') if key in op} for op in operations[-8:]],
        'viewNote': '仅提供资产当前状态、最新问题事实与近期操作，不重复历史评估。完整证据和修复内容保存在原任务，可按资产或证据 ID 读取。'}


def evidence_view(evidence):
    record = evidence['record']
    if not isinstance(record.get('records'), list):
        return evidence
    # Thousands of negative probes must not push later positive observations out of the model context.
    records = record['records']
    positives = [item for item in records if item.get('reply') or item.get('hosts') or any(port.get('status') in ('open', 'closed') for port in item.get('ports', []))]
    statuses = Counter(port.get('status', 'unknown') for item in records for port in item.get('ports', []))
    diagnostic_codes = Counter(str(item['diagnostic']['errorCode']) for item in records
                               if isinstance(item.get('diagnostic'), dict) and item['diagnostic'].get('errorCode'))
    icmp_statuses = Counter(str(item['icmpStatus']) for item in records if item.get('icmpStatus'))
    return {**evidence, 'record': {**{key: value for key, value in record.items() if key != 'records'},
            'probeSummary': {'attempted': len(records), 'responded': len(positives),
                             'noPositiveResponse': len(records) - len(positives), 'portStates': dict(statuses),
                             'arpErrorCodes': dict(diagnostic_codes), 'icmpStatuses': dict(icmp_statuses)},
            'positiveRecords': positives[:64], 'detail': '完整逐地址原始结果保存在同一证据记录中；未响应不等于主机不存在'}}


def evidence_selection(evidence):
    """Retain every positive result, aggregate negatives by tool, and keep boundary/error references."""
    groups, selected = {}, set()
    for index, item in enumerate(evidence):
        record = item['record']
        if item['method'] not in ('arp_probe', 'nmap_discovery', 'nmap_host_probes', 'icmp_echo', 'tcp_connect', 'udp_discovery', 'dns_ptr', 'naabu_discovery', 'zmap_discovery', 'fast_port_discovery'):
            selected.add(index)
        group = groups.setdefault(item['method'], {'method': item['method'], 'evidenceRecords': 0,
            'requestedAddressChecks': 0, 'positiveAddresses': set(), 'resultStates': Counter(), 'first': index, 'last': index})
        group['evidenceRecords'] += 1
        group['last'] = index
        leaves = record.get('records', [record])
        for leaf in leaves:
            group['resultStates'][leaf.get('status', 'unknown')] += 1
            if leaf.get('target'):
                group['requestedAddressChecks'] += 1
            elif leaf.get('scope'):
                group['requestedAddressChecks'] += ipaddress.ip_network(leaf['scope']).num_addresses
            hosts = leaf.get('hosts', [])
            group['positiveAddresses'].update(host['ip'] for host in hosts)
            if leaf.get('reply') or any(port.get('status') in ('open', 'closed') for port in leaf.get('ports', []) if isinstance(port, dict)):
                if leaf.get('target'):
                    group['positiveAddresses'].add(leaf['target'])
        if record.get('hosts') or group['positiveAddresses'] - group.get('previous', set()):
            selected.add(index)
        # Keep positives even when the same asset was already seen through this method.
        if any(leaf.get('hosts') or leaf.get('reply') or any(port.get('status') in ('open', 'closed') for port in leaf.get('ports', []) if isinstance(port, dict)) for leaf in leaves):
            selected.add(index)
        group['previous'] = set(group['positiveAddresses'])
    coverage = []
    for group in groups.values():
        selected.update((group['first'], group['last']))
        coverage.append({key: value for key, value in group.items() if key not in ('first', 'last', 'previous', 'positiveAddresses')}
                        | {'positiveAddresses': sorted(group['positiveAddresses']),
                           'firstEvidence': evidence[group['first']]['id'], 'lastEvidence': evidence[group['last']]['id']})
    return coverage, [evidence_view(evidence[index]) for index in sorted(selected)]


def task_snapshot(run):
    coverage, evidence = evidence_selection(run['evidence'])
    operations = [{**{key: value for key, value in operation.items() if key not in ('output', 'change')},
                   'output': operation.get('output', '')[:1200 if operation.get('assessment') else 180]}
                  for operation in run['operations']]
    return {'scope': run['request']['scope'], 'status': run['status'],
            'collectionComplete': run.get('collectionComplete', run['status'] in ('completed', 'partial')),
            'plan': run.get('plan'), 'stepResults': {key: {k: v for k, v in result.items() if k != 'units'} for key, result in run.get('stepResults', {}).items()},
            'siteId': run.get('siteId'), 'agentId': run.get('agentId'), 'networkId': run.get('networkId'),
            'relatedTasks': [task_snapshot(child) for child in run.get('relatedTasks', [])],
            'assets': asset_views(run['operations']), 'discoveryCoverage': coverage,
            'evidence': evidence, 'omittedNegativeEvidence': len(run['evidence']) - len(evidence),
            'evidenceViewNote': '保留全部正响应和每个工具首末记录；无响应批次按工具汇总。完整逐地址原始证据保留在任务存储，不以省略明细推断跳过扫描。',
            'operations': operations}
