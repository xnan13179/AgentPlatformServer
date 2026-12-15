"""Per-endpoint observations help the model decide where deeper inspection is worthwhile."""
from ..model.task_snapshot import asset_views

FOLLOWUPS = {
    'web': ['service_fingerprint', 'web_audit', 'js_audit', 'app_exposure_audit', 'dir_audit', 'web_posture_audit', 'device_identity', 'nuclei_checks'],
    'tls': ['tls_certificate', 'nmap_tls_audit'],
    'ssh': ['nmap_ssh_audit', 'service_auth_audit'],
    'smb': ['nmap_smb_identity', 'nmap_smb_audit', 'nmap_smb_vuln', 'service_auth_audit'],
    'database': ['nmap_database_audit', 'service_auth_audit'],
    'rdp': ['nmap_rdp_audit', 'service_auth_audit'],
    'middleware': ['service_audit', 'service_auth_audit'],
    'auth': ['service_auth_audit'],
}


def inspection_state(run, capabilities):
    available = {item['id'] for item in capabilities if item.get('available')}
    evidence = run.get('evidence', [])
    assets = [item for item in asset_views(run.get('operations', []))
              if item.get('id') != 'agent-observer' and item.get('observationState') != 'candidate'
              and item.get('ip') not in (None, 'Agent')]
    identities = []
    for asset in assets:
        identity = asset.get('identity') or {}
        ports = asset.get('openPorts', [])
        records = [item for item in evidence if item.get('record', {}).get('available')
                   and (item['record'].get('target') == asset['ip']
                        or any(host.get('ip') == asset['ip'] for host in item['record'].get('hosts', [])))]
        methods = {item['method'] for item in records}
        followups = []
        if ports and ('nmap_services' not in methods or identity.get('confidence') == 'unknown'):
            followups.append('nmap_services')
        if ports and 'service_fingerprint' not in methods:
            followups.append('service_fingerprint')
        if any(port in (139, 445) for port in ports) and 'nmap_smb_identity' not in methods:
            followups.append('nmap_smb_identity')
        web = any('http' in service.lower() for service in asset.get('services', []))
        if (web or any(port in (80, 443, 631, 8080, 8443) for port in ports)) and 'device_identity' not in methods:
            followups.append('device_identity')
        identities.append({'target': asset['ip'], 'category': identity.get('category') or asset.get('groupKey') or asset.get('type'),
            'confidence': identity.get('confidence', 'unknown'), 'summary': identity.get('summary', ''),
            'basis': identity.get('basis', []), 'openPorts': ports,
            'possibleFollowups': [tool for tool in followups if tool in available]})
    endpoints = {(asset['ip'], port) for asset in assets for port in asset.get('openPorts', [])}
    # An explicit website already supplies a service endpoint, even before discovery succeeds.
    if run['request'].get('scheme') and run['request']['scope'].endswith('/32'):
        endpoints.update((run['request']['scope'].split('/')[0], port) for port in run['request']['ports'])
    result = []
    for target, port in sorted(endpoints):
        asset = next((item for item in assets if item['ip'] == target), {})
        service = ' '.join(item for item in asset.get('services', []) if item == f'TCP/{port}' or item.startswith(f'TCP/{port} · '))
        lower = service.lower()
        families = []
        primary = run['request'].get('scheme') if run['request'].get('urlPort', port) == port else None
        if port in (80, 81, 443, 631, 3000, 5000, 5001, 5601, 5984, 7001, 7002, 7443, 7474,
                    8000, 8001, 8008, 8069, 8080, 8081, 8082, 8083, 8085, 8086, 8088, 8090, 8091,
                    8096, 8123, 8161, 8181, 8200, 8443, 8500, 8787, 8848, 8880, 8888, 8983,
                    9000, 9001, 9080, 9090, 9091, 9200, 9443, 9600, 10000, 10250, 10255, 10443,
                    15672, 16010, 18080, 28017, 50070) or 'http' in lower or primary:
            families.append('web')
        if port in (443, 465, 636, 853, 993, 995, 2376, 6380, 8443, 9443, 10443) or 'ssl' in lower or 'https' in lower or primary == 'https':
            families.append('tls')
        if port == 22 or 'ssh' in lower: families.append('ssh')
        if port in (139, 445) or 'smb' in lower: families.append('smb')
        if port in (3306, 6379) or 'mysql' in lower or 'redis' in lower: families.append('database')
        if port == 3389 or 'rdp' in lower: families.append('rdp')
        if port in (2375, 2376, 6379, 6380, 11211, 9200, 27017, 27018, 27019) or any(name in lower for name in ('redis', 'memcached', 'elastic', 'docker', 'mongo')):
            families.append('middleware')
        if port in (21, 23, 161, 1433, 1521, 2181, 5432, 5900, 5901, 5985, 5986) or any(name in lower for name in ('ftp', 'telnet', 'vnc', 'winrm', 'postgres', 'mssql', 'oracle', 'zookeeper', 'snmp')):
            families.append('auth')
        records = [item for item in evidence if item.get('record', {}).get('target') == target
                   and (item['record'].get('port') == port
                        or any(svc.get('port') == port for svc in item['record'].get('services', []) if isinstance(svc, dict)))]
        latest = {item['method']: item for item in records}
        fingerprints = []
        extracted_endpoints = []
        usable, inconclusive = [], []
        for method, item in latest.items():
            record = item['record']
            if method == 'service_fingerprint':
                for svc in record.get('services', []):
                    if isinstance(svc, dict) and svc.get('port') == port:
                        fingerprints.extend(svc.get('webApps', []))
                        if svc.get('product'):
                            fingerprints.append((svc['product'] + ' ' + svc.get('version', '')).strip())
            if method == 'js_audit':
                extracted_endpoints.extend(record.get('endpoints', [])[:10])
            effective = record.get('available') and record.get('status') in ('completed', 'partial')
            if record.get('selectedScripts'):
                observed = {script['id'] for script in record.get('scripts', []) if script.get('output', '').strip()}
                if any(script not in observed for script in record['selectedScripts']):
                    effective = False
                if record.get('missingScripts'):
                    effective = False
            if method in ('web_audit', 'service_audit', 'service_auth_audit') and any(item.get('status') == 'unknown' for item in record.get('checks', [])):
                effective = False
            (usable if effective else inconclusive).append({'tool': method, 'evidence': item['id'],
                'reason': record.get('reason', '')[:250]})
        checked = {item['tool'] for item in usable}
        result.append({'target': target, 'port': port, 'serviceObserved': service,
            **({'fingerprints': list(dict.fromkeys(fingerprints))[:8]} if fingerprints else {}),
            **({'jsEndpoints': list(dict.fromkeys(extracted_endpoints))[:10]} if extracted_endpoints else {}),
            'usableChecks': usable, 'inconclusiveChecks': inconclusive,
            'possibleFollowups': list(dict.fromkeys(tool for family in families for tool in FOLLOWUPS[family]
                                                  if tool in available and tool not in checked))})
    return {'respondingAssets': len(assets),
            'assetIdentity': identities,
            'serviceEndpoints': len(result), 'endpoints': result,
            'note': '后续工具仅供自主选择，不是必跑清单。仅端口/Banner/HEAD/单次证书不算深入配置检查；无脚本输出不算完成该专项。'}
