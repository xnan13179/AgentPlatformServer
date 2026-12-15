"""Plan validation is independent of the model and tool process implementations."""
import re
from .selections import validate_selections
SPECS = {
    'neighbor_inventory': ('资源发现', '邻居缓存资源清单'),
    'dns_cache': ('资源发现', '系统 DNS 资源线索'),
    'local_discovery': ('资源发现', '同网段设备广播与多播发现'),
    'dns_ptr': ('资源发现', 'DNS 反向名称线索'),
    'passive_subdomain_discovery': ('资源发现', '多源被动子域名发现'),
    'domain_intel': ('资源发现', '域名 DNS / CDN 与邮件安全情报'),
    'arp_probe': ('资源发现', '直连网段 ARP 地址解析'),
    'nmap_host_probes': ('资源发现', 'Nmap SYN/ACK/ICMP/UDP 多报文发现'),
    'naabu_discovery': ('资源发现', 'Naabu TCP Connect 发现'),
    'zmap_discovery': ('资源发现', 'ZMap 限速 SYN 发现（Linux）'),
    'nmap_discovery': ('资源发现', 'Nmap 多端口发现 · 不依赖 Ping'),
    'icmp_echo': ('资源发现', 'ICMP Echo 发现'),
    'tcp_connect': ('资源发现', 'TCP 端口观测'),
    'udp_discovery': ('资源发现', 'UDP 设备发现 · NBNS/mDNS/SSDP/WSD'),
    'neighbor_refresh': ('资源发现', '复核探测后的邻居缓存'),
    'response_verify': ('资源发现', '已发现资源线索的多协议补充复核'),
    'nmap_services': ('服务识别', 'Nmap 服务与版本识别'),
    'nmap_smb_identity': ('服务识别', 'SMB 系统与计算机身份'),
    'device_identity': ('服务识别', '设备属性与 Web 产品识别'),
    'nuclei_checks': ('服务体检', 'Nuclei 资产问题专项检查'),
    'http_headers': ('服务体检', 'HTTP 响应头体检'),
    'web_audit': ('服务体检', 'Web 配置与信息暴露检查'),
    'service_audit': ('服务体检', '数据库与中间件访问控制检查'),
    'tls_certificate': ('服务体检', 'TLS 证书与协议检查'),
    'ssh_banner': ('服务识别', 'SSH Banner 识别'),
    'nuclei_baseline': ('服务体检', 'Nuclei HTTP 配置规则'),
    'nmap_smb_audit': ('服务体检', 'SMB 协议与签名配置'),
    'nmap_ssh_audit': ('服务体检', 'SSH 算法与主机公钥'),
    'nmap_tls_audit': ('服务体检', 'TLS 协议与密码套件'),
    'nmap_database_audit': ('服务体检', 'MySQL / Redis 协议与信息暴露'),
    'nmap_rdp_audit': ('服务体检', 'RDP 加密与身份验证协商'),
    'nmap_smb_vuln': ('服务体检', 'SMB MS17-010 漏洞检测'),
    'fast_port_discovery': ('资源发现', '并发主机与多端口存活探测'),
    'service_fingerprint': ('服务识别', '深度服务协议与 Web 组件指纹识别'),
    'js_audit': ('服务体检', '前端 JS 敏感特征与接口路径审计'),
    'service_auth_audit': ('服务体检', '16 协议认证姿态与未授权访问审计'),
    'app_exposure_audit': ('服务体检', '应用与管理控制台暴露专项核查'),
    'dir_audit': ('服务体检', 'Web 敏感目录与接口路径发现'),
    'web_posture_audit': ('服务体检', 'Web 输出编码、表单与错误回显检查'),
    'credential_audit': ('服务体检', '默认口令与弱口令验证（需显式授权，默认关闭）'),
    'exposure_review': ('风险分析', '暴露面规则复核'),
}


