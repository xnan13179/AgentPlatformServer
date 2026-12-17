"""Model calls schedule remote work; the server never executes host diagnostics locally."""
import uuid
from ..domain.chat_scope import execution_scope
from ..domain.chat_scope import CURRENT_LAN
from ..domain.scope import DEFAULT_TCP_PORTS, DEFAULT_UDP_PORTS
from ..domain.snapshots import client_snapshot


class ChatActions:
    def __init__(self, runtime, ident, question):
        self.runtime, self.ident, self.question = runtime, ident, question
        self.allow_execution = False
        self.analysis_profile = None
        self.started_ids, self.cache = [], {}

    def snapshot(self):
        run = client_snapshot(self.runtime.get(self.ident))
        run['relatedTasks'] = [client_snapshot(value) for value in self.runtime.db.all('run') if value.get('parentRunId') == self.ident]
        return run

    def call(self, name, args):
        run = self.runtime.get(self.ident)
        selected = run['selectedAgentIds']
        agents = [agent for agent in self.runtime.agents() if agent['id'] in selected]
        if name == 'list_execution_tools' and args == {}:
            return {'agents': agents, 'note': '本机指所选采集 Agent 部署主机，所有工具均在该 Agent 执行，控制中心不扫描。'}
        if not self.allow_execution:
            return {'error': '用户未要求执行采集或检查，未启动任务'}
        if name == 'execute_diagnostic_command' and set(args) == {'command_id'}:
            mode, command_id = 'diagnostic', args['command_id']
            scope, extended = '127.0.0.1', False
        elif name == 'start_security_task' and set(args) == {'mode', 'scope', 'requirement', 'extended'}:
            mode, command_id = args['mode'], None
            if mode not in ('network', 'local') or type(args['extended']) is not bool:
                raise ValueError('检查类型无效')
            per_agent_network = mode == 'network' and args['scope'] is None and bool(CURRENT_LAN.search(self.question))
            scopes = {execution_scope(run, self.question, args['scope'], mode, lambda agent=agent: agent['network']) for agent in agents}
            if len(scopes) != 1 and not per_agent_network:
                raise ValueError('所选采集点网段不同，请明确使用各地点当前网段或分别指定范围')
            scope, extended = sorted(scopes)[0], args['extended']
        else:
            return {'error': '工具或参数不在允许范围内'}
        per_agent_network = mode == 'network' and args.get('scope') is None and bool(CURRENT_LAN.search(self.question))
        key = (mode, scope, command_id, extended)
        if key in self.cache:
            return self.cache[key]
        if self.started_ids:
            return {'error': '本轮已发起任务，请等待结果后继续'}
        previous = run['request']
        inherit = previous['mode'] in ('network', 'tcp')
        raw = {'requestId': str(uuid.uuid4()), 'mode': mode, 'scope': scope, 'agentIds': selected,
               'commandId': command_id, 'approved': True, 'analyze': True, 'extended': extended,
               'useAgentNetwork': per_agent_network,
               'ports': previous['ports'] if inherit else DEFAULT_TCP_PORTS,
               'udpPorts': previous.get('udpPorts', []) if inherit else DEFAULT_UDP_PORTS,
               'reverseDns': previous.get('reverseDns', True) if inherit else True,
               'timeout': previous['timeout'], 'note': self.question[:1000]}
        if self.analysis_profile:
            raw['analysisProfile'] = self.analysis_profile
        children = self.runtime.create(raw)
        for child in children:
            self.runtime.update(child['id'], lambda value: value.update(parentRunId=self.ident))
            self.started_ids.append(child['id'])
        result = {'tasks': [{'runId': child['id'], 'agentId': child['agentId'], 'siteName': child['siteName'], 'scope': child['request']['scope']} for child in children],
                  'message': '任务已入队，等待对应采集 Agent 领取。不是已执行或检查通过。'}
        self.cache[key] = result
        return result
