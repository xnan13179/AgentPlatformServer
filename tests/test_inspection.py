"""Synthetic control-center records and a counting model. No collector or external requests."""
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from tracegrid_server.config import Settings
from tracegrid_server.storage.database import Database
from tracegrid_server.transport.http import make_server


def task(ident, day, status='completed', site='school', timeout=1):
    when = f'2026-12-{day:02}T12:00:00+00:00'
    return {'id': ident, 'agentId': 'one', 'siteId': site, 'networkId': 'lab', 'status': status,
            'request': {'scope': '192.0.2.0/24', 'mode': 'network', 'timeout': timeout},
            'operations': [
                {'completedAt': when, 'change': {'node': {'id': 'agent-observer', 'ip': 'Agent'}}},
                {'completedAt': when, 'change': {'node': {'id': 'host', 'ip': '192.0.2.10', 'name': 'private'}}},
                {'completedAt': when, 'change': {'patch': {'id': 'host', 'mac': '02:00:00:00:00:10'}},
                 'assessment': {'nodeId': 'host', 'checks': [{'status': 'review', 'findings': [
                     {'issueKey': 'config', 'evidence': 'private'}]}]}},
                {'completedAt': when, 'change': {'node': {'id': 'candidate', 'ip': '192.0.2.11',
                                                         'observationState': 'candidate'}}}]}


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.temp.name) / 'control.db')
        self.model = Mock()
        self.model.respond.return_value = [{'type': 'message', 'content': [{'type': 'output_text', 'text': '汇总结果'}]}]
        self.settings = Settings(token='test-client-' * 4, port=0)
        runtime = SimpleNamespace(db=self.db, get=lambda ident: self.db.get('run', ident),
                                  settings=self.settings, assistant=SimpleNamespace(model=self.model))
        self.server = make_server(self.settings, runtime)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.db.put('run', {**task('current', 12), 'agentState': {'decisions': [{'source': 'model'}, {'source': 'baseline'}]}})
        self.body = {'comparison': 'full', 'metrics': {'addresses': 1, 'issues': 1, 'open': 1, 'urgent': 1}}

    def tearDown(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        self.db.close()
        self.temp.cleanup()

    def request(self, route='current/review-summary', body=None, token=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=4)
        conn.request('GET' if body is None else 'POST', '/v1/runs/' + route, None if body is None else json.dumps(body),
                     {'Authorization': 'Bearer ' + (token or self.settings.token)})
        response = conn.getresponse()
        data = json.loads(response.read())
        conn.close()
        return response.status, data

    def test_only_earlier_same_scope_observations_and_never_raw_evidence(self):
        for record in [task('later', 13), task('other', 10, site='other'), task('partial', 11, 'partial', timeout=2),
                       task('complete', 9), task('paused', 10, 'paused'), task('same-time', 12)]:
            self.db.put('run', record)
        self.assertEqual(self.request('current/review-history', token='bad')[0], 403)
        code, value = self.request('current/review-history')
        self.assertEqual(code, 200)
        self.assertNotIn('private', str(value))
        self.assertEqual(value['modelDecisions'], 1)
        self.assertEqual([r['id'] for r in value['records']], ['partial', 'complete'])
        first, last = value['records']
        self.assertTrue(first['partial'] and first['different'])
        self.assertFalse(last['different'])
        self.assertEqual(first['devices'], [{'ip': '192.0.2.10', 'mac': '02:00:00:00:00:10',
                                             'conflict': False, 'facts': [{'issueKey': 'config'}]}])
        self.model.respond.assert_not_called()

    def test_revision_poll_does_not_read_evidence_and_updates_after_writes(self):
        self.db.put('run', {**task('current', 12), 'revision': 19})
        self.assertEqual(self.request('current/revision'), (200, {'revision': 19}))
        self.db.change('run', 'current', lambda run: run.update(revision=20))
        self.assertEqual(self.request('current/revision'), (200, {'revision': 20}))
        self.assertEqual(self.request('unknown/revision')[0], 404)
        self.assertEqual(self.request('current/revision', token='bad')[0], 403)

    def test_one_tool_free_request_with_numbers_only_and_reuse(self):
        self.assertEqual(self.request(body=self.body), (200, {'text': '汇总结果', 'cached': False}))
        self.assertEqual(self.request(body=self.body)[1]['cached'], True)
        self.assertEqual(self.model.respond.call_count, 1)
        inputs, tools = self.model.respond.call_args.args
        self.assertEqual(tools, [])
        self.assertNotIn('192.0.2', str(inputs))
        self.assertNotIn('private', str(inputs))
        self.assertEqual(json.loads(inputs[1]['content'])['本次响应地址'], 1)
        self.assertEqual(self.model.respond.call_args.kwargs['max_output_tokens'], 1200)

    def test_one_set_of_metrics_distinct_readers_cached_per_profile_same_auto_budget(self):
        self.body['metrics']['affected'] = 1
        first = {**self.body, 'analysisProfile': {'audience': 'manager', 'detail': 'brief'}, 'automatic': True}
        second = {**self.body, 'analysisProfile': {'audience': 'office', 'detail': 'detailed'}}
        self.assertEqual(self.request(body=first)[0], 200)
        self.assertEqual(self.request(body={**second, 'automatic': True})[0], 400)
        self.assertEqual(self.request(body=second)[1]['cached'], False)
        self.assertEqual(self.request(body=first)[1]['cached'], True)
        self.assertEqual(self.request(body=second)[1]['cached'], True)
        self.assertEqual(self.model.respond.call_count, 2)
        a, b = (call.args[0] for call in self.model.respond.call_args_list)
        self.assertEqual(a[1], b[1])
        self.assertEqual(json.loads(a[1]['content'])['有待跟进问题的设备数'], 1)
        self.assertIn('拍板', a[0]['content'])
        self.assertIn('直接转发', b[0]['content'])
        for profile in [[], {'audience': 'admin', 'detail': 'brief'}, {'detail': 'brief'},
                        {**first['analysisProfile'], 'prompt': 'untrusted'}]:
            self.assertEqual(self.request(body={**self.body, 'analysisProfile': profile})[0], 400)
        self.assertEqual(self.model.respond.call_count, 2)

    def test_automatic_budget_per_site_network_and_manual_override(self):
        self.db.put('run', task('other', 13))
        auto = {**self.body, 'automatic': True}
        self.assertEqual(self.request(body=auto)[0], 200)
        self.assertEqual(self.request(body=auto)[1]['cached'], True)
        self.assertEqual(self.request('other/review-summary', auto)[0], 400)
        self.assertEqual(self.request('other/review-summary', self.body)[0], 200)
        self.assertEqual(self.model.respond.call_count, 2)

    def test_bad_metrics_unfinished_or_absent_changes_never_call_model(self):
        for bad in [{'name': 'private'}, {'open': True}, {'open': -1}, {'open': '42'}]:
            self.assertEqual(self.request(body={**self.body, 'metrics': {**self.body['metrics'], **bad}})[0], 400)
        self.assertEqual(self.request(body={**self.body, 'automatic': True,
                                           'metrics': {**self.body['metrics'], 'urgent': 0}})[0], 400)
        self.db.put('run', task('current', 12, 'partial'))
        self.assertEqual(self.request(body={**self.body, 'metrics': {**self.body['metrics'], 'missing': 1}})[0], 400)
        self.db.put('run', task('current', 12, 'running'))
        self.assertEqual(self.request(body=self.body)[0], 400)
        self.model.respond.assert_not_called()


class ArrivalTests(unittest.TestCase):
    def test_heartbeat_events_survive_an_empty_update_and_center_restart(self):
        from datetime import datetime, timezone
        from tracegrid_server.application.runtime import Runtime
        policy = {'siteId': 'site', 'networkId': 'school', 'name': '校区'}
        scope = '192.168.1.0/24'
        settings = Settings(token='test-client-' * 4, agents={'a': policy})
        device = {'ip': '192.168.1.110', 'cidr': scope, 'method': 'icmp_echo', 'arrival': True,
                  'observedAt': datetime.now(timezone.utc).isoformat(timespec='milliseconds')}
        active = {**policy, 'scopes': [scope], 'devices': [device]}
        report = {'protocolVersion': 1, 'network': {'available': True, 'interfaces': [{'cidr': scope}],
                  'neighborWatch': {'available': True, 'active': active}}}
        with tempfile.TemporaryDirectory() as folder:
            db = Database(Path(folder) / 'test.db')
            try:
                runtime = Runtime(settings, db, Mock())
                runtime.register('a', report)
                active['devices'] = []
                runtime.register('a', report)
                runtime.close()
                runtime = Runtime(settings, db, Mock())
                self.assertEqual(runtime.agents()[0]['recentArrivals'], [device])
                policy['networkId'] = 'other'
                self.assertNotIn('recentArrivals', runtime.agents()[0])
                runtime.close()
            finally:
                db.close()

    def test_retains_replaced_device_without_raw_heartbeat_or_scope_leakage(self):
        from datetime import datetime, timedelta, timezone
        from tracegrid_server.domain.arrival_history import retained_arrivals
        now = datetime.now(timezone.utc)
        binding = {'siteId': 'school', 'networkId': 'office'}
        cidr = '192.168.30.0/24'
        event = {'ip': '192.168.30.7', 'mac': '02:00:00:00:00:01', 'method': 'neighbor',
                 'observedAt': now.isoformat(timespec='milliseconds'), 'cidr': cidr, 'arrival': True}
        active = {**binding, 'scopes': [cidr], 'devices': [{**event, 'raw': 'private'},
                  {**event, 'ip': '192.168.40.8'}, {**event, 'arrival': False},
                  {**event, 'observedAt': (now - timedelta(days=8)).isoformat()}]}
        agent = {**binding, 'id': 'a', 'network': {'available': True, 'interfaces': [{'cidr': cidr}],
                 'neighborWatch': {'active': active}}}
        saved = retained_arrivals(agent, None, now)
        self.assertEqual(saved, [event])
        previous = {**agent, 'recentArrivals': saved}
        self.assertEqual(retained_arrivals(agent, previous, now), saved)
        active['devices'] = []
        self.assertEqual(retained_arrivals(agent, previous, now), saved)
        self.assertEqual(retained_arrivals(agent, previous, now + timedelta(days=8)), [])
        for k in ('id', 'siteId', 'networkId'):
            self.assertEqual(retained_arrivals({**agent, k: 'other'}, previous, now), [])
        active['devices'] = [{**event, 'mac': '02:00:00:00:00:02', 'observedAt': (now+timedelta(seconds=1)).isoformat()}]
        self.assertEqual(len(retained_arrivals(agent, previous, now)), 2)
        self.assertEqual(retained_arrivals({**agent, 'networkId': 'other'}, previous, now), [])
