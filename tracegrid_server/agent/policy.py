"""Only unfinished, dependency-ready actions can be selected. No target overrides."""
DONE = {'completed', 'partial', 'skipped'}
DISCOVERY = {'neighbor_inventory', 'dns_cache', 'local_discovery', 'dns_ptr', 'arp_probe',
             'nmap_host_probes', 'naabu_discovery', 'zmap_discovery', 'nmap_discovery',
             'icmp_echo', 'tcp_connect', 'udp_discovery', 'neighbor_refresh', 'response_verify'}


def eligible_steps(plan, results):
    done = {ident for ident, state in results.items() if state.get('status') in DONE}
    pending = [step for step in plan['steps'] if step['id'] not in done]
    discovery = any(step['tool'] in DISCOVERY for step in pending)
    return [step for step in pending if all(dep in done for dep in step['dependsOn'])
            and (not discovery or step['tool'] in DISCOVERY)
            and (step['tool'] != 'exposure_review' or len(pending) == 1)]
