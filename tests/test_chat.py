import json
import unittest
from unittest.mock import Mock
import test_control_center as fixtures
from tracegrid_server.model.assistant import EvidenceAssistant


def call(name, args):
    return [{'type': 'function_call', 'name': name, 'call_id': name, 'arguments': json.dumps(args)}]


class Model:
    def __init__(self, *outputs):
        self.outputs = list(outputs)
    def respond(self, *_):
        tools = _[1] if len(_) > 1 else []
        if tools and tools[0]['name'] == 'submit_host_plan':
            return call('submit_host_plan', fixtures.Assistant().plan({'mode': 'local'}, []))
        return self.outputs.pop(0)


class ChatTests(unittest.TestCase):
    setUp = fixtures.CenterTests.setUp
    tearDown = fixtures.CenterTests.tearDown
    worker = fixtures.CenterTests.worker
    create = fixtures.CenterTests.create
    pump = fixtures.CenterTests.pump

    def test_reader_profile_reaches_only_the_reply_and_can_change_between_turns(self):
        profile = {'audience': 'office', 'detail': 'brief'}
        run = self.create(mode='chat', analysisProfile=profile)[0]
        self.assertEqual(run['analysisProfile'], profile)
        for key in ('request', 'executionRequest'):
            self.assertNotIn('analysisProfile', run[key])
        with self.assertRaises(ValueError):
            self.create(mode='chat', analysisProfile={'audience': 'manager', 'detail': 'brief'})
        with self.assertRaises(ValueError):
            self.runtime.chat_turn(run['id'], '说明情况', profile={'audience': 'bad'})
        route = call('classify_security_request', {'intent': 'evidence_analysis', 'actionRequested': False})
        model = Mock()
        reply = [{'type': 'message', 'content': [{'type': 'output_text', 'text': '解读示例'}]}]
        model.respond.side_effect = [route, reply, route, reply]
        self.runtime.assistant = EvidenceAssistant(model)
        self.runtime.chat_turn(run['id'], '说明情况')
        other = {'audience': 'security', 'detail': 'detailed'}
        result = self.runtime.chat_turn(run['id'], '再讲依据', profile=other)
        prompts = [c.args[0] for c in model.respond.call_args_list]
        self.assertIn('直接转发', prompts[1][0]['content'])
        self.assertNotIn('analysisProfile', str(prompts[2]))
        self.assertIn('排除误报', prompts[3][0]['content'])
        self.assertNotIn('直接转发', prompts[3][0]['content'])
        self.assertEqual(result['startedRuns'], [])
        self.assertEqual(result['run']['analysisProfile'], profile)
        self.assertEqual(result['run']['conversation'][-1]['analysisProfile'], other)

    def test_center_chat_dispatches_to_both_selected_sites_without_running_tools_on_server(self):
        a, b = self.worker('a'), self.worker('b'); a.tick(); b.tick()
        run = self.create(mode='chat')[0]
        model = Model(
            call('classify_security_request', {'intent': 'host_health', 'actionRequested': True}),
            call('start_security_task', {'mode': 'local', 'scope': None, 'requirement': '体检两个采集点', 'extended': False}),
            [{'type': 'message', 'content': [{'type': 'output_text', 'text': '两地体检任务已入队，等待采集。'}]}])
        self.runtime.assistant = EvidenceAssistant(model)
        result = self.runtime.chat_turn(run['id'], '对所选两个地点进行本机体检')
        self.assertEqual(len(result['startedRuns']), 2)
        self.assertEqual({value['agentId'] for value in result['startedRuns']}, {'a', 'b'})
        self.assertTrue(all(not value['evidence'] and value['parentRunId'] == run['id'] for value in result['startedRuns']))
        self.runtime.assistant = fixtures.Assistant()
        self.assertTrue(all(value['status'] == 'completed' for value in self.pump([a, b], [value['id'] for value in result['startedRuns']])))

    def test_diagnostic_chat_creates_remote_job_and_unrelated_question_refuses(self):
        a = self.worker('a'); a.tick()
        run = self.create(mode='chat', agentIds=['a'])[0]
        self.runtime.assistant = EvidenceAssistant(Model(
            call('classify_security_request', {'intent': 'unrelated', 'actionRequested': False})))
        result = self.runtime.chat_turn(run['id'], '写个旅游攻略')
        self.assertEqual(result['startedRuns'], [])
        self.assertIn('只处理', result['text'])
        self.runtime.assistant = EvidenceAssistant(Model(
            call('classify_security_request', {'intent': 'host_health', 'actionRequested': True}),
            call('execute_diagnostic_command', {'command_id': 'host_identity'}),
            [{'type': 'message', 'content': [{'type': 'output_text', 'text': '采集点主机信息诊断已入队。'}]}]))
        result = self.runtime.chat_turn(run['id'], '执行命令读取采集点主机信息')
        child = result['startedRuns'][0]
        self.assertEqual(child['request']['mode'], 'diagnostic')
        self.assertEqual(child['evidence'], [])


if __name__ == '__main__':
    unittest.main()
