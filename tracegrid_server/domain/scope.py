import ipaddress
import re

ALLOWED = tuple(ipaddress.ip_network(value) for value in
                ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
MAX_NETWORK_ADDRESSES = 16384
MAX_TCP_PORTS = 1024
# Common management, web, mail, identity, storage, database and middleware endpoints.
DEFAULT_TCP_PORTS = [
    21, 22, 23, 25, 53, 80, 81, 88, 110, 111, 135, 139, 143, 161, 389, 443,
    445, 465, 515, 548, 554, 587, 631, 636, 873, 902, 990, 993, 995, 1080, 1099, 1194,
    1433, 1434, 1521, 1723, 1883, 2049, 2082, 2083, 2086, 2087, 2181, 2375, 2376, 2379, 2380, 2483,
    2484, 3000, 3128, 3260, 3268, 3269, 3306, 3389, 3690, 4369, 4443, 4848, 5000, 5001, 5044, 5060,
    5061, 5357, 5432, 5555, 5601, 5671, 5672, 5800, 5900, 5901, 5984, 5985, 5986, 6000, 6001, 6379,
    6380, 6443, 7001, 7002, 7199, 7443, 7474, 7687, 8000, 8001, 8008, 8009, 8010, 8020, 8042, 8069,
    8080, 8081, 8082, 8083, 8085, 8086, 8088, 8090, 8091, 8096, 8123, 8161, 8181, 8200, 8222, 8443,
    8500, 8545, 8554, 8787, 8834, 8848, 8880, 8888, 8983, 9000, 9001, 9002, 9009, 9042, 9060, 9080,
    9090, 9091, 9092, 9093, 9094, 9096, 9100, 9142, 9160, 9200, 9300, 9418, 9443, 9600, 9999, 10000,
    10050, 10051, 10250, 10255, 10443, 11211, 15672, 16010, 18080, 20000, 27017, 27018, 27019, 28017, 50000, 50070,
]
DEFAULT_UDP_PORTS = [137, 1900, 3702, 5353]


def validate_request(raw):
    if not isinstance(raw, dict):
        raise ValueError("任务参数必须为对象")
    mode = raw.get("mode", "local")
    if mode not in ("local", "tcp", "chat", "network"):
        raise ValueError("只支持本机体检、网段发现、TCP 检查和对话")
    try:
        network = ipaddress.ip_network(str(raw.get("scope", "127.0.0.1")), strict=False)
    except ValueError:
        raise ValueError("请输入有效 IPv4 地址或 CIDR") from None
    external = raw.get('external', False)
    if type(external) is not bool or external and mode != 'network':
        raise ValueError('外网模式仅用于网络检查')
    if network.version != 4 or not external and not any(network.subnet_of(allowed) for allowed in ALLOWED):
        raise ValueError("本机联调仅允许回环地址与 RFC1918 私网范围")
    if external and any(network.overlaps(ipaddress.ip_network(value)) for value in ('0.0.0.0/8', '127.0.0.0/8', '169.254.0.0/16', '224.0.0.0/4', '240.0.0.0/4')):
        raise ValueError('请输入具体的检查地址或网段')
    limit = MAX_NETWORK_ADDRESSES if mode == 'network' else 256
    if network.num_addresses > limit:
        raise ValueError(f"本次模式最多检查 {limit} 个地址；请拆分任务范围")
    ports = raw.get("ports", DEFAULT_TCP_PORTS if mode == 'network' else [22, 80, 443, 445, 3389])
    if not isinstance(ports, list) or not 1 <= len(ports) <= MAX_TCP_PORTS or any(
            type(port) is not int or not 1 <= port <= 65535 for port in ports):
        raise ValueError("请输入 1–1024 个有效端口")
    udp_ports = raw.get('udpPorts', DEFAULT_UDP_PORTS if mode == 'network' else [])
    if not isinstance(udp_ports, list) or any(type(port) is not int or port not in DEFAULT_UDP_PORTS for port in udp_ports):
        raise ValueError('UDP 发现仅支持 NBNS/137、SSDP/1900、WS-Discovery/3702、mDNS/5353')
    if type(raw.get('reverseDns', mode == 'network')) is not bool:
        raise ValueError('DNS 资源线索选项无效')
    timeout = raw.get("timeout", .5)
    if type(timeout) not in (int, float) or not .1 <= timeout <= 2:
        raise ValueError("超时必须在 0.1–2 秒之间")
    if mode in ("tcp", "network") and raw.get("approved") is not True:
        raise ValueError("请确认目标范围后再执行网络检查")
    if type(raw.get("analyze", False)) is not bool:
        raise ValueError("AI 分析选项无效")
    if type(raw.get('extended', False)) is not bool:
        raise ValueError('扩展体检选项无效')
    credential_audit = raw.get('credentialAudit', False)
    if type(credential_audit) is not bool:
        raise ValueError('默认口令验证授权选项无效')
    if credential_audit and mode != 'network':
        raise ValueError('默认口令验证仅用于网段检查任务')
    request_id = raw.get("requestId", "")
    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 100:
        raise ValueError("缺少有效 requestId")
    options = {}
    if 'external' in raw:
        options['external'] = external
    if 'scheme' in raw:
        if not external or raw['scheme'] not in ('http', 'https'):
            raise ValueError('目标网址协议无效')
        options['scheme'] = raw['scheme']
    if 'urlPort' in raw:
        if not external or type(raw['urlPort']) is not int or raw['urlPort'] not in ports:
            raise ValueError('网址端口无效')
        options['urlPort'] = raw['urlPort']
    if 'hostname' in raw:
        try:
            name = raw['hostname'].encode('idna').decode('ascii').lower().rstrip('.')
        except (AttributeError, UnicodeError):
            raise ValueError('目标域名无效') from None
        if not external or len(name) > 253 or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in name.split('.')):
            raise ValueError('目标域名无效')
        options['hostname'] = name
    if 'depth' in raw:
        if raw['depth'] not in ('light', 'deep'):
            raise ValueError('检查深度无效')
        options['depth'] = raw['depth']
    if 'selectedTools' in raw and raw['selectedTools'] is not None:
        tools = raw['selectedTools']
        if mode not in ('network', 'local'):
            raise ValueError('仅网络检查和本机体检支持自选功能')
        from .host_plan import TOOLS as HOST_TOOLS
        from .network.plan import SPECS
        registered = HOST_TOOLS if mode == 'local' else SPECS
        if (not isinstance(tools, list) or not 1 <= len(tools) <= 32
                or any(not isinstance(item, str) or item not in registered for item in tools)):
            raise ValueError('自选功能包含未注册工具或数量无效')
        options['selectedTools'] = list(dict.fromkeys(tools))
    return {"requestId": request_id, "mode": mode, "scope": str(network), **options,
            "ports": sorted(set(ports)), "udpPorts": sorted(set(udp_ports)), "timeout": float(timeout),
            "analyze": raw.get("analyze", False), "extended": raw.get('extended', False),
            "reverseDns": raw.get('reverseDns', mode == 'network'), "note": str(raw.get("note", ""))[:1000],
            "credentialAudit": credential_audit}


def targets(scope):
    return [str(ip) for ip in ipaddress.ip_network(scope).hosts()]
