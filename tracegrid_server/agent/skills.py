"""Task-level skills compose executable atomic tools; they are not arbitrary prompts."""
from ..domain.network.plan import SPECS
from ..domain.host_plan import TOOLS as HOST_TOOLS

SKILLS = (
    {'id': 'host-health', 'name': '部署主机体检', 'goal': '按实际平台与用户目标逐项读取配置并保留证据',
     'tools': sorted(HOST_TOOLS)},
    {'id': 'network-discovery', 'name': '资产与子域名发现', 'goal': '多路协议、并发端口存活与 22 源被动子域名并行发现，区分响应与候选线索',
     'tools': [key for key, value in SPECS.items() if value[0] == '资源发现']},
    {'id': 'service-assessment', 'name': '深度指纹与服务体检', 'goal': '先识别服务、130+ 企业组件与 Favicon/TLS 指纹，再按需编排协议/JS/暴露/认证/姿态检查',
     'tools': [key for key, value in SPECS.items() if value[0] in ('服务识别', '服务体检')]},
    {'id': 'deep-exposure-audit', 'name': '应用暴露与认证姿态深化', 'goal': '围绕已识别指纹与端口自主组合深度指纹、域名 DNS/CDN 情报、JS/SourceMap 审计、16 协议深度认证姿态、34+ 应用暴露核查、敏感目录发现与 Web 安全姿态检查',
     'tools': ['fast_port_discovery', 'passive_subdomain_discovery', 'domain_intel', 'service_fingerprint', 'js_audit', 'service_auth_audit', 'app_exposure_audit', 'dir_audit', 'web_posture_audit']},
    {'id': 'risk-review', 'name': '风险与覆盖复核', 'goal': '结合证据标明风险候选和未检查项', 'tools': ['exposure_review']},
)


def available_skills(capabilities):
    tools = {item['id']: item for item in capabilities}
    return [{**skill, 'tools': [dict(id=ident, available=tools.get(ident, {}).get('available', False),
                                   reason=tools.get(ident, {}).get('reason', '')) for ident in skill['tools']]}
            for skill in SKILLS if any(ident in tools for ident in skill['tools'])]
