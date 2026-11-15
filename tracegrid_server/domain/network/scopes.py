"""Derive scan networks from the authenticated collector's actual interface report."""
import ipaddress
from ..scope import ALLOWED


def interface_scopes(network):
    if not isinstance(network, dict) or network.get('available') is not True:
        return []
    scopes = set()
    for interface in network.get('interfaces', []):
        try:
            subnet = ipaddress.ip_network(interface['cidr'], strict=False)
            if subnet.version != 4 or not any(subnet.subnet_of(value) for value in ALLOWED):
                continue
            if interface.get('ip') and ipaddress.ip_address(interface['ip']) not in subnet:
                continue
            scopes.add(str(subnet))
        except (KeyError, ValueError, TypeError):
            continue
    return sorted(scopes)


def contains_scope(scopes, scope):
    target = ipaddress.ip_network(scope, strict=False)
    return any(target.subnet_of(ipaddress.ip_network(value)) for value in scopes)