def validate_plan(raw):
    if not isinstance(raw, dict) or set(raw) != {'summary', 'steps'}:
        raise ValueError('计划格式无效')
    steps = raw['steps']
    if not isinstance(steps, list) or not 1 <= len(steps) <= 32:
        raise ValueError('计划必须包含 1–32 项原子操作')
    if not isinstance(raw['summary'], str):
        raise ValueError('计划摘要无效')
    seen, tools, normalized = set(), set(), []
    tcp_id = None
    for step in steps:
        if not isinstance(step, dict) or set(step) not in ({'id', 'tool', 'dependsOn', 'reason'}, {'id', 'tool', 'dependsOn', 'reason', 'targets'}):
            raise ValueError('计划步骤字段无效')
        if 'targets' in step:
            validate_selections(step['targets'])
        ident, tool, deps = step['id'], step['tool'], step['dependsOn']
        if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', ident) or ident in seen:
            raise ValueError('步骤 ID 无效')
        if tool not in SPECS or tool in tools or not isinstance(deps, list) or any(not isinstance(dep, str) or dep not in seen for dep in deps):
            raise ValueError('工具不在清单中、重复或依赖顺序无效')
        # Discovery must precede all active service probes; the model cannot supply targets or commands.
        requires_tcp = tool == 'neighbor_refresh' or SPECS[tool][0] in ('服务识别', '服务体检', '风险分析')
        if requires_tcp and 'tcp_connect' not in tools:
            raise ValueError('服务识别与体检需要已授权 TCP 观测作为前置步骤')
        if tool == 'tcp_connect':
            tcp_id = ident
        if requires_tcp and tcp_id not in deps:
            deps = list(dict.fromkeys(deps + [tcp_id]))
        if not isinstance(step['reason'], str):
            raise ValueError('步骤理由无效')
        normalized.append({**step, 'dependsOn': deps, 'reason': step['reason'][:500]})
        seen.add(ident)
        tools.add(tool)
    if 'tcp_connect' not in tools or 'exposure_review' not in tools:
        raise ValueError('网络计划必须包含 TCP 观测与暴露面复核')
    if steps[-1]['tool'] != 'exposure_review':
        raise ValueError('暴露面复核必须在最后')
    # Port-open scanners alone miss devices with closed/filtered ports. Keep independent discovery.
    for index, tool in enumerate(('neighbor_inventory', 'dns_cache', 'local_discovery', 'dns_ptr', 'arp_probe', 'nmap_discovery', 'icmp_echo', 'udp_discovery')):
        if tool not in tools:
            ident = 'discovery' + str(index)
            while ident in seen:
                ident += 'x'
            seen.add(ident)
            normalized.insert(index, {'id': ident, 'tool': tool, 'dependsOn': [],
                                      'reason': '多路独立发现：ARP、Nmap、ICMP、UDP 不互相作为存活前提；不可用时保留明确原因'})
    if 'neighbor_refresh' not in tools:
        ident = 'refresh-neighbors'
        while ident in seen:
            ident += 'x'
        index = next(i for i, step in enumerate(normalized) if step['tool'] == 'tcp_connect') + 1
        normalized.insert(index, {'id': ident, 'tool': 'neighbor_refresh', 'dependsOn': [tcp_id],
                                  'reason': '探测会更新 ARP/邻居缓存，再读一次，保留阻止 ICMP/TCP 但回复 ARP 的设备线索'})
    discovery = {step['id'] for step in normalized if SPECS[step['tool']][0] == '资源发现'}
    if any(any(dep not in discovery for dep in step['dependsOn']) for step in normalized if step['id'] in discovery):
        raise ValueError('资源发现不能依赖服务体检；请先完成发现阶段')
    # A task may finish only after an explicit final response check. The model still chooses/dispatches it.
    verify = next((step for step in normalized if step['tool'] == 'response_verify'), None)
    other_discovery = [step for step in normalized if step['id'] in discovery and step['tool'] != 'response_verify']
    if verify and any(verify['id'] in step['dependsOn'] for step in other_discovery):
        raise ValueError('补充复核必须在其他发现完成后执行，不能作为其他发现的前置条件')
    if verify is None:
        ident = 'verify-responses'
        while ident in seen:
            ident += 'x'
        verify = {'id': ident, 'tool': 'response_verify', 'dependsOn': [],
                  'reason': '结束发现前，对已发现但未收到有效响应的资源线索进行一次独立多协议复核；逐条保留响应、无响应或受限结果，不自动判定离线。'}
    verify = {**verify, 'dependsOn': [step['id'] for step in other_discovery]}
    normalized = other_discovery + [verify] + [step for step in normalized if step['id'] not in discovery]
    return {'summary': raw['summary'][:1000], 'steps': normalized}


def default_plan(capabilities=None):
    tools = ['neighbor_inventory', 'dns_cache', 'local_discovery', 'arp_probe', 'nmap_discovery', 'icmp_echo', 'udp_discovery', 'dns_ptr', 'tcp_connect', 'neighbor_refresh', 'nmap_services', 'http_headers', 'tls_certificate', 'ssh_banner', 'exposure_review']
    available = {item['id'] for item in capabilities or [] if item.get('available')}
    if 'nmap_host_probes' in available:
        tools.insert(4, 'nmap_host_probes')
    if 'naabu_discovery' in available and 'nmap_discovery' not in available:
        tools.insert(3, 'naabu_discovery')
    if 'nuclei_baseline' in available:
        tools.insert(-1, 'nuclei_baseline')
    return validate_plan({'summary': '发现授权范围资源，识别可达服务，再进行无认证只读体检与风险复核。',
        'steps': [{'id': 's' + str(i + 1), 'tool': tool, 'dependsOn': [] if i == 0 else ['s' + str(i)],
                   'reason': SPECS[tool][1]} for i, tool in enumerate(tools)]})
