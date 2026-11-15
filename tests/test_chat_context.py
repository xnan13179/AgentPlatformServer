import copy
import json
import unittest
from tracegrid_server.model.chat_context import chat_snapshot, encode_view, find_assets
from tracegrid_server.model.assistant import EvidenceAssistant


class ContextTests(unittest.TestCase):
    def fixture(self):
        return {'request': {'scope': '192.0.2.0/24'}, 'status': 'partial',
                'evidence': [{'id': 'e-' + str(i), 'method': 'local_inventory',
                              'record': {'target': '192.0.2.1', 'largeOutput': 'x' * 20000}} for i in range(100)],
                'operations': [{'id': 'op-' + str(i), 'output': 'x' * 20000,
                                'change': {'node': {'id': 'node-' + str(i), 'ip': '192.0.2.' + str(i), 'type': '主机',
                                                    'observationState': 'responded' if i < 200 else 'candidate'}}} for i in range(250)]}

    def test_large_context_is_valid_bounded_json_with_exact_counts_and_unchanged_storage(self):
        run = self.fixture(); original = copy.deepcopy(run)
        encoded = encode_view(chat_snapshot(run))
        self.assertLessEqual(len(encoded), 24000)
        data = json.loads(encoded)
        self.assertEqual(data['assetCounts'], {'responded': 200, 'candidate': 50})
        self.assertEqual(data['evidenceCount'], 100)
        self.assertEqual(run, original)
        candidates = find_assets(run, '', 'candidate', 32)
        self.assertEqual(candidates['total'], 50)
        self.assertEqual(candidates['assets'][-1]['id'], 'node-249')
        self.assertIsNone(candidates['nextCursor'])

    def test_tool_loop_can_lookup_last_asset_and_evidence_without_truncated_json(self):
        run = self.fixture()
        class Model:
            def __init__(self): self.calls = []
            def respond(self, inputs, _):
                self.calls.append(copy.deepcopy(inputs))
                if len(self.calls) == 1:
                    return [{'type': 'function_call', 'name': name, 'call_id': name, 'arguments': json.dumps(args)}
                            for name, args in [('get_asset_details', {'asset_id': 'node-249'}), ('get_evidence_record', {'evidence_id': 'e-99'})]]
                return [{'type': 'message', 'content': [{'type': 'output_text', 'text': '该条目仍是线索，未响应不能据此确认设备不存在。'}]}]
        model = Model()
        text = EvidenceAssistant(model).answer(run, '最后一个地址为什么还未确认？')
        self.assertIn('线索', text)
        results = [json.loads(item['output']) for item in model.calls[-1] if item.get('type') == 'function_call_output']
        self.assertEqual(results[0]['assets'][0]['observationState'], 'candidate')
        self.assertEqual(results[1]['id'], 'e-99')
        self.assertLess(len(json.dumps(model.calls[0], ensure_ascii=False)), 32000)

    def test_readonly_evidence_loop_reserves_a_final_summary_instead_of_failing_at_four_rounds(self):
        class Model:
            def __init__(self): self.tools = []
            def respond(self, inputs, tools):
                self.tools.append(tools)
                if len(self.tools) <= 4:
                    return [{'type': 'function_call', 'name': 'get_task_evidence', 'call_id': 'call-' + str(len(self.tools)), 'arguments': '{}'}]
                self.final_inputs = copy.deepcopy(inputs)
                return [{'type': 'message', 'content': [{'type': 'output_text', 'text': '依据已有证据，部分地址只有缓存记录。'}]}]
        model = Model()
        answer = EvidenceAssistant(model).answer(self.fixture(), '总结此次检查')
        self.assertIn('缓存', answer)
        self.assertEqual(len(model.tools), 5)
        self.assertEqual(model.tools[-1], [])
        self.assertEqual(sum(item.get('type') == 'function_call_output' for item in model.final_inputs), 4)
