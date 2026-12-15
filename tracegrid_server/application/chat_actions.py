"""Model calls schedule remote work; the server never executes host diagnostics locally."""
import uuid
import ipaddress
from ..domain.chat_scope import execution_scope
from ..domain.chat_scope import CURRENT_LAN
from ..domain.scope import DEFAULT_TCP_PORTS, DEFAULT_UDP_PORTS
from ..domain.snapshots import client_snapshot
from ..domain.run_state import retryable


class ChatActions:
    def __init__(self, runtime, ident, question):
        self.runtime, self.ident, self.question = runtime, ident, question
        self.allow_execution = False
        self.started_ids, self.cache = [], {}
        self.changed = False

    def snapshot(self):
        run = client_snapshot(self.runtime.get(self.ident))
        run['relatedTasks'] = [client_snapshot(value) for value in self.runtime.db.all('run') if value.get('parentRunId') == self.ident]
        return run

    def call(self, name, args):
        run = self.runtime.get(self.ident)
        selected = run['selectedAgentIds']
        agents = [agent for agent in self.runtime.agents() if agent['id'] in selected]
        if name == 'get_current_task_status' and args == {}:
            return {'task': {key: run.get(key) for key in ('id', 'status', 'desiredStatus', 'phase', 'dispatchState',
                         'error', 'summary', 'agentState', 'interaction', 'progress', 'processed', 'total')}
                         | {'retryable': retryable(run)},
                    'scope': run['request']['scope'], 'agents': agents,
                    'note': '控制中心当前保存状态；desiredStatus 是已发送指令，采集端实际状态见 status。'}
        if name == 'request_user_input' and set(args) == {'question', 'options'}:
            if not self.allow_execution:
                return {'error': '当前只查询或解释现有记录，未暂停执行任务；请基于现有证据回答，或直接说明需要补充的信息。'}
            if (not isinstance(args['question'], str) or not 1 <= len(args['question'].strip()) <= 1000
                    or not isinstance(args['options'], list) or len(args['options']) > 6
                    or any(not isinstance(item, str) or not 1 <= len(item) <= 200 for item in args['options'])):
                raise ValueError('提问格式无效')
            key = ('ask', args['question'].strip(), tuple(args['options']))
            if key not in self.cache:
                checkpoint = str(uuid.uuid4())
                self.runtime._ask_user(self.ident, {'checkpoint': checkpoint,
                    'question': args['question'].strip(), 'options': args['options'], 'reason': '需要用户补充信息'})
                pending = self.runtime.get(self.ident).get('interaction', {})
                if pending.get('id') != checkpoint:
                    return {'error': '任务状态已变化，问题未保存，请重新读取当前状态。'}
                self.changed = True
                self.cache[key] = {'waitingForUser': True, 'interactionId': checkpoint,
                                   'question': pending['question'], 'options': pending['options']}
            return self.cache[key]
        if name == 'list_execution_tools' and args == {}:
            return {'agents': agents, 'note': '本机指所选采集 Agent 部署主机，所有工具均在该 Agent 执行，控制中心不扫描。'}
        if not self.allow_execution:
            return {'error': '用户未要求执行或调整任务，未更改状态或启动检查'}
        if name == 'answer_current_question' and set(args) == {'answer'}:
            if not isinstance(args['answer'], str) or not 1 <= len(args['answer'].strip()) <= 4000:
                raise ValueError('补充答案无效')
            key = ('answer', args['answer'].strip())
            if key not in self.cache:
                interaction = run.get('interaction')
                if not interaction or interaction.get('answer'):
                    return {'error': '当前没有待回答的问题；调整要求请使用 update_current_task。'}
                updated = self.runtime.input(self.ident, interaction['id'], args['answer'].strip(), continue_chat=False)
                self.changed = True
                self.cache[key] = {'accepted': True, 'interactionId': interaction['id'],
                    'runId': updated['id'], 'status': updated['status'], 'desiredStatus': updated['desiredStatus'],
                    'message': '答案已保存，任务将沿已有证据和进度继续。'}
            return self.cache[key]
        if name == 'control_current_task' and set(args) == {'action'}:
            if args['action'] not in ('resume', 'pause', 'cancel'):
                raise ValueError('任务控制指令无效')
            key = ('control', args['action'])
            if key not in self.cache:
                updated = self.runtime.command(self.ident, args['action'])
                self.changed = True
                self.cache[key] = {'accepted': True, 'action': args['action'],
                    'runId': updated['id'], 'status': updated['status'], 'desiredStatus': updated['desiredStatus'],
                    'phase': updated.get('phase'), 'commandVersion': updated.get('commandVersion'),
                    'message': '控制指令已保存；保留已有证据。运行中的原子检查会先保存结果，再响应暂停或取消。'}
            return self.cache[key]
        if name == 'update_current_task' and set(args) == {'requirement', 'resume'}:
            if (not isinstance(args['requirement'], str) or not 1 <= len(args['requirement'].strip()) <= 1000
                    or type(args['resume']) is not bool):
                raise ValueError('任务调整要求无效')
            key = ('steer', args['requirement'].strip(), args['resume'])
            if key not in self.cache:
                # Keep the actual user instruction as the source of changes and scope authorization.
                updated = self.runtime.steer(self.ident, self.question, args['resume'])
                self.changed = True
                self.cache[key] = {'accepted': True, 'runId': updated['id'], 'status': updated['status'],
                    'desiredStatus': updated['desiredStatus'], 'phase': updated.get('phase'),
                    'instruction': self.question, 'scope': updated['request']['scope'],
                    'steeringVersion': updated.get('steeringVersion', 0),
                    'message': '新要求已保存，未完成的决策会重新读取；当前原子检查完成并保存结果后按新要求继续。'}
            return self.cache[key]
        if name == 'execute_diagnostic_command' and set(args) == {'command_id'}:
            mode, command_id = 'diagnostic', args['command_id']
            scope, extended = '127.0.0.1', False
        elif name == 'start_security_task' and set(args) in (
                {'mode', 'scope', 'requirement', 'extended'},
                {'mode', 'scope', 'requirement', 'extended', 'external', 'depth'}):
            mode, command_id = args['mode'], None
            if mode not in ('network', 'local') or type(args['extended']) is not bool:
                raise ValueError('检查类型无效')
            if args.get('external'):
                if mode != 'network' or not isinstance(args['scope'], str):
                    raise ValueError('请指定要检查的域名或 IP')
                scope = args['scope'].strip()
                previous = run['request']
                if scope not in self.question and scope not in (previous.get('hostname'), previous.get('scope')):
                    raise ValueError('请先由用户明确输入外网目标')
                extended = args['extended']
            else:
                per_agent_network = mode == 'network' and args['scope'] is None and bool(CURRENT_LAN.search(self.question))
                scopes = {execution_scope(run, self.question, args['scope'], mode, lambda agent=agent: agent['network']) for agent in agents}
                if len(scopes) != 1 and not per_agent_network:
                    raise ValueError('所选采集点网段不同，请明确使用各地点当前网段或分别指定范围')
                scope, extended = sorted(scopes)[0], args['extended']
        else:
            return {'error': '工具或参数不在允许范围内'}
        per_agent_network = mode == 'network' and args.get('scope') is None and bool(CURRENT_LAN.search(self.question))
        task_key = (mode, scope, command_id, extended)
        if task_key in self.cache:
            return self.cache[task_key]
        if self.started_ids:
            return {'error': '本轮已发起任务，请等待结果后继续'}
        previous = run['request']
        try:
            same_scope = ipaddress.ip_network(scope, strict=False) == ipaddress.ip_network(previous['scope'])
        except ValueError:
            same_scope = scope == previous.get('hostname')
        if (run.get('agentLoopVersion', 0) >= 3 and run['status'] in ('running', 'paused')
                and mode == previous['mode'] and same_scope
                and bool(args.get('external')) == bool(previous.get('external'))):
            updated = self.runtime.steer(self.ident, self.question, True)
            self.changed = True
            result = {'accepted': True, 'runId': updated['id'], 'status': updated['status'],
                      'desiredStatus': updated['desiredStatus'], 'scope': updated['request']['scope'],
                      'message': '已调整并继续当前任务，保留已有证据；没有重复发起相同范围的扫描。'}
            self.cache[task_key] = result
            return result
        inherit = previous['mode'] in ('network', 'tcp')
        raw = {'requestId': str(uuid.uuid4()), 'mode': mode, 'scope': scope, 'agentIds': selected,
               'commandId': command_id, 'approved': True, 'analyze': True, 'extended': extended,
               'useAgentNetwork': per_agent_network,
               'ports': previous['ports'] if inherit else DEFAULT_TCP_PORTS,
               'udpPorts': previous.get('udpPorts', []) if inherit else DEFAULT_UDP_PORTS,
               'reverseDns': previous.get('reverseDns', True) if inherit else True,
               'timeout': previous['timeout'], 'note': self.question[:1000]}
        for key in ('external', 'depth'):
            if key in args:
                raw[key] = args[key]
        children = self.runtime.create(raw)
        for child in children:
            self.runtime.update(child['id'], lambda value: value.update(parentRunId=self.ident))
            self.started_ids.append(child['id'])
        self.changed = True
        result = {'tasks': [{'runId': child['id'], 'agentId': child['agentId'], 'siteName': child['siteName'], 'scope': child['request']['scope']} for child in children],
                  'message': '任务已入队，等待对应采集 Agent 领取。不是已执行或检查通过。'}
        self.cache[task_key] = result
        return result
