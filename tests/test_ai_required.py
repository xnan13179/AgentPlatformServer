"""No provider, no scan. Recovery and adaptive plans use fake model/collector IO."""
import copy
import json
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
import test_control_center as fixtures
from test_agent_engine import task
from tracegrid_server.agent.engine import AgentEngine
from tracegrid_server.domain.network.plan import SPECS
from tracegrid_server.domain.discovery_report import discovery_report
from tracegrid_server.model.assistant import EvidenceAssistant
from tracegrid_server.model.responses import ResponsesModel
from tracegrid_server.application.model_settings import update_model, public_model, test_model


class RequiredModelTests(unittest.TestCase):
    setUp = fixtures.CenterTests.setUp
    tearDown = fixtures.CenterTests.tearDown
    worker = fixtures.CenterTests.worker
    create = fixtures.CenterTests.create
    pump = fixtures.CenterTests.pump

    def wait_paused(self, worker, ident):
        for _ in range(100):
            worker.tick()
            run = self.runtime.get(ident)
            if run['status'] == 'paused':
                return run
            time.sleep(.01)
        self.fail('missing model must pause the task')

    def test_missing_key_cannot_dispatch_network_or_host_tools(self):
        worker = self.worker('a'); worker.tick()
        model = ResponsesModel(self.settings)
        model.opener = Mock()
        self.runtime.assistant = EvidenceAssistant(model)
        for index, mode in enumerate(('network', 'local')):
            run = self.create(requestId='missing-' + str(index), agentIds=['a'], mode=mode,
                              scope='192.168.50.20' if mode == 'network' else '127.0.0.1', approved=True)[0]
            paused = self.wait_paused(worker, run['id'])
            self.assertEqual(paused['agentState']['blockedAt'], 'planning')
            self.assertEqual(paused['evidence'], [])
            self.assertIsNone(self.runtime.claim('a'))
        model.opener.open.assert_not_called()
        self.assertFalse(worker.runtime.workers)

    def test_invalid_decision_pauses_and_resume_keeps_completed_evidence(self):
        worker = self.worker('a'); calls = []
        worker.runtime.network.tools = SimpleNamespace(capabilities=lambda: [], execute=lambda *args:
            calls.append(args[0]) or {'available': False, 'status': 'skipped', 'hosts': [], 'reason': 'synthetic'})
        worker.tick()
        decisions = []
        def decide(run, candidates, *_):
            decisions.append(len(run['evidence']))
            if run['evidence']:
                raise OSError('synthetic provider outage')
            return {'stepId': candidates[0]['id'], 'reason': 'synthetic first action'}
        self.runtime.assistant.decide = decide
        run = self.create(agentIds=['a'], mode='network', scope='192.168.50.20', approved=True, analyze=False)[0]
        paused = self.wait_paused(worker, run['id'])
        self.assertEqual(len(calls), 1)
        original = copy.deepcopy(paused['evidence'])
        for _ in range(3): worker.tick()
        self.assertEqual(len(calls), 1, 'paused model must not auto-advance tools')
        self.runtime.assistant = fixtures.Assistant()
        self.runtime.command(run['id'], 'resume')
        result = self.pump([worker], [run['id']])[0]
        self.assertEqual(result['evidence'][:len(original)], original)
        self.assertEqual(calls.count(calls[0]), 1)
        self.assertTrue(all(item['source'] == 'model' for item in result['agentState']['decisions']))

    def test_final_model_analysis_failure_waits_and_retries_without_rescanning(self):
        worker = self.worker('a'); worker.tick()
        self.runtime.assistant.answer = Mock(side_effect=OSError('synthetic provider outage'))
        run = self.create(agentIds=['a'])[0]
        paused = self.wait_paused(worker, run['id'])
        self.assertEqual(paused['agentState']['blockedAt'], 'analysis')
        original = paused['evidence']
        self.runtime.assistant.answer = Mock(return_value='依据本轮证据的模型分析')
        self.runtime.command(run['id'], 'resume')
        result = self.pump([worker], [run['id']])[0]
        self.assertEqual(result['evidence'], original)
        self.assertIn('模型分析', result['aiSummary'])

    def test_ui_settings_apply_now_persist_and_never_echo_key(self):
        self.runtime.settings = replace(self.settings, port=8766)
        model = ResponsesModel(self.settings)
        self.runtime.assistant = EvidenceAssistant(model)
        draft = {'baseUrl': 'https://relay.example/v1', 'model': 'fixture-model', 'reasoning': 'high', 'apiKey': 'fixture-provider-key'}
        with self.assertRaisesRegex(ValueError, '先检查'):
            update_model(self.runtime, draft)
        responses = [[{'type': 'function_call', 'name': 'verify_connection', 'call_id': 'fixture-call', 'arguments': '{"ok":true}'}],
                     [{'type': 'message', 'content': [{'type': 'output_text', 'text': '连接成功'}]}]]
        with patch.object(ResponsesModel, 'respond', side_effect=responses):
            proof = test_model(self.runtime, draft)
        self.assertEqual(model.settings, self.settings, 'testing a draft must not replace active model settings')
        with self.assertRaisesRegex(ValueError, '先检查'):
            update_model(self.runtime, {**draft, 'model': 'changed-after-test', 'validationToken': proof['validationToken']})
        response = update_model(self.runtime, {**draft, 'validationToken': proof['validationToken']})
        self.assertNotIn('fixture-provider-key', json.dumps(response))
        self.assertEqual(model.settings.base_url, 'https://relay.example/v1')
        self.assertEqual(model.settings.api_key, 'fixture-provider-key')
        self.assertTrue(json.loads(self.settings.config_file.read_text(encoding='utf-8'))['model']['managedInUi'])
        update_model(self.runtime, {'clearApiKey': True})
        self.assertFalse(public_model(self.runtime.settings)['configured'])
        from tracegrid_server.config import Settings
        with patch.dict('os.environ', {'TRACEGRID_SERVER_CONFIG': str(self.settings.config_file), 'OPENAI_API_KEY': 'stale-environment-key'}):
            self.assertEqual(Settings.load().api_key, '', 'UI clearing must survive restart even with a stale environment key')
        with self.assertRaises(ValueError):
            update_model(self.runtime, {'baseUrl': 'https://user:private@relay.example/v1'})

    def test_discovery_report_separates_candidates_observer_and_real_responses(self):
        run = {'request': {'scope': '10.0.0.0/24'}, 'evidence': [], 'operations': [
            {'change': {'node': {'id': ident, 'type': kind, 'observationState': state}}}
            for ident, kind, state in [('agent-observer', '采集器', 'responded'), ('a', '主机', 'responded'), ('b', '主机', 'candidate')]]}
        report = discovery_report(run)
        self.assertEqual((report['responded'], report['candidates']), (1, 1))
        self.assertEqual(report['verification']['pending'], 1)

    def test_completed_report_keeps_review_outcomes_and_historical_missing_records_distinct(self):
        run = {'status': 'completed', 'request': {'scope': '10.0.0.0/24'}, 'evidence': [], 'operations': [
            {'change': {'node': {'id': str(index), 'type': '主机', 'observationState': 'candidate',
                                **({'verification': {'state': state}} if state else {})}}}
            for index, state in enumerate(('no_response', 'limited', None))]}
        report = discovery_report(run)
        self.assertEqual(report['verification'], {'no_response': 1, 'limited': 1, 'not_checked': 1, 'pending': 0})
        self.assertEqual(report['candidates'], 3)
        self.assertEqual(report['responded'], 0)
        self.assertNotIn('verification', run['operations'][-1]['change']['node'], 'reporting must not modify legacy evidence')


