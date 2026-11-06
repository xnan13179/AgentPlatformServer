import ipaddress

ALLOWED = tuple(ipaddress.ip_network(value) for value in
                ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
MAX_NETWORK_ADDRESSES = 16384
DEFAULT_TCP_PORTS = [21, 22, 23, 25, 53, 80, 110, 135, 139, 143, 389, 443, 445, 515, 554, 587,
                     631, 993, 1433, 1521, 2049, 2375, 3306, 3389, 5357, 5432, 5900, 5985, 8000, 8080, 8443, 9100]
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
    if network.version != 4 or not any(network.subnet_of(allowed) for allowed in ALLOWED):
        raise ValueError("本机联调仅允许回环地址与 RFC1918 私网范围")
    limit = MAX_NETWORK_ADDRESSES if mode == 'network' else 256
    if network.num_addresses > limit:
        raise ValueError(f"本次模式最多检查 {limit} 个地址；请拆分任务范围")
    ports = raw.get("ports", DEFAULT_TCP_PORTS if mode == 'network' else [22, 80, 443, 445, 3389])
    if not isinstance(ports, list) or not 1 <= len(ports) <= 32 or any(
            type(port) is not int or not 1 <= port <= 65535 for port in ports):
        raise ValueError("请输入 1–32 个有效端口")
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
    request_id = raw.get("requestId", "")
    if not isinstance(request_id, str) or not 1 <= len(request_id) <= 100:
        raise ValueError("缺少有效 requestId")
    return {"requestId": request_id, "mode": mode, "scope": str(network),
            "ports": sorted(set(ports)), "udpPorts": sorted(set(udp_ports)), "timeout": float(timeout),
            "analyze": raw.get("analyze", False), "extended": raw.get('extended', False),
            "reverseDns": raw.get('reverseDns', mode == 'network'), "note": str(raw.get("note", ""))[:1000]}


def targets(scope):
    return [str(ip) for ip in ipaddress.ip_network(scope).hosts()]
