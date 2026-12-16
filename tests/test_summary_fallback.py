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

    def test_persistent_tool_calls_fall_back_to_record_digest(self):
        # 前 4 轮可调工具，第 5 轮与兜底轮仍然只返回工具调用：应给出记录摘要而不是整条任务卡死。
        model = FakeModel([call()] * 4 + [call(), call()])
        assistant = EvidenceAssistant(model)
        run = {'status': 'running', 'operations': [], 'evidence': [],
               'request': {'mode': 'network', 'scope': '10.0.0.1/32'},
               'assets': [{'id': 'a1', 'name': 'host'}],
               'findings': [{'severity': 'high', 'title': 'REDIS 服务接受默认口令', 'asset': 'host'}]}
        answer = assistant.answer(run, '总结', history=[])
        self.assertIn('按记录汇总', answer)
        self.assertIn('REDIS 服务接受默认口令', answer)
        self.assertIn('不是模型分析', answer)

    def test_batched_calls_are_truncated_not_fatal(self):
        many = [{'type': 'function_call', 'call_id': 'c%d' % i, 'name': 'get_task_evidence', 'arguments': '{}'}
                for i in range(6)]
        model = FakeModel([many, text('结论：按记录汇总。')])
        assistant = EvidenceAssistant(model)
        run = {'status': 'running', 'operations': [], 'evidence': [],
               'request': {'mode': 'network', 'scope': '10.0.0.1/32'}}
        answer = assistant.answer(run, '总结', history=[])
        self.assertIn('结论', answer)

    def test_empty_fallback_answer_returns_record_digest(self):
        model = FakeModel([call()] * 4 + [call(), []])
        assistant = EvidenceAssistant(model)
        answer = assistant.answer({'status': 'running', 'operations': [], 'evidence': [],
                                   'request': {'mode': 'network', 'scope': '10.0.0.1/32'}}, '总结')
        self.assertIn('按记录汇总', answer)


if __name__ == '__main__':
    unittest.main()
