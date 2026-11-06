"""Public labels come from observed interfaces, never a configured local-site caption."""
def agent_location(network):
    interfaces = (network or {}).get('interfaces', [])
    primary = next((item for item in interfaces if item.get('defaultRoute')), None)
    primary = primary or next((item for item in interfaces if item.get('ip')), {})
    return {'address': primary.get('ip', ''), 'network': primary.get('cidr', '')}


def agent_name(network):
    location = agent_location(network)
    return location['network'] or location['address'] or '等待网络上报'
