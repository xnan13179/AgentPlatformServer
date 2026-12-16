"""The forced summary turn must not fail the task when the model still tries a tool."""
import unittest

from tracegrid_server.model import assistant as assistant_module
from tracegrid_server.model.assistant import EvidenceAssistant


class FakeModel:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def respond(self, inputs, tools):
        self.calls.append((len(inputs), [item['name'] for item in tools]))
        return self.replies.pop(0)


def text(value):
    return [{'type': 'message', 'content': [{'type': 'output_text', 'text': value}]}]


def call(name='get_task_evidence'):
    return [{'type': 'function_call', 'call_id': 'c1', 'name': name, 'arguments': '{}'}]


class SummaryFallbackTests(unittest.TestCase):
    def test_tool_call_on_final_turn_falls_back_to_text(self):
        model = FakeModel([call(), call(), call(), call(), call(), text('结论：高风险管理项 4 条。')])
        assistant = EvidenceAssistant(model)
        run = {'status': 'running', 'operations': [], 'evidence': [],
               'request': {'mode': 'network', 'scope': '10.0.0.1/32'}}
        answer = assistant.answer(run, '总结', history=[])
        self.assertIn('结论', answer)
        # 最后一次请求必须是不带工具的纯文字请求。
        self.assertEqual(model.calls[-1][1], [])

    def test_still_failing_when_no_text_is_returned(self):
        model = FakeModel([call()] * 6 + [[]])
        assistant = EvidenceAssistant(model)
        with self.assertRaises(Exception):
            assistant.answer({'status': 'running', 'operations': [], 'evidence': [],
                              'request': {'mode': 'network', 'scope': '10.0.0.1/32'}}, '总结')


if __name__ == '__main__':
    unittest.main()
