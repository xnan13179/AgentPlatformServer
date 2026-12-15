"""Resolve an explicitly supplied domain to pinned IPv4 targets before dispatch."""
import ipaddress
import re
import socket
from urllib.parse import urlsplit
from ..domain.errors import RequestError
from ..domain.scope import DEFAULT_TCP_PORTS, MAX_TCP_PORTS


def hostname(value):
    try:
        name = value.strip().rstrip('.').encode('idna').decode('ascii').lower()
    except (UnicodeError, AttributeError):
        raise RequestError('请输入有效域名或 IPv4 地址') from None
    if len(name) > 253 or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in name.split('.')):
        raise RequestError('请输入域名或 IPv4 地址，不包含路径和端口')
    return name


def resolve_target(raw):
    value = str(raw.get('scope', '')).strip()
    if '://' in value:
        try:
            url = urlsplit(value)
            if (url.scheme not in ('http', 'https') or not url.hostname
                    or url.username is not None or url.password is not None):
                raise ValueError()
            port = url.port if url.port is not None else (443 if url.scheme == 'https' else 80)
            if not 1 <= port <= 65535:
                raise ValueError()
        except ValueError:
            raise RequestError('请输入有效的 HTTP/HTTPS 网址、域名或 IPv4 地址') from None
        value = url.hostname
        ports = raw.get('ports', DEFAULT_TCP_PORTS)
        if not isinstance(ports, list) or not 1 <= len(ports) <= MAX_TCP_PORTS or any(
                type(item) is not int or not 1 <= item <= 65535 for item in ports):
            raise RequestError('请输入 1–1024 个有效端口')
        raw = {**raw, 'scope': value, 'scheme': url.scheme, 'urlPort': port,
               'ports': list(dict.fromkeys([port] + ports))}
    try:
        network = ipaddress.IPv4Network(value, strict=False)
        return [{**raw, 'scope': str(network)}]
    except ValueError:
        if '/' in value or re.fullmatch(r'[\d.]+', value):
            raise RequestError('请输入有效 IPv4 地址或网段') from None
    name = hostname(value)
    try:
        records = socket.getaddrinfo(name, None, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        raise RequestError('域名解析失败，请核对域名后重试') from None
    addresses = sorted({record[4][0] for record in records}, key=ipaddress.IPv4Address)
    if not addresses:
        raise RequestError('域名没有可用的 IPv4 解析记录')
    if len(addresses) > 16:
        raise RequestError('域名解析地址较多，请输入要检查的具体 IP')
    return [{**raw, 'scope': address + '/32', 'hostname': name} for address in addresses]
