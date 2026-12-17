"""No network: final-analysis retries preserve evidence and never enqueue a collector."""
import copy
import io
import json
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from tracegrid_server.application.runtime import Runtime
from tracegrid_server.config import Settings
from tracegrid_server.model.errors import ModelError
from tracegrid_server.model.responses import ResponsesModel
from tracegrid_server.storage.database import Database


class AnalysisRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.folder.name) / 'fixture.db')
        self.assistant = SimpleNamespace(answer=Mock())
        self.runtime = Runtime(Settings(token='fixture'), self.db, self.assistant)
        self.run = {'id': 'fixture', 'revision': 1, 'status': 'running', 'phase': 'analysis', 'dispatchState': 'finished',
                    'desiredStatus': 'running', 'commandVersion': 0, 'collectionStatus': 'partial',
                    'request': {'scope': '192.0.2.0/24', 'mode': 'network'}, 'summary': '采集已完成',
                    'operations': [], 'evidence': [{'id': 'e1', 'method': 'tcp_connect', 'record': {}}]}
        self.db.put('run', self.run)

    def tearDown(self):
        self.runtime.close(); self.db.close(); self.folder.cleanup()

    def test_final_reading_changes_focus_without_changing_evidence(self):
        from tracegrid_server.model.assistant import EvidenceAssistant
        model = Mock()
        model.respond.return_value = [{'type': 'message', 'content': [{'type': 'output_text', 'text': '结论'}]}]
        self.runtime.assistant = EvidenceAssistant(model)
        for i, (role, keyword) in enumerate([('manager', '拍板'), ('operations', '如何判断完成'),
                                            ('security', '排除误报'), ('office', '直接转发')]):
            ident = 'reading' + str(i)
            self.db.put('run', {**self.run, 'id': ident, 'analysisProfile': {'audience': role, 'detail': 'brief'}})
            self.runtime._analyze(ident)
            output = self.runtime.get(ident)
            self.assertEqual(output['aiSummary'], '结论')
            self.assertEqual(output['evidence'], self.run['evidence'])
            self.assertIn(keyword, model.respond.call_args.args[0][0]['content'])
        self.assertEqual(model.respond.call_count, 4)
        self.assertEqual(len({call.args[0][2]['content'] for call in model.respond.call_args_list}), 1)

    def test_transient_failure_retries_only_summary_and_preserves_collection(self):
        self.assistant.answer.side_effect = [ModelError('private provider details', code='timeout', retryable=True), '证据分析完成']
        with patch('tracegrid_server.application.model_analysis.sleep'):
            self.runtime._analyze('fixture')
        run = self.runtime.get('fixture')
        self.assertEqual(self.assistant.answer.call_count, 2)
        self.assertEqual(run['status'], 'partial')
        self.assertEqual(run['dispatchState'], 'finished')
        self.assertEqual(run['evidence'], self.run['evidence'])
        self.assertEqual(run['analysisFailures'][0]['code'], 'timeout')
        self.assertNotIn('private', json.dumps(run))
        self.assertEqual(run['error'], '')
        self.assertEqual(len(run['operations']), 1)

    def test_retries_are_bounded_and_http_failure_remains_visible(self):
        self.assistant.answer.side_effect = ModelError('private response', code='http', status_code=503, retryable=True)
        with patch('tracegrid_server.application.model_analysis.sleep'):
            self.runtime._analyze('fixture')
        run = self.runtime.get('fixture')
        self.assertEqual(self.assistant.answer.call_count, 3)
        self.assertEqual(run['status'], 'paused')
        self.assertEqual(run['agentState']['lastError']['httpStatus'], 503)
        self.assertIn('503', run['error'])
        self.assertNotIn('private', json.dumps(run))
        self.assertEqual(run['evidence'], self.run['evidence'])

    def test_invalid_credentials_and_processing_errors_do_not_loop(self):
        for error in (ModelError('private key', code='http', status_code=401), ValueError('private record')):
            self.db.put('run', self.run)
            self.assistant.answer.reset_mock(side_effect=True)
            self.assistant.answer.side_effect = error
            self.runtime._analyze('fixture')
            run = self.runtime.get('fixture')
            self.assertEqual(self.assistant.answer.call_count, 1)
            self.assertEqual(run['status'], 'paused')
            self.assertNotIn('private', json.dumps(run))

    def test_cancel_during_retry_stops_future_requests(self):
        self.assistant.answer.side_effect = ModelError('timeout', code='timeout', retryable=True)
        with patch('tracegrid_server.application.model_analysis.sleep', side_effect=lambda _: self.runtime.command('fixture', 'cancel')):
            self.runtime._analyze('fixture')
        run = self.runtime.get('fixture')
        self.assertEqual(run['status'], 'cancelled')
        self.assertEqual(self.assistant.answer.call_count, 1)
        self.assertEqual(run['evidence'], self.run['evidence'])

    def test_parallel_resume_cannot_duplicate_summary(self):
        entered, release = threading.Event(), threading.Event()
        def answer(*_):
            entered.set(); release.wait(3); return '依据证据总结'
        self.assistant.answer.side_effect = answer
        thread = threading.Thread(target=self.runtime._analyze, args=('fixture',))
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            self.runtime._analyze('fixture')
        finally:
            release.set(); thread.join(3)
        self.assertEqual(self.assistant.answer.call_count, 1)
        self.assertEqual(len(self.runtime.get('fixture')['operations']), 1)

    def test_transport_classifies_retryable_failure_without_exposing_response(self):
        model = ResponsesModel(Settings(token='fixture', api_key='fixture-key'))
        for code, retryable in ((401, False), (429, True), (503, True)):
            model.opener = Mock()
            model.opener.open.side_effect = urllib.error.HTTPError('https://fixture.invalid', code, 'private', {}, io.BytesIO(b'private'))
            with self.assertRaises(ModelError) as caught:
                model.respond([], [])
            self.assertEqual(caught.exception.retryable, retryable)
            self.assertEqual(caught.exception.status_code, code)


if __name__ == '__main__': unittest.main()
