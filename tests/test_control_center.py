"""In-process synthetic workers exercise real HTTP transport; no model or network scans."""
import copy
import http.client
import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tracegrid_server.application.runtime import Runtime
from tracegrid_server.config import Settings
from tracegrid_server.domain.network.plan import default_plan
from tracegrid_server.domain.host_plan import validate_host_plan
from tracegrid_server.domain.scope import DEFAULT_TCP_PORTS
from tracegrid_server.domain.snapshots import client_snapshot
from tracegrid_server.storage.database import Database
from tracegrid_server.transport.http import make_server

AGENT_ROOT = Path(__file__).resolve().parents[2] / 'AgentPlatformAgent'
sys.path.insert(0, str(AGENT_ROOT))
from tracegrid.application.runtime import Runtime as WorkerRuntime
from tracegrid.storage.runs import RunStore
from tracegrid.worker.collector import Collector, NoModel
from tracegrid.worker.config import WorkerSettings


class Assistant:
    def plan(self, request, capabilities):
        if request['mode'] == 'local':
            return validate_host_plan({'summary': 'synthetic host plan', 'steps': [
                {'id': 'inventory', 'tool': 'local_inventory', 'dependsOn': [], 'reason': '观察部署主机'},
                {'id': 'review', 'tool': 'host_review', 'dependsOn': ['inventory'], 'reason': '汇总本轮证据'}]})
        return default_plan()

    def decide(self, run, candidates, *_):
        return {'stepId': candidates[0]['id'], 'reason': 'synthetic model selected a ready action'}

    def plan_checks(self, *_):
        return {'summary': 'synthetic observation-based plan; no applicable service tools', 'steps': []}

    def answer(self, *_):
        return '合成证据分析，非漏洞验证。'


class CenterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.settings = Settings(token='fixture-client-' * 4, port=0, data_dir=self.root, config_file=self.root / 'settings.json',
            agents={key: {'token': ('fixture-' + key + '-') * 6, 'siteId': 'site-' + key,
                          'networkId': 'lan-' + key, 'name': '采集点 ' + key,
                          'allowedScopes': ['192.168.50.0/24']}
                    for key in ('a', 'b')})
        self.database = Database(self.root / 'control.db')
        # Keep coverage of recoverable v2 assignments; new production Runtime defaults to v3.
        self.runtime = Runtime(self.settings, self.database, Assistant(), agent_loop_version=2)
        self.server = make_server(self.settings, self.runtime)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.workers = []

    def tearDown(self):
        for worker in self.workers:
            for thread in list(worker.runtime.workers.values()):
                thread.join(3)
                self.assertFalse(thread.is_alive())
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        self.runtime.close(); self.database.close(); self.temp.cleanup()

    def request(self, path, body=None, token=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        connection.request('GET' if body is None else 'POST', '/v1/' + path,
            body=None if body is None else json.dumps(body),
            headers={'Authorization': 'Bearer ' + (token or self.settings.token), 'Content-Type': 'application/json'})
        response = connection.getresponse(); value = json.loads(response.read()); connection.close()
        return response.status, value

    def worker(self, ident, inventory=None, health=None):
        policy = self.settings.agents[ident]
        settings = WorkerSettings(ident, policy['token'], f'http://127.0.0.1:{self.server.server_port}',
                                  self.root / ident / 'data', interval=.01)
        runtime = WorkerRuntime(RunStore(settings.data_dir), NoModel(),
            inventory=inventory or (lambda _: {'hostname': 'fixture-' + ident, 'os': 'fixture', 'addresses': ['127.0.0.1'], 'notes': []}),
            health=health or (lambda *_: []),
            network_tools=SimpleNamespace(capabilities=lambda: [], execute=lambda *_: {
                'available': False, 'status': 'skipped', 'reason': 'synthetic unavailable', 'hosts': []}))
        collector = Collector(settings, runtime=runtime, describe=lambda: {
            'version': 'fixture', 'agentLoopVersion': 2, 'network': {'available': True, 'interfaces': [{'cidr': '192.168.50.0/24', 'defaultRoute': True, 'scanAllowed': True}]},
            'networkTools': [], 'hostTools': [{'id': name, 'available': True} for name in ('local_inventory', 'host_review')], 'execution': {'elevated': False}})
        runtime.host.tools = SimpleNamespace(capabilities=lambda: [], execute=lambda tool, request: runtime.inventory(request['scope']))
        self.workers.append(collector)
        return collector

    def create(self, **changes):
        runs = self.runtime.create({'requestId': 'fixture-submission', 'mode': 'local', 'scope': '127.0.0.1',
                                    'agentIds': ['a', 'b'], 'analyze': True, **changes})
        for _ in range(100):
            if not any(self.runtime.get(run['id']).get('planning') for run in runs):
                break
            time.sleep(.001)
        return [self.runtime.get(run['id']) for run in runs]

    def pump(self, workers, ids):
        for _ in range(150):
            for worker in workers:
                worker.tick()
            runs = [self.runtime.get(ident) for ident in ids]
            if all(run['status'] in ('completed', 'partial', 'cancelled', 'failed') for run in runs):
                return runs
            time.sleep(.01)
        self.fail('synthetic tasks did not finish')

    def test_two_sites_execute_at_same_time_and_same_ip_stays_separate(self):
        entered = [threading.Event(), threading.Event()]
        release = threading.Event()
        def inventory(index):
            def collect(_):
                entered[index].set(); release.wait(2)
                return {'hostname': 'fixture', 'os': 'fixture', 'addresses': ['127.0.0.1'], 'notes': []}
            return collect
        a, b = self.worker('a', inventory(0)), self.worker('b', inventory(1))
        a.tick(); b.tick()
        runs = self.create()
        try:
            a.tick(); b.tick()
            self.assertTrue(entered[0].wait(1) and entered[1].wait(1), 'different Agents should collect concurrently')
        finally:
            release.set()
        finished = self.pump([a, b], [run['id'] for run in runs])
        self.assertTrue(all(run['status'] == 'completed' for run in finished))
        assets = [next(op['change']['node'] for op in client_snapshot(run)['operations'] if op['change'].get('node')) for run in finished]
        self.assertEqual(assets[0]['ip'], assets[1]['ip'])
        self.assertNotEqual(assets[0]['id'], assets[1]['id'])
        self.assertNotEqual(assets[0]['siteId'], assets[1]['siteId'])
        self.assertTrue(all(any(op['title'] == 'AI 证据解读' for op in run['operations']) for run in finished))
        self.assertTrue(all(not value['request']['analyze'] for worker in (a, b) for value in worker.store.runs.values()))

    def test_offline_site_waits_without_blocking_online_site(self):
        a = self.worker('a'); a.tick()
        runs = self.create()
        self.pump([a], [runs[0]['id']])
        self.assertEqual(self.runtime.get(runs[1]['id'])['dispatchState'], 'queued')
        self.assertEqual(self.runtime.get(runs[1]['id'])['status'], 'running')
        b = self.worker('b')
        self.assertEqual(self.pump([b], [runs[1]['id']])[0]['status'], 'completed')

    def test_task_submission_and_report_retry_do_not_duplicate_execution(self):
        a = self.worker('a'); a.tick()
        runs = self.create(agentIds=['a'])
        duplicate = self.create(agentIds=['a'])
        self.assertEqual(runs[0]['id'], duplicate[0]['id'])
        self.pump([a], [runs[0]['id']])
        delivery = a.pending.get(runs[0]['id'])
        snapshot = a.store.get(runs[0]['id'])
        ack = a.transport.request('runs/' + runs[0]['id'] + '/report', {'leaseToken': delivery['assignment']['leaseToken'], 'snapshot': snapshot})
        self.assertEqual(ack['ackRevision'], snapshot['revision'])
        self.assertEqual(len(a.store.runs), 1)

    def test_credentials_are_separate_and_agent_cannot_report_for_another_site(self):
        a, b = self.worker('a'), self.worker('b')
        a.tick(); b.tick()
        run = self.create(agentIds=['a'])[0]
        assignment = self.runtime.claim('a')
        status, _ = self.request('runs', token=self.settings.agents['a']['token'])
        self.assertEqual(status, 403)
        status, _ = self.request('agent/claim', {}, token=self.settings.token)
        self.assertEqual(status, 403)
        status, _ = self.request('agent/runs/' + run['id'] + '/report', {'leaseToken': assignment['leaseToken'], 'snapshot': {}},
                                token=self.settings.agents['b']['token'])
        self.assertEqual(status, 403)
        public = self.request('status')[1]
        self.assertNotIn('token', json.dumps(public))

    def test_center_and_worker_independently_enforce_target_scope(self):
        a = self.worker('a'); a.tick()
        with self.assertRaises(ValueError):
            self.create(mode='network', scope='192.168.51.0/24', approved=True)
        run = self.create(agentIds=['a'])[0]
        assignment = self.runtime.claim('a')
        assignment['executionRequest'].update(mode='tcp', scope='192.168.51.1/32')
        a._accept(assignment)
        a._control(assignment)
        rejected = a.store.get(run['id'])
        self.assertEqual(rejected['status'], 'failed')
        self.assertEqual(rejected['evidence'][0]['method'], 'agent-network-preflight')
        self.assertFalse(a.runtime.workers)

    def test_cancellation_waits_for_last_tool_evidence_and_other_site_continues(self):
        entered, release = threading.Event(), threading.Event()
        def collect(_):
            entered.set(); release.wait(2)
            return {'hostname': 'fixture', 'os': 'fixture', 'addresses': ['127.0.0.1'], 'notes': []}
        a, b = self.worker('a', collect), self.worker('b')
        a.tick(); b.tick()
        runs = self.create()
        try:
            a.tick(); self.assertTrue(entered.wait(1))
            self.runtime.command(runs[0]['id'], 'cancel')
            a.tick()
        finally:
            release.set()
        finished = self.pump([a, b], [run['id'] for run in runs])
        self.assertEqual(finished[0]['status'], 'cancelled')
        self.assertTrue(finished[0]['evidence'])
        self.assertEqual(finished[1]['status'], 'completed')

    def test_history_import_is_read_only_and_idempotent(self):
        spec = importlib.util.spec_from_file_location('legacy_import', Path(__file__).resolve().parents[1] / 'scripts/import_legacy.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        old = self.root / 'old'; old.mkdir()
        record = {'id': 'old-run', 'revision': 4, 'status': 'failed', 'request': {'scope': '127.0.0.1', 'mode': 'local'},
                  'evidence': [{'id': 'e1', 'record': {'fixture': True}}], 'operations': [], 'summary': '', 'error': 'old error'}
        path = old / 'old-run.json'; path.write_text(json.dumps(record), encoding='utf-8')
        original = path.read_bytes()
        self.assertEqual(module.import_runs(self.database, old, 'a', self.settings.agents['a']), 1)
        self.assertEqual(module.import_runs(self.database, old, 'a', self.settings.agents['a']), 0)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.runtime.get('old-run')['legacySnapshot'], record)

    def test_network_plan_is_created_at_center_and_executed_by_collector_only(self):
        calls = []
        class Tools:
            def capabilities(self):
                return []
            def execute(self, tool, request, target=None, ports=None):
                calls.append((tool, target))
                if tool == 'tcp_connect':
                    return {'available': True, 'target': target, 'status': 'completed', 'ports': [{'port': 443, 'status': 'open'}]}
                return {'available': False, 'status': 'skipped', 'reason': 'synthetic unavailable', 'hosts': []}
        a = self.worker('a'); a.runtime.network.tools = Tools(); a.tick()
        run = self.create(agentIds=['a'], mode='network', scope='192.168.50.20', ports=[443], approved=True)[0]
        finished = self.pump([a], [run['id']])[0]
        self.assertEqual(finished['plan']['source'], 'model')
        self.assertIn(('tcp_connect', '192.168.50.20'), calls)
        self.assertTrue(any(op['change'].get('node', {}).get('ip') == '192.168.50.20' for op in finished['operations']))
        self.assertTrue(finished['evidence'])

    def test_rejected_snapshot_cannot_delete_or_replace_previously_confirmed_evidence(self):
        a = self.worker('a'); a.tick()
        run = self.create(agentIds=['a'], analyze=False)[0]
        assignment = self.runtime.claim('a'); a._accept(assignment)
        snapshot = a.store.get(run['id'])
        snapshot['evidence'] = [{'id': 'e1', 'record': {'fixture': 'original'}}]
        snapshot['revision'] += 1
        self.runtime.report('a', run['id'], {'leaseToken': assignment['leaseToken'], 'snapshot': snapshot})
        snapshot['evidence'][0]['record']['fixture'] = 'overwritten'
        snapshot['revision'] += 1
        with self.assertRaises(ValueError):
            self.runtime.report('a', run['id'], {'leaseToken': assignment['leaseToken'], 'snapshot': snapshot})
        self.assertEqual(self.runtime.get(run['id'])['evidence'][0]['record']['fixture'], 'original')

    def test_center_restart_keeps_same_assignment_and_local_ack_loss_does_not_repeat_scan(self):
        a = self.worker('a'); a.tick()
        run = self.create(agentIds=['a'], analyze=False)[0]
        assignment = self.runtime.claim('a'); a._accept(assignment)
        restarted = Runtime(self.settings, self.database, Assistant())
        try:
            self.assertEqual(restarted.claim('a')['leaseToken'], assignment['leaseToken'])
            self.assertEqual(restarted.claim('b'), None)
        finally:
            restarted.close()
        self.pump([a], [run['id']])
        a.pending.update(run['id'], lambda value: value.update(status='stored'))
        a.tick()
        self.assertEqual(a.pending.get(run['id'])['status'], 'acknowledged')
        self.assertEqual(len(a.store.runs), 1)

    def test_different_sites_can_use_their_own_default_networks(self):
        self.settings.agents['b']['allowedScopes'] = ['10.20.30.0/24']
        a, b = self.worker('a'), self.worker('b')
        a.tick(); b.tick()
        self.database.change('agent', 'b', lambda value: value['network'].update(interfaces=[
            {'cidr': '10.20.30.0/24', 'defaultRoute': True, 'scanAllowed': True}]))
        runs = self.create(mode='network', approved=True, useAgentNetwork=True)
        self.assertEqual({run['request']['scope'] for run in runs}, {'192.168.50.0/24', '10.20.30.0/24'})
        self.assertEqual(runs[0]['selectedAgentIds'], ['a'])
        self.assertEqual(runs[1]['selectedAgentIds'], ['b'])

    def test_compact_setup_resolves_each_agent_ip_and_supplies_default_tool_parameters(self):
        a, b = self.worker('a'), self.worker('b')
        a.tick(); b.tick()
        for ident, address in [('a', '192.168.50.12'), ('b', '192.168.50.35')]:
            self.database.change('agent', ident, lambda value, address=address: value['network']['interfaces'][0].update(ip=address))
        runs = self.create(mode='network', approved=True, useAgentAddress=True)
        self.assertEqual({run['request']['scope'] for run in runs}, {'192.168.50.12/32', '192.168.50.35/32'})
        self.assertTrue(all(run['request']['ports'] == DEFAULT_TCP_PORTS and len(run['request']['udpPorts']) == 4 for run in runs))
        with self.assertRaisesRegex(ValueError, '不能同时选择'):
            self.create(mode='network', approved=True, useAgentNetwork=True, useAgentAddress=True)

    def test_agent_loop_observes_each_tool_result_before_next_decision_over_http(self):
        observed = []
        def decide(run, candidates, *_):
            observed.append((len(run['evidence']), [step['id'] for step in candidates]))
            return {'stepId': candidates[-1]['id'], 'reason': '依据已回传记录补齐检查覆盖。'}
        self.runtime.assistant.decide = decide
        class Tools:
            def capabilities(self):
                return []
            def execute(self, *args, **kwargs):
                return {'available': False, 'status': 'skipped', 'reason': 'synthetic unavailable', 'hosts': []}
        a = self.worker('a')
        describe = a.describe
        a.describe = lambda: {**describe(), 'agentLoopVersion': 2}
        a.runtime.network.tools = Tools()
        a.runtime.network.assistant.chooser = a._choose_step
        a.tick()
        run = self.create(agentIds=['a'], mode='network', scope='192.168.50.20', approved=True, analyze=False)[0]
        finished = self.pump([a], [run['id']])[0]
        self.assertNotEqual(finished['status'], 'failed', finished.get('error'))
        self.assertTrue(finished['agentLoop'])
        self.assertEqual(len(finished['agentState']['decisions']), len(finished['plan']['steps']))
        self.assertEqual(len(observed), len(finished['plan']['steps']))
        self.assertEqual(observed[0][0], 0)
        self.assertGreater(observed[-1][0], 0)
        self.assertTrue(all(item['source'] == 'model' for item in finished['agentState']['decisions']))
        self.assertTrue(any('AI 决策' in op['title'] for op in finished['operations']))
        self.assertEqual(self.runtime.agent.memory.recall({**finished, 'id': 'new-run'})[0]['id'], run['id'])

    def test_cancel_while_decision_is_pending_never_executes_the_selected_tool(self):
        entered, release = threading.Event(), threading.Event()
        tool_calls = []
        def decide(run, candidates, *_):
            entered.set()
            release.wait(3)
            return {'stepId': candidates[0]['id'], 'reason': 'synthetic delayed decision'}
        self.runtime.assistant.decide = decide
        class Tools:
            def capabilities(self):
                return []
            def execute(self, *args, **kwargs):
                tool_calls.append(args)
                return {'available': False, 'status': 'skipped', 'hosts': []}
        a = self.worker('a')
        describe = a.describe
        a.describe = lambda: {**describe(), 'agentLoopVersion': 2}
        a.runtime.network.tools = Tools()
        a.runtime.network.assistant.chooser = a._choose_step
        a.tick()
        run = self.create(agentIds=['a'], mode='network', scope='192.168.50.20', approved=True, analyze=False)[0]
        try:
            for _ in range(50):
                a.tick()
                if entered.wait(.02):
                    break
            self.assertTrue(entered.is_set())
            self.runtime.command(run['id'], 'cancel')
            a.tick()
        finally:
            release.set()
        finished = self.pump([a], [run['id']])[0]
        self.assertEqual(finished['status'], 'cancelled')
        self.assertEqual(tool_calls, [])

    def test_wifi_change_updates_reported_scopes_and_accepts_hotspot_without_enrollment_changes(self):
        a = self.worker('a'); a.tick()
        self.assertEqual(self.runtime.agents()[0]['allowedScopes'], ['192.168.50.0/24'])
        new_network = {'available': True, 'interfaces': [
            {'cidr': '10.236.194.0/24', 'ip': '10.236.194.90', 'defaultRoute': True, 'scanAllowed': True}]}
        self.runtime.register('a', {'protocolVersion': 1, 'network': new_network})
        self.assertEqual(self.runtime.agents()[0]['allowedScopes'], ['10.236.194.0/24'])
        # Even an old saved allowlist must not block the actual deployment network.
        self.assertEqual(self.settings.agents['a']['allowedScopes'], ['192.168.50.0/24'])
        a.read_network = lambda: new_network
        a.describe_cache['network'] = new_network
        run = self.create(agentIds=['a'], mode='tcp', scope='10.236.194.90', ports=[443], approved=True, analyze=False)[0]
        a.runtime.tcp = lambda target, ports, timeout: {'target': target, 'ports': [
            {'port': 443, 'status': 'closed'}]}
        finished = self.pump([a], [run['id']])[0]
        self.assertIn(finished['status'], ('completed', 'partial'))
        self.assertTrue(finished['evidence'])

    def test_stale_scope_returns_actionable_error_without_dispatching_any_site(self):
        a, b = self.worker('a'), self.worker('b'); a.tick(); b.tick()
        self.runtime.register('b', {'protocolVersion': 1, 'network': {'available': True, 'interfaces': [
            {'cidr': '10.236.194.0/24', 'defaultRoute': True}]}})
        status, response = self.request('runs', {'requestId': 'stale-range', 'mode': 'tcp',
            'agentIds': ['a', 'b'], 'scope': '192.168.50.20', 'approved': True})
        self.assertEqual(status, 400)
        self.assertEqual(response['code'], 'SCOPE_NOT_ON_AGENT_NETWORK')
        self.assertIn('10.236.194.0/24', response['error'])
        self.assertIn('刷新', response['error'])
        self.assertEqual(self.database.all('run'), [])

    def test_network_change_before_execution_reports_rejection_and_does_not_block_later_tasks(self):
        a = self.worker('a'); a.tick()
        first = self.create(agentIds=['a'], mode='tcp', scope='192.168.50.20', approved=True, analyze=False)[0]
        changed = {'available': True, 'interfaces': [{'cidr': '10.236.194.0/24', 'defaultRoute': True, 'scanAllowed': True}]}
        a.read_network = lambda: changed
        rejected = self.pump([a], [first['id']])[0]
        self.assertEqual(rejected['status'], 'failed')
        self.assertEqual(rejected['dispatchState'], 'finished')
        self.assertIn('Agent 当前网络', rejected['error'])
        self.assertFalse(a.runtime.workers)
        # A local task behind it can still run; the rejected network job does not loop forever.
        second = self.create(requestId='next-task', agentIds=['a'], analyze=False)[0]
        self.assertEqual(self.pump([a], [second['id']])[0]['status'], 'completed')

    def test_missing_interface_report_is_explicit_and_bad_ports_keep_the_validation_reason(self):
        status, response = self.request('runs', {'requestId': 'no-network', 'mode': 'tcp',
            'agentIds': ['a'], 'scope': '192.168.50.20', 'approved': True})
        self.assertEqual(status, 400)
        self.assertEqual(response['code'], 'NETWORK_UNAVAILABLE')
        self.assertIn('网卡', response['error'])
        status, response = self.request('runs', {'requestId': 'bad-ports', 'mode': 'local',
            'agentIds': ['a'], 'ports': [0]})
        self.assertEqual(status, 400)
        self.assertIn('有效端口', response['error'])

    def test_agent_identity_needs_no_saved_cidr_list_and_heartbeat_refreshes_network(self):
        a = self.worker('a'); a.tick()
        self.settings.agents['a'].pop('allowedScopes')
        changed = {'available': True, 'interfaces': [{'cidr': '10.236.194.0/24', 'defaultRoute': True, 'scanAllowed': True}]}
        a.read_network = lambda: changed
        a.network_checked_at = 0
        a.tick()
        self.assertEqual(self.runtime.agents()[0]['allowedScopes'], ['10.236.194.0/24'])
        run = self.create(agentIds=['a'], mode='network', useAgentNetwork=True, approved=True)[0]
        self.assertEqual(run['request']['scope'], '10.236.194.0/24')

    def test_failed_network_retry_keeps_lease_evidence_and_completed_tool_cursors(self):
        calls = []
        class Tools:
            def capabilities(self):
                return []
            def execute(self, tool, request, target=None, ports=None):
                calls.append((tool, target))
                return {'available': False, 'status': 'skipped', 'reason': 'fixture unavailable', 'hosts': []}
        a = self.worker('a'); a.runtime.network.tools = Tools(); a.tick()
        execute = a.runtime.network.execute
        interrupted = []
        def execute_then_interrupt(ident):
            result = execute(ident)
            if not interrupted:
                interrupted.append(True)
                raise RuntimeError('synthetic interruption after persisted atomic results')
            return result
        a.runtime.network.execute = execute_then_interrupt
        run = self.create(agentIds=['a'], mode='network', scope='192.168.50.20', ports=[443], approved=True, analyze=False)[0]
        failed = self.pump([a], [run['id']])[0]
        self.assertEqual(failed['status'], 'failed')
        self.assertTrue(client_snapshot(failed)['retryable'])
        original = a.store.get(run['id'])
        original_calls = list(calls)
        self.assertTrue(original['evidence'])
        # A missing terminal ACK must not prevent a requested retry.
        a.pending.update(run['id'], lambda value: value.update(status='stored'))
        resumed = self.runtime.command(run['id'], 'resume')
        self.assertEqual(resumed['leaseToken'], failed['leaseToken'])
        finished = self.pump([a], [run['id']])[0]
        self.assertIn(finished['status'], ('completed', 'partial'))
        saved = a.store.get(run['id'])
        self.assertEqual(calls, original_calls, 'completed tool units must not execute again')
        self.assertEqual(saved['evidence'][:len(original['evidence'])], original['evidence'])
        self.assertEqual(saved['operations'][:len(original['operations'])], original['operations'])
        self.assertEqual(len(saved['failureHistory']), 1)
        self.assertFalse(client_snapshot(finished)['retryable'])

    def test_cancel_during_model_planning_cannot_requeue_finished_task(self):
        entered, release = threading.Event(), threading.Event()
        a = self.worker('a'); a.tick()
        class WaitingAssistant(Assistant):
            def plan(self, *_):
                entered.set(); release.wait(3)
                return default_plan()
        self.runtime.assistant = WaitingAssistant()
        run = self.create(agentIds=['a'], mode='network', scope='192.168.50.20', approved=True)[0]
        try:
            self.assertTrue(entered.wait(1))
            self.runtime.command(run['id'], 'cancel')
        finally:
            release.set()
        for _ in range(100):
            finished = self.runtime.get(run['id'])
            if not finished['planning']:
                break
            time.sleep(.01)
        self.assertEqual(finished['status'], 'cancelled')
        self.assertEqual(finished['phase'], 'finished')
        self.assertIsNone(self.runtime.claim('a'))

    def test_diagnostic_job_runs_on_worker_and_is_interpreted_at_center(self):
        a = self.worker('a'); a.tick()
        run = self.create(agentIds=['a'], mode='diagnostic', commandId='host_identity')[0]
        with patch('tracegrid.worker.collector.execute_command', return_value={
            'name': 'fixture-host', 'status': 'completed', 'output': 'fixture OS', 'commandId': 'host_identity'}) as execute:
            result = self.pump([a], [run['id']])[0]
        execute.assert_called_once_with('host_identity')
        self.assertEqual(result['evidence'][0]['record']['output'], 'fixture OS')
        self.assertEqual(result['status'], 'completed')


if __name__ == '__main__':
    unittest.main()
