"""Provision private center/client/worker profiles without printing credentials."""
import argparse
import getpass
import json
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tracegrid_server.domain.agents import identifier


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    if os.name != 'nt':
        path.parent.chmod(0o700)
        path.chmod(0o600)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--agent-id', default='local-agent')
    parser.add_argument('--site-id', default='local-site')
    parser.add_argument('--network-id', default='local-lan')
    parser.add_argument('--name', default='Agent')
    parser.add_argument('--server-url', default='http://127.0.0.1:8766')
    parser.add_argument('--worker-profile', type=Path)
    parser.add_argument('--import-agent-model', action='store_true', help='Explicitly copy existing local Agent model configuration into private center settings')
    parser.add_argument('--no-model', action='store_true', help='Initialize collection without AI and without prompting for an API key')
    parser.add_argument('--base-url', default='https://api.ovooo.cfd/v1', help='Responses-compatible relay URL (no credentials)')
    parser.add_argument('--model', default='gpt-6.1-sol')
    args = parser.parse_args()
    for value in (args.agent_id, args.site_id, args.network_id):
        identifier(value)
    path = ROOT / '.local/settings.json'
    if path.exists():
        config = json.loads(path.read_text(encoding='utf-8-sig'))
    else:
        model = {'baseUrl': args.base_url, 'name': args.model, 'reasoning': 'high', 'apiKey': '' if args.no_model else os.environ.get('OPENAI_API_KEY', '')}
        if args.import_agent_model:
            old = ROOT.parent / 'AgentPlatformAgent/.local/settings.json'
            model = json.loads(old.read_text(encoding='utf-8-sig'))['model']
        elif not model['apiKey'] and not args.no_model:
            model['apiKey'] = getpass.getpass('Model key (empty = collection without AI): ')
        config = {'schemaVersion': 1, 'host': '127.0.0.1', 'port': 8766, 'token': secrets.token_urlsafe(32), 'model': model, 'agents': {}}
    policy = config.setdefault('agents', {}).get(args.agent_id)
    if policy and any(policy[key] != value for key, value in (('siteId', args.site_id), ('networkId', args.network_id))):
        raise SystemExit('Existing Agent identity differs; preserve it and provision another identity explicitly.')
    policy = policy or {'token': secrets.token_urlsafe(32), 'siteId': args.site_id, 'networkId': args.network_id,
                        'name': args.name, 'enabled': True}
    policy.pop('allowedScopes', None)  # Scan scope is derived from Agent interfaces, never a saved CIDR allowlist.
    config['agents'][args.agent_id] = policy
    write(path, config)
    write(ROOT / '.local/client.json', {'schemaVersion': 1, 'url': args.server_url, 'token': config['token']})
    output = args.worker_profile or ROOT / '.local/provision' / (args.agent_id + '.json')
    if not output.exists():
        write(output, {'schemaVersion': 1, 'agentId': args.agent_id, 'serverUrl': args.server_url,
                       'token': policy['token']})
    else:
        worker = json.loads(output.read_text(encoding='utf-8-sig'))
        if worker.get('token') != policy['token'] or worker.get('agentId') != args.agent_id or worker.get('serverUrl') != args.server_url:
            raise SystemExit('Existing worker profile differs; preserved without overwrite.')
    print('Private center/client/worker settings ready; no credentials printed.')


if __name__ == '__main__':
    main()
