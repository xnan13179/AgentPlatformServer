"""Derive execution targets from user input or a previously confirmed task, never model text."""
import ipaddress
import re

ADDRESS = re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?(?![\w./])')
CURRENT_LAN = re.compile(r'当前.{0,8}(?:内网|网段|局域网)|本机.{0,8}(?:网段|内网)|同一?\s*(?:wifi|wi-fi|热点)|current\s+(?:lan|subnet)', re.I)


def execution_scope(run, question, requested, mode, interfaces):
    if requested is not None and not isinstance(requested, str):
        raise ValueError('目标必须为内网 IPv4/CIDR 或 null')
    explicit = [ipaddress.ip_network(value, strict=False) for value in ADDRESS.findall(question)]
    if mode == 'local':
        if (requested and not ipaddress.ip_network(requested, strict=False).is_loopback
                or any(not value.is_loopback for value in explicit)):
            raise ValueError('local 只检查 Agent 部署主机；远程目标请使用 network')
        return '127.0.0.1/32'
    approved = list(explicit)
    previous = run['request']
    if previous['mode'] in ('network', 'tcp'):
        approved.append(ipaddress.ip_network(previous['scope']))
    current = None
    if CURRENT_LAN.search(question):
        candidates = [item for item in interfaces().get('interfaces', [])
                      if item.get('defaultRoute') and item.get('scanAllowed')]
        networks = {item['cidr'] for item in candidates}
        if len(networks) != 1:
            raise ValueError('未能唯一确定当前网段，请输入要检查的内网 IPv4/CIDR')
        current = ipaddress.ip_network(networks.pop())
        approved.append(current)
    if requested is None:
        if len(explicit) == 1:
            selected = explicit[0]
        elif current:
            selected = current
        elif len(explicit) > 1:
            raise ValueError('本次提供了多个目标，请为每次任务选择一个明确范围')
        elif previous['mode'] in ('network', 'tcp'):
            selected = ipaddress.ip_network(previous['scope'])
        else:
            raise ValueError('请提供要发现的内网 IPv4/CIDR，或明确要求扫描当前内网网段')
    else:
        selected = ipaddress.ip_network(requested, strict=False)
    if selected.version != 4 or not any(selected.subnet_of(value) for value in approved if value.version == 4):
        raise ValueError('目标超出用户指定或当前任务已确认的范围，请明确新的目标')
    return str(selected)
