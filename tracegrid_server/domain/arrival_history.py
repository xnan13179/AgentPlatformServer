"""Remember only arrival events already reported in authenticated heartbeats."""
import ipaddress
import re
from datetime import datetime, timedelta, timezone

from .network.scopes import interface_scopes

LIMIT = 512
AGE = timedelta(days=7)
MAC = re.compile(r'(?:[a-f0-9]{2}:){5}[a-f0-9]{2}', re.I)


def retained_arrivals(agent, previous, now=None):
    now = now or datetime.now(timezone.utc)
    network = agent['network']
    scopes = {cidr: ipaddress.ip_network(cidr) for cidr in interface_scopes(network)}
    if not scopes:
        return []
    watch = network.get('neighborWatch')
    active = watch.get('active') if isinstance(watch, dict) else None
    records = {}

    def add(event):
        if not isinstance(event, dict) or event.get('arrival') is not True:
            return
        cidr, mac, method = event.get('cidr'), event.get('mac'), event.get('method')
        if not isinstance(cidr, str) or cidr not in scopes or method not in ('neighbor', 'arp_probe', 'icmp_echo'):
            return
        if mac is None and method != 'icmp_echo':
            return
        if mac is not None and (not isinstance(mac, str) or not MAC.fullmatch(mac)):
            return
        try:
            when = datetime.fromisoformat(event['observedAt']).astimezone(timezone.utc)
            ip = ipaddress.IPv4Address(event['ip'])
            if not now - AGE <= when <= now + timedelta(minutes=1) or ip not in scopes[cidr]:
                return
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            return
        # A later heartbeat may supply the MAC for the same initial observation.
        key = (when, cidr, str(ip))
        row = {'ip': str(ip), 'cidr': cidr, 'observedAt': when.isoformat(timespec='milliseconds'),
               'method': method, 'arrival': True}
        if mac:
            row['mac'] = mac.lower()
        if key not in records or mac:
            records[key] = row

    if previous and all(previous.get(k) == agent[k] for k in ('id', 'siteId', 'networkId')):
        for row in previous.get('recentArrivals', []):
            add(row)
    if (isinstance(active, dict) and all(active.get(k) == agent[k] for k in ('siteId', 'networkId'))
            and isinstance(active.get('devices'), list)):
        for row in active['devices']:
            add(row)
    return [records[key] for key in sorted(records, reverse=True)[:LIMIT]]
