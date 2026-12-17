"""Control plane only: no scanners, local host collectors or privileged subprocesses."""
import copy
import os
import secrets
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from ..domain.arrival_history import retained_arrivals
from ..domain.agents import allowed, identifier, online
from ..domain.scope import validate_request
from ..domain.network.plan import default_plan, validate_plan
from ..model.responses import ModelError
from ..model.analysis_profile import analysis_profile
from ..domain.host_plan import validate_host_plan
from ..domain.snapshots import accept_snapshot, client_snapshot
from ..domain.run_state import retryable
from ..domain.network.scopes import interface_scopes
from ..domain.errors import RequestError
from ..domain.presentation import agent_name, agent_location
from ..agent.engine import AgentEngine
from .operations import now, operation
from .model_analysis import analyze_run
from ..model.errors import failure_detail

TERMINAL = {'completed', 'partial', 'failed', 'cancelled'}


def task_request(raw):
    try:
        return validate_request(raw)
    except ValueError as error:
        raise RequestError(str(error)) from None


class Runtime:
    def __init__(self, settings, database, assistant):
        self.settings, self.db, self.assistant = settings, database, assistant
        self.lock = threading.RLock()
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix='control-center')
        self.chat_locks = {}
        self.active_analysis = set()
        self.agent = AgentEngine(database, assistant)
        # Work interrupted by a center restart is recoverable from durable snapshots.
        for run in self.db.all('run'):
            if run.get('planning'):
                self.pool.submit(self._prepare, run['id'])
            elif run.get('phase') == 'analysis' and run['status'] == 'running':
                self.pool.submit(self._analyze, run['id'])

    def agents(self):
        result = []
        registered = {value['id']: value for value in self.db.all('agent')}
        for ident, policy in self.settings.agents.items():
            if not policy.get('enabled', True):
                continue
            agent = registered.get(ident, {'id': ident, 'lastSeen': None, 'network': {'available': False, 'interfaces': []}, 'networkTools': []})
            if any(agent.get(k) != policy[k] for k in ('siteId', 'networkId')):
                agent.pop('recentArrivals', None)
            result.append({**agent, 'siteId': policy['siteId'], 'networkId': policy['networkId'], 'name': agent_name(agent.get('network')),
                           'allowedScopes': interface_scopes(agent.get('network')), 'scopeSource': 'agent-interfaces',
                           'online': bool(agent['lastSeen'] and online(agent))})
        return result

    def register(self, ident, body):
        if body.get('protocolVersion') != 1:
            raise ValueError('采集协议版本不兼容')
        policy = self.settings.agents[ident]
        network = body.get('network', {})
        tools = body.get('networkTools', [])
        host_tools = body.get('hostTools', [])
        if not isinstance(network, dict) or not isinstance(network.get('interfaces', []), list) or not isinstance(tools, list) or not isinstance(host_tools, list):
            raise ValueError('Agent 能力格式无效')
        agent = {'id': ident, 'name': policy['name'], 'siteId': policy['siteId'], 'networkId': policy['networkId'],
                 'lastSeen': now(), 'network': network, 'networkTools': tools, 'hostTools': host_tools,
                 'execution': body.get('execution', {}), 'version': str(body.get('version', ''))[:40],
                 'agentLoopVersion': body.get('agentLoopVersion') if body.get('agentLoopVersion') in (1, 2) else 0}
        with self.lock:
            try:
                previous = self.db.get('agent', ident)
            except KeyError:
                previous = None
            agent['recentArrivals'] = retained_arrivals(agent, previous)
            self.db.put('agent', agent)
        return {'agentId': ident, 'siteId': policy['siteId'], 'networkId': policy['networkId'], 'heartbeatSeconds': 5}

    def _agent(self, ident):
        return next((agent for agent in self.agents() if agent['id'] == ident), None)

    def get(self, ident):
        return self.db.get('run', ident)

    def update(self, ident, change):
        def mutate(value):
            change(value)
            value['revision'] += 1
        return self.db.change('run', ident, mutate)

    @staticmethod
    def current_scope(agent):
        interfaces = [item for item in agent.get('network', {}).get('interfaces', [])
                      if item.get('defaultRoute') and item.get('scanAllowed')]
        networks = {item['cidr'] for item in interfaces}
        if len(networks) != 1:
            raise RequestError('采集点没有唯一可检查的默认网段，请刷新连接或明确选择网段')
        return networks.pop()

    def create(self, raw):
        if not isinstance(raw, dict):
            raise RequestError('任务请求必须为对象')
        profile = analysis_profile(raw.get('analysisProfile'))
        requested = raw.get('agentIds') or ([raw['agentId']] if raw.get('agentId') else [])
        if (not isinstance(requested, list) or not 1 <= len(requested) <= 64
                or any(not isinstance(ident, str) for ident in requested) or len(set(requested)) != len(requested)):
            raise RequestError('请选择一个或多个采集 Agent')
        agents = [self._agent(identifier(ident)) for ident in requested]
        if any(agent is None for agent in agents):
            raise RequestError('所选采集 Agent 不存在或已禁用')
        mode = raw.get('mode', 'local')
        if mode == 'tcp':
            # The legacy fixed TCP endpoint must not bypass the intelligent planner.
            raw = {**raw, 'mode': 'network'}
            mode = 'network'
        per_agent_network = raw.get('useAgentNetwork', False)
        per_agent_address = raw.get('useAgentAddress', False)
        if type(per_agent_address) is not bool or per_agent_address and (mode != 'network' or per_agent_network):
            raise RequestError('默认 IP 选项仅适用于网络发现，且不能同时选择整个网段')
        if type(per_agent_network) is not bool or per_agent_network and mode != 'network':
            raise RequestError('各站点网段选项仅适用于网络发现')
        scopes = {agent['id']: self.current_scope(agent) for agent in agents} if per_agent_network else {}
        if per_agent_address:
            scopes = {agent['id']: agent_location(agent.get('network'))['address'] for agent in agents}
            if any(not scope for scope in scopes.values()):
                raise RequestError('采集 Agent 尚未上报默认 IP，请检查连接')
        normalized_raw = {**raw, 'scope': scopes[agents[0]['id']]} if scopes else raw
        command_id = raw.get('commandId')
        if mode == 'diagnostic':
            if command_id not in ('host_identity', 'network_interfaces', 'routing_table', 'listening_ports', 'firewall_status'):
                raise ValueError('诊断命令未注册')
            request = {**task_request({**raw, 'mode': 'local', 'scope': '127.0.0.1'}), 'mode': mode, 'commandId': command_id}
        else:
            request = task_request(normalized_raw)
        if mode in ('local', 'diagnostic') and request['scope'] != '127.0.0.1/32':
            raise ValueError('本机配置体检只能检查采集 Agent 部署主机')
        if mode in ('network', 'tcp'):
            for agent in agents:
                target = scopes.get(agent['id'], request['scope'])
                if not agent['allowedScopes']:
                    raise RequestError(f"采集点 {agent['name']} 尚未上报可检查的网卡，请启动 Agent 后刷新连接。", 'NETWORK_UNAVAILABLE')
                if not allowed(agent, target):
                    current = '、'.join(agent['allowedScopes'])
                    raise RequestError(f"目标 {target} 不在采集点 {agent['name']} 当前网络中（{current}）。请刷新连接并选择当前网段。", 'SCOPE_NOT_ON_AGENT_NETWORK')
        site_requests = {agent['id']: task_request({**normalized_raw, 'scope': scopes[agent['id']]})
                         for agent in agents} if scopes else {}
        with self.lock:
            previous = [run for run in self.db.all('run') if run.get('submissionId') == request['requestId']]
            signature = {'request': request, 'agentIds': sorted(requested), 'scopes': scopes}
            if profile:
                signature['analysisProfile'] = profile
            if previous:
                if any(run['submission'] != signature for run in previous):
                    raise ValueError('相同 requestId 不可修改目标或采集点')
                return previous
            group = str(uuid.uuid4())
            runs = []
            for agent in agents if mode != 'chat' else agents[:1]:
                ident = str(uuid.uuid4())
                local_request = site_requests.get(agent['id'], request)
                execution = {**local_request, 'requestId': ident, 'analyze': False}
                run = {'id': ident, 'revision': 1, 'createdAt': now(), 'submissionId': request['requestId'], 'submission': signature,
                       'groupId': group, 'agentId': agent['id'], 'siteId': agent['siteId'], 'siteName': agent['name'], 'networkId': agent['networkId'],
                       'agentAddress': agent_location(agent.get('network'))['address'], 'agentNetwork': agent_location(agent.get('network'))['network'],
                       'environment': {'network': copy.deepcopy(agent.get('network')), 'tools': copy.deepcopy(agent.get('networkTools', [])),
                                       'execution': copy.deepcopy(agent.get('execution', {})), 'agentVersion': agent.get('version'), 'observedAt': agent.get('lastSeen')},
                       'agentLoop': mode in ('network', 'local'),
                       'selectedAgentIds': requested if mode == 'chat' else [agent['id']], 'request': local_request, 'executionRequest': execution,
                       'status': 'completed' if mode == 'chat' else 'running', 'phase': 'finished' if mode == 'chat' else 'planning' if mode in ('network', 'local') else 'queued',
                       'dispatchState': 'chat' if mode == 'chat' else 'queued', 'desiredStatus': 'running', 'commandVersion': 0,
                       'planning': mode in ('network', 'local'), 'operations': [], 'evidence': [], 'processed': 0, 'total': 0,
                       'summary': '控制中心已连接。可指定采集点进行资源发现与安全体检。' if mode == 'chat' else '', 'error': ''}
                # Presentation is stored on the run only, never in a planner or collector request.
                if profile:
                    run['analysisProfile'] = profile
                if runs:
                    run['parentRunId'] = runs[0]['id']
                self.db.put('run', run)
                runs.append(run)
                if mode in ('network', 'local'):
                    self.pool.submit(self._prepare, ident)
            return runs

    def _prepare(self, ident):
        run = self.get(ident)
        agent = self._agent(run['agentId'])
        try:
            host = run['request']['mode'] == 'local'
            validator = validate_host_plan if host else validate_plan
            plan = validator(self.assistant.plan(run['request'], agent.get('hostTools' if host else 'networkTools', [])))
            source, reason = 'model', ''
        except Exception as error:
            # This machine has no model key. The built-in order still runs the same discovery tools, including ICMP, UDP and ARP.
            if os.environ.get('TRACEGRID_BASELINE_WITHOUT_MODEL') == '1' and isinstance(error, ModelError) and error.code == 'unconfigured' and not host:
                plan = default_plan(agent.get('networkTools', []))
                source, reason = 'baseline', '尚未配置模型，按内置顺序执行发现和体检'
            else:
                self._model_blocked(ident, 'planning', 'AI 任务规划未完成；未派发扫描工具。请检查模型配置与连接后点击继续。', error)
                return
        def save(value):
            value['plan'] = {**plan, 'source': source, 'fallbackReason': reason}
            value['stepResults'] = {}
            value['total'] = len(plan['steps'])
            value['planning'] = False
            value['agentState'] = {'version': 1, 'goal': value['request'].get('note', ''),
                                   'phase': 'finished' if value['status'] in TERMINAL else 'planned',
                                   'decisions': [], 'skills': ['host-health'] if host else ['network-discovery', 'service-assessment', 'risk-review']}
            if value['dispatchState'] != 'finished':
                value['phase'] = 'queued' if value['desiredStatus'] == 'running' else 'planning'
            value['error'] = ''
        self.update(ident, save)

    def _model_blocked(self, ident, phase, message, error=None):
        detail = {**failure_detail(error), 'at': now()} if error else None
        if detail:
            message += ' 原因：' + detail['message']
        def save(value):
            value['planning'] = False
            if value['desiredStatus'] == 'cancelled' or value['status'] in TERMINAL:
                return
            value.update(status='paused', desiredStatus='paused', phase=phase, error=message)
            value['commandVersion'] += 1
            state = value.setdefault('agentState', {'version': 2, 'decisions': []})
            state.update(phase='waiting_model', blockedAt=phase, message=message)
            if detail:
                state['lastError'] = detail
        self.update(ident, save)

    def claim(self, agent_id):
        with self.lock:
            runs = [run for run in self.db.all('run') if run.get('agentId') == agent_id]
            active = [run for run in runs if run.get('dispatchState') == 'leased']
            if active:
                return self._assignment(active[0])
            queued = [run for run in runs if run['status'] == 'running' and not run.get('planning')
                      and run.get('dispatchState') == 'queued' and run['desiredStatus'] == 'running']
            if not queued:
                return None
            expected = 2
            if queued[0].get('agentLoop') and self._agent(agent_id).get('agentLoopVersion', 0) < expected:
                def wait_for_upgrade(value):
                    value.update(status='paused', desiredStatus='paused', error='采集端版本不支持当前智能体动态计划，请更新 Agent 后点击继续。')
                    value['agentState'].update(phase='waiting_collector', blockedAt='collector')
                self.update(queued[0]['id'], wait_for_upgrade)
                return None
            run = self.update(queued[0]['id'], lambda value: value.update(dispatchState='leased', leaseToken=secrets.token_urlsafe(32), phase='collecting'))
            return self._assignment(run)

    @staticmethod
    def _assignment(run):
        return {'protocolVersion': 1, **{key: copy.deepcopy(run.get(key)) for key in ('id', 'agentId', 'siteId', 'networkId', 'leaseToken', 'executionRequest', 'plan', 'desiredStatus', 'commandVersion', 'agentLoop')}}

    def decide(self, agent_id, ident, body):
        self.report(agent_id, ident, body)  # Authenticate lease and retain new evidence before deciding.
        run = self.get(ident)
        if not run.get('agentLoop') or run['dispatchState'] != 'leased':
            raise ValueError('此任务未启用逐步智能体编排')
        if run['desiredStatus'] != 'running':
            return {'deferred': True}
        try:
            self.agent.assistant = self.assistant
            decision = self.agent.choose(run, self._agent(agent_id).get('hostTools' if run['request']['mode'] == 'local' else 'networkTools', []))
        except ModelError as error:
            message = 'AI 动作决策或后续体检规划未完成；未启动下一项工具，已有证据保留。请恢复模型后点击继续。'
            self._model_blocked(ident, 'collecting', message, error)
            return {'deferred': True, 'reason': message, 'blockedBy': 'model'}
        # A pause/cancel can arrive while the provider is responding.
        if self.get(ident)['desiredStatus'] != 'running':
            return {'deferred': True}
        def save(value):
            state = value.setdefault('agentState', {'version': 1, 'decisions': []})
            if not decision.get('done') and not any(item.get('checkpoint') == decision['checkpoint'] for item in state['decisions']):
                state['decisions'].append(decision)
            state['phase'] = 'observing' if decision.get('done') else 'executing'
            state.pop('blockedAt', None)
            state.pop('message', None)
        self.update(ident, save)
        return decision

    def report(self, agent_id, ident, body):
        with self.lock:
            run = self.get(ident)
            if run['agentId'] != agent_id or not isinstance(body.get('leaseToken'), str) or not secrets.compare_digest(body['leaseToken'], run.get('leaseToken', '')):
                raise PermissionError('采集租约无效')
            snapshot = body.get('snapshot')
            if run.get('dispatchState') == 'finished':
                if isinstance(snapshot, dict) and snapshot.get('id') == run.get('workerRunId') and snapshot.get('revision', 0) <= run.get('workerRevision', 0):
                    return {'ackRevision': run['workerRevision'], 'desiredStatus': run['desiredStatus'], 'commandVersion': run['commandVersion']}
                raise ValueError('结束任务不能用新采集快照覆盖')
            if run.get('dispatchState') != 'leased':
                raise PermissionError('采集租约未领取')
            changed = accept_snapshot(run, snapshot)
            if changed:
                def save(value):
                    value.update(workerRevision=snapshot['revision'], workerRunId=snapshot['id'], workerSnapshot=snapshot)
                    for key in ('operations', 'evidence', 'processed', 'total', 'progress', 'summary', 'error', 'stepResults', 'failure', 'failureHistory'):
                        if key in snapshot:
                            value[key] = copy.deepcopy(snapshot[key])
                    state = snapshot['status']
                    value['phase'] = snapshot.get('phase', 'collecting')
                    if state in TERMINAL:
                        value['dispatchState'] = 'finished'
                        value['collectionStatus'] = state
                        if state in ('completed', 'partial') and value['request']['analyze']:
                            value.update(status='running', phase='analysis')
                        else:
                            value.update(status=state, phase='finished')
                            if value.get('agentState'):
                                value['agentState']['phase'] = 'finished'
                    elif value['desiredStatus'] == 'cancelled':
                        value['status'] = 'running'  # Wait for the worker to save the last atomic result.
                    else:
                        value['status'] = state
                run = self.update(ident, save)
                if run['status'] in TERMINAL:
                    self.agent.memory.remember(run)
                if run['phase'] == 'analysis':
                    self.pool.submit(self._analyze, ident)
            return {'ackRevision': run.get('workerRevision', 0), 'desiredStatus': run['desiredStatus'], 'commandVersion': run['commandVersion']}

    def _analyze(self, ident):
        analyze_run(self, ident)

    def command(self, ident, action):
        if action not in ('pause', 'resume', 'cancel'):
            raise ValueError('未知任务指令')
        with self.lock:
            run = self.get(ident)
            blocked_at = run.get('agentState', {}).get('blockedAt')
            if action == 'resume' and run['status'] == 'paused' and blocked_at:
                def resume_model(value):
                    value.update(status='running', desiredStatus='running', error='')
                    value['commandVersion'] += 1
                    value['agentState']['phase'] = 'retrying_model'
                    if blocked_at == 'planning':
                        value.update(planning=True, phase='planning')
                    elif blocked_at == 'collector':
                        value['phase'] = 'queued'
                result = self.update(ident, resume_model)
                if blocked_at == 'planning':
                    self.pool.submit(self._prepare, ident)
                elif blocked_at == 'analysis':
                    self.pool.submit(self._analyze, ident)
                return result
            retry = action == 'resume' and retryable(run)
            if run['status'] in TERMINAL and not retry:
                raise ValueError('任务已结束，请新建任务；已有证据保留')
            if run.get('dispatchState') == 'archived':
                raise ValueError('旧任务只读归档，请新建中心任务；原始证据保留')
            if run.get('phase') == 'analysis' and action != 'cancel':
                raise ValueError('采集已结束，正在生成中心分析；可等待或取消总结')
            if retry and any(other['id'] != ident and other.get('agentId') == run['agentId']
                             and other.get('dispatchState') == 'leased' for other in self.db.all('run')):
                raise ValueError('该采集点已有任务运行，请等待完成后重试')
            def change(value):
                value['desiredStatus'] = {'pause': 'paused', 'resume': 'running', 'cancel': 'cancelled'}[action]
                value['commandVersion'] += 1
                if value.get('phase') == 'analysis' and action == 'cancel':
                    value.update(status='cancelled', phase='finished', error='')
                elif retry:
                    # Keep the original lease, confirmed evidence and worker revision.
                    # The collector applies this new control version to its saved cursor.
                    value.update(dispatchState='leased', status='running', phase='collecting', error='')
                elif value['dispatchState'] == 'queued':
                    value['status'] = value['desiredStatus']
                    if action == 'cancel':
                        value.update(dispatchState='finished', phase='finished', summary='任务在派发前取消，未执行采集。')
                elif action == 'resume':
                    value['status'] = 'running'
            return self.update(ident, change)

    def chat_turn(self, ident, question, context='', profile=None):
        profile = analysis_profile(profile)
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 4000 or not isinstance(context, str) or len(context) > 1000:
            raise ValueError('提问或上下文无效')
        with self.lock:
            lock = self.chat_locks.setdefault(ident, threading.Lock())
        if not lock.acquire(blocking=False):
            raise ValueError('本会话已有回答生成中')
        from .chat_actions import ChatActions
        actions = ChatActions(self, ident, question)
        actions.context = context
        try:
            run = actions.snapshot()
            if profile:
                run['analysisProfile'] = profile
            actions.analysis_profile = run.get('analysisProfile')
            try:
                answer = self.assistant.chat(run, question, run.get('conversation', []), actions)
            except Exception:
                if not actions.started_ids:
                    raise
                answer = '后台任务已启动，但模型总结未完成；请在任务列表查看进度和证据。'
            reply = {'role': 'assistant', 'content': answer}
            if actions.analysis_profile:
                reply['analysisProfile'] = actions.analysis_profile
            self.update(ident, lambda value: value.update(conversation=(value.get('conversation', []) + [
                {'role': 'user', 'content': question}, reply])[-40:]))
            return {'text': answer, 'run': client_snapshot(self.get(ident)),
                    'startedRuns': [client_snapshot(self.get(value)) for value in actions.started_ids]}
        finally:
            lock.release()

    def close(self):
        self.pool.shutdown(wait=True)