class AdaptivePlanTests(unittest.TestCase):
    def test_new_service_evidence_replans_remaining_checks_without_replacing_completed_work(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from tracegrid_server.storage.database import Database
        with TemporaryDirectory() as folder:
            db = Database(Path(folder) / 'test.db')
            try:
                run = task()
                for step in run['plan']['steps']:
                    if SPECS[step['tool']][0] == '资源发现': run['stepResults'][step['id']] = {'status': 'completed'}
                db.put('run', run)
                def plan_checks(current, _):
                    tool = 'nmap_smb_audit' if current['evidence'] else 'nmap_services'
                    return {'summary': 'synthetic adaptive planning', 'steps': [
                        {'id': 'step-' + tool, 'tool': tool, 'dependsOn': [], 'reason': '依据最新服务观测'}]}
                assistant = SimpleNamespace(plan_checks=plan_checks, decide=lambda current, candidates, *_:
                    {'stepId': candidates[0]['id'], 'reason': '选择适用工具'})
                engine = AgentEngine(db, assistant)
                capabilities = [{'id': tool, 'available': True} for tool in ('nmap_services', 'nmap_smb_audit')]
                first = engine.choose(run, capabilities)
                original_step = next(step for step in first['plan']['steps'] if step['id'] == first['stepId'])
                def observe(value):
                    value['stepResults'][first['stepId']] = {'status': 'completed'}
                    value['evidence'].append({'id': 'e-smb', 'method': 'nmap_services', 'record': {'service': 'microsoft-ds'}})
                db.change('run', run['id'], observe)
                second = engine.choose(run, capabilities)  # Even a stale caller must see fresh persisted observations.
                self.assertEqual(second['tool'], 'nmap_smb_audit')
                self.assertIn(original_step, second['plan']['steps'])
                self.assertEqual(db.get('run', run['id'])['evidence'][0]['id'], 'e-smb')
            finally:
                db.close()

    def test_actual_discovery_evidence_changes_the_ai_selected_check(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from tracegrid_server.storage.database import Database
        for port, check in ((22, 'ssh_banner'), (443, 'tls_certificate')):
            with self.subTest(port=port), TemporaryDirectory() as folder:
                db = Database(Path(folder) / 'test.db')
                run = task(); run['revision'] = 1
                for step in run['plan']['steps']:
                    if SPECS[step['tool']][0] == '资源发现': run['stepResults'][step['id']] = {'status': 'completed'}
                run['evidence'] = [{'id': 'e1', 'method': 'tcp_connect', 'record': {'target': '192.168.50.20', 'ports': [{'port': port, 'status': 'open'}]}}]
                db.put('run', run)
                observations = []
                def plan_checks(current, _):
                    observations.append(copy.deepcopy(current['evidence']))
                    selected = 'ssh_banner' if current['evidence'][0]['record']['ports'][0]['port'] == 22 else 'tls_certificate'
                    return {'summary': '根据实际服务安排专项检查', 'steps': [{'id': 'check1', 'tool': selected, 'dependsOn': [], 'reason': '已观察对应端口响应'}]}
                assistant = SimpleNamespace(plan_checks=plan_checks, decide=lambda current, candidates, *_:
                    {'stepId': candidates[0]['id'], 'reason': '基于已回传证据选择适用检查'})
                result = AgentEngine(db, assistant).choose(run, [{'id': check, 'available': True}])
                self.assertEqual(result['tool'], check)
                self.assertEqual(observations[0], run['evidence'])
                self.assertTrue(db.get('run', run['id'])['inspectionPlanned'])
                db.close()


if __name__ == '__main__': unittest.main()
