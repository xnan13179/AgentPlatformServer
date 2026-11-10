"""Decision, memory and recovery tests use synthetic observations, never live tools/models."""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from tracegrid_server.agent.engine import AgentEngine
from tracegrid_server.agent.policy import eligible_steps
from tracegrid_server.domain.network.plan import default_plan, validate_plan
from tracegrid_server.model.decision import choose_next
from tracegrid_server.model.responses import ModelError
from tracegrid_server.storage.database import Database


def task():
    plan = default_plan()
    for step in plan['steps']:
        step['dependsOn'] = [] if step['tool'] != 'neighbor_refresh' else [next(s['id'] for s in plan['steps'] if s['tool'] == 'tcp_connect')]
    return {'id': 'fixture-run', 'agentId': 'a', 'siteId': 'office', 'networkId': 'lan',
            'status': 'running', 'request': {'scope': '192.168.50.20/32', 'mode': 'network', 'note': '发现资源并检查证书'},
            'plan': validate_plan(plan), 'evidence': [], 'operations': [], 'stepResults': {}}


class AgentEngineTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.folder.name) / 'test.db')

    def tearDown(self):
        self.db.close()
        self.folder.cleanup()

    def test_model_observes_new_results_and_selects_a_ready_tool_with_durable_replay(self):
        calls = []
        def decide(run, candidates, capabilities, memory, skills):
            calls.append(copy.deepcopy(run))
            return {'stepId': candidates[-1]['id'], 'reason': '先核对本轮工具覆盖，再补充资源响应。'}
        engine = AgentEngine(self.db, SimpleNamespace(decide=decide))
        run = task()
        first = engine.choose(run, [])
        self.assertEqual(first['source'], 'model')
        self.assertNotEqual(first['stepId'], run['plan']['steps'][0]['id'])
        self.assertEqual(engine.choose(run, []), first)
        restarted = AgentEngine(self.db, SimpleNamespace(decide=decide))
        self.assertEqual(restarted.choose(run, []), first)
        self.assertEqual(len(calls), 1, 'same checkpoint must reuse its persisted decision')
        run['stepResults'][first['stepId']] = {'status': 'skipped'}
        run['evidence'].append({'id': 'fixture-e1', 'method': first['tool'], 'record': {'status': 'skipped'}})
        second = restarted.choose(run, [])
        self.assertNotEqual(second['stepId'], first['stepId'])
        self.assertNotEqual(second['checkpoint'], first['checkpoint'])
        self.assertEqual(calls[1]['evidence'][0]['id'], 'fixture-e1')

    def test_model_cannot_inject_commands_or_choose_a_blocked_service_check(self):
        run = task()
        blocked = next(step for step in run['plan']['steps'] if step['tool'] == 'tls_certificate')
        for response in ({'stepId': blocked['id'], 'reason': '先检查 TLS'},
                         {'stepId': run['plan']['steps'][0]['id'], 'reason': '执行', 'command': 'unregistered'}):
            engine = AgentEngine(self.db, SimpleNamespace(decide=lambda *args: response))
            run['id'] += '-next'
            with self.assertRaises(ModelError):
                engine.choose(run, [])
            self.assertEqual(self.db.all('decision'), [], 'invalid model selection must never authorize a fallback tool')

    def test_history_is_partitioned_by_agent_site_network_and_scope_and_is_not_current_evidence(self):
        run = task()
        engine = AgentEngine(self.db, None)
        for key, value in [('agentId', 'b'), ('siteId', 'lab'), ('networkId', 'other')]:
            old = copy.deepcopy(run)
            old.update(id=key, status='partial', **{key: value})
            engine.memory.remember(old)
        old = copy.deepcopy(run)
        old.update(id='other-scope', status='completed')
        old['request']['scope'] = '10.0.0.1/32'
        engine.memory.remember(old)
        old = copy.deepcopy(run)
        old.update(id='same-site', status='partial', aiSummary='must not become memory facts')
        old['evidence'] = [{'id': 'old', 'record': {'secret': 'must-not-copy'}}]
        engine.memory.remember(old)
        recalled = engine.memory.recall(run)
        self.assertEqual([entry['id'] for entry in recalled], ['same-site'])
        self.assertNotIn('must-not-copy', json.dumps(recalled))
        self.assertNotIn('aiSummary', recalled[0])
        self.assertIn('不是当前网络事实', recalled[0]['note'])
        self.assertEqual(run['evidence'], [])

    def test_skipped_and_partial_steps_release_dependencies_and_both_ends_enforce_same_policy(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'AgentPlatformAgent'))
        from tracegrid.domain.network.actions import eligible_steps as worker_eligible
        run = task()
        for step in run['plan']['steps']:
            self.assertEqual(eligible_steps(run['plan'], run['stepResults']), worker_eligible(run['plan'], run['stepResults']))
            run['stepResults'][step['id']] = {'status': 'skipped' if len(run['stepResults']) % 2 else 'partial'}
        self.assertEqual(AgentEngine(self.db, None).choose(run, []), {'done': True})

    def test_discovery_cannot_depend_on_a_service_check_and_deadlock_execution(self):
        plan = default_plan()
        tcp = next(step['id'] for step in plan['steps'] if step['tool'] == 'tcp_connect')
        http = next(step['id'] for step in plan['steps'] if step['tool'] == 'http_headers')
        plan['steps'].insert(-1, {'id': 'late-zmap', 'tool': 'zmap_discovery', 'dependsOn': [http], 'reason': 'invalid phase dependency'})
        with self.assertRaisesRegex(ValueError, '资源发现不能依赖'):
            validate_plan(plan)

    def test_decision_model_receives_evidence_skills_and_a_constrained_action_schema(self):
        received = []
        def respond(inputs, tools, **_extra):
            received.append((inputs, tools))
            return [{'type': 'function_call', 'name': 'choose_next_action',
                     'arguments': json.dumps({'stepId': tools[0]['parameters']['properties']['stepId']['enum'][0], 'reason': '补充响应观测'})}]
        run = task()
        result = choose_next(SimpleNamespace(respond=respond), run, eligible_steps(run['plan'], {}), [], [], [{'id': 'network-discovery'}])
        context = json.loads(received[0][0][-1]['content'])
        self.assertEqual(context['goal'], run['request']['note'])
        self.assertEqual(context['task']['evidence'], [])
        self.assertEqual(context['skills'][0]['id'], 'network-discovery')
        self.assertIn(result['stepId'], received[0][1][0]['parameters']['properties']['stepId']['enum'])

    def test_output_limit_continues_the_next_planned_step(self):
        from tracegrid_server.domain.network.plan import SPECS
        run = task()
        for step in run['plan']['steps']:
            if SPECS[step['tool']][0] == '资源发现':
                run['stepResults'][step['id']] = {'status': 'partial'}
        self.db.put('run', run)
        def fail(*_args, **_kwargs):
            raise ModelError('模型输出达到长度上限，尚未生成完整结论。', code='output_limit')
        result = AgentEngine(self.db, SimpleNamespace(plan_checks=fail, decide=fail)).choose(run, [])
        self.assertEqual(result['source'], 'baseline')
        self.assertEqual(result['tool'], 'nmap_services')
        self.assertIn('已排好的计划', result['reason'])

    def test_invalid_replan_still_runs_the_remaining_review(self):
        import os
        run = task()
        for step in run['plan']['steps']:
            if step['tool'] != 'exposure_review':
                run['stepResults'][step['id']] = {'status': 'partial'}
        self.db.put('run', run)
        def reject(*_args, **_kwargs):
            raise ValueError('体检计划格式无效')
        os.environ['TRACEGRID_BASELINE_WITHOUT_MODEL'] = '1'
        try:
            result = AgentEngine(self.db, SimpleNamespace(plan_checks=reject, decide=reject)).choose(run, [])
        finally:
            os.environ.pop('TRACEGRID_BASELINE_WITHOUT_MODEL', None)
        self.assertEqual(result['source'], 'baseline')
        self.assertEqual(result['tool'], 'exposure_review')


if __name__ == '__main__':
    unittest.main()
