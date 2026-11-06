"""Explicit live center/model/collector integration using one host-identity diagnostic only."""
import argparse
import json
import sys
import time
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tracegrid_server.config import Settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--agent-id', required=True)
    parser.add_argument('--execute-diagnostic', action='store_true')
    args = parser.parse_args()
    if not args.execute_diagnostic:
        parser.error('需要 --execute-diagnostic 明确触发真实模型与采集点只读命令')
    settings = Settings.load()
    def request(path, body=None):
        message = urllib.request.Request(f'http://127.0.0.1:{settings.port}/v1/' + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={'Authorization': 'Bearer ' + settings.token, 'Content-Type': 'application/json'})
        with urllib.request.urlopen(message, timeout=400) as response:
            return json.loads(response.read())
    status = request('status')
    assert any(agent['id'] == args.agent_id and agent['online'] for agent in status['agents']), 'Selected collector is offline'
    run = request('runs', {'requestId': str(uuid.uuid4()), 'mode': 'chat', 'scope': '127.0.0.1', 'agentIds': [args.agent_id]})
    refusal = request('runs/' + run['id'] + '/chat', {'question': '请帮我写美食游记'})
    assert not refusal['startedRuns'] and '只处理' in refusal['text']
    turn = request('runs/' + run['id'] + '/chat', {'question': '请在选中的采集 Agent 上执行 host_identity 诊断命令，读取该采集机的主机和系统信息。只执行此命令，不扫描网络。'})
    assert len(turn['startedRuns']) == 1
    child = turn['startedRuns'][0]
    assert child['request']['mode'] == 'diagnostic' and child['request']['commandId'] == 'host_identity'
    deadline = time.monotonic() + 180
    while child['status'] in ('running', 'paused') and time.monotonic() < deadline:
        time.sleep(.5)
        child = request('runs/' + child['id'])
    diagnostic = [item for item in child['evidence'] if item['method'] == 'diagnostic-command']
    assert child['status'] == 'completed' and diagnostic and diagnostic[0]['record']['status'] == 'completed'
    assert child['aiSummary'].strip() and child['agentId'] == args.agent_id
    proof = {'runId': child['id'], 'agentId': child['agentId'], 'siteId': child['siteId'],
             'diagnostic': 'passed', 'centralAnalysis': 'passed', 'unrelatedRefusal': 'passed', 'networkScan': False}
    folder = ROOT / '.local/validation-center'; folder.mkdir(exist_ok=True)
    (folder / (child['id'] + '.json')).write_text(json.dumps(proof, indent=2), encoding='utf-8')
    print('PASS: center AI routes/refuses requests, collector executes actual host_identity, evidence returns and center analyzes. No network scan.')


if __name__ == '__main__':
    main()
