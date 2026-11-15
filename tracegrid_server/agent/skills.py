"""Task-level skills compose executable atomic tools; they are not arbitrary prompts."""
from ..domain.network.plan import SPECS
from ..domain.host_plan import TOOLS as HOST_TOOLS

SKILLS = (
    {'id': 'host-health', 'name': '部署主机体检', 'goal': '按实际平台与用户目标逐项读取配置并保留证据',
     'tools': sorted(HOST_TOOLS)},
    {'id': 'network-discovery', 'name': '内网资源发现', 'goal': '多路协议独立发现并区分响应与缓存线索',
     'tools': [key for key, value in SPECS.items() if value[0] == '资源发现']},
    {'id': 'service-assessment', 'name': '服务识别与体检', 'goal': '依据已观测服务安排适用的只读检查',
     'tools': [key for key, value in SPECS.items() if value[0] in ('服务识别', '服务体检')]},
    {'id': 'risk-review', 'name': '风险与覆盖复核', 'goal': '结合证据标明风险候选和未检查项', 'tools': ['exposure_review']},
)


def available_skills(capabilities):
    tools = {item['id']: item for item in capabilities}
    return [{**skill, 'tools': [dict(id=ident, available=tools.get(ident, {}).get('available', False),
                                   reason=tools.get(ident, {}).get('reason', '')) for ident in skill['tools']]}
            for skill in SKILLS if any(ident in tools for ident in skill['tools'])]
