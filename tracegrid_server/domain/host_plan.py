"""Local atomic actions. The collector independently validates the same contract."""
import re

CHECKS = {
    'firewall-profiles', 'defender-state', 'windows-uac', 'windows-rdp', 'windows-smb1', 'windows-guest',
    'windows-password-policy', 'windows-patch-recency', 'windows-update-service', 'windows-bitlocker',
    'windows-script-logging', 'disk-capacity', 'linux-ssh', 'linux-firewall', 'linux-aslr', 'linux-ptrace',
    'linux-kernel-pointers', 'linux-kernel-logs', 'linux-syn-cookies', 'linux-icmp-redirects', 'linux-ip-forward',
    'linux-shadow-permissions', 'linux-passwd-permissions', 'linux-sudoers-permissions', 'linux-sshd-permissions',
    'linux-root-accounts', 'linux-listening-services', 'lynis-audit',
}
TOOLS = CHECKS | {'local_inventory', 'host_review'}


def validate_host_plan(raw):
    if not isinstance(raw, dict) or set(raw) != {'summary', 'steps'} or not isinstance(raw['summary'], str):
        raise ValueError('主机体检计划格式无效')
    if not isinstance(raw['steps'], list) or not 2 <= len(raw['steps']) <= 32:
        raise ValueError('主机计划应包含资产信息、适用检查和最后的证据汇总')
    seen, tools, steps, inventory_id = set(), set(), [], None
    for step in raw['steps']:
        if not isinstance(step, dict) or set(step) != {'id', 'tool', 'dependsOn', 'reason'}:
            raise ValueError('主机步骤字段无效')
        ident, tool, deps = step['id'], step['tool'], step['dependsOn']
        if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', ident) or ident in seen:
            raise ValueError('步骤标识无效')
        if not isinstance(tool, str) or tool not in TOOLS or tool in tools or not isinstance(deps, list) or any(not isinstance(dep, str) or dep not in seen for dep in deps):
            raise ValueError('主机检查未注册、重复或依赖无效')
        if not isinstance(step['reason'], str) or not step['reason'].strip():
            raise ValueError('缺少主机检查依据')
        if tool == 'local_inventory':
            inventory_id = ident
        elif not inventory_id:
            raise ValueError('先读取部署主机信息，再选择检查')
        else:
            deps = list(dict.fromkeys(deps + [inventory_id]))
        steps.append({**step, 'dependsOn': deps, 'reason': step['reason'][:600]})
        seen.add(ident); tools.add(tool)
    if steps[0]['tool'] != 'local_inventory' or steps[-1]['tool'] != 'host_review':
        raise ValueError('本机计划必须以主机信息开始、以证据汇总结束')
    steps[-1]['dependsOn'] = [step['id'] for step in steps[:-1]]
    return {'summary': raw['summary'][:1000], 'steps': steps}
