"""Control plane only: no scanners, local host collectors or privileged subprocesses."""
import copy
import secrets
import threading
import uuid
import time
from concurrent.futures import Future
from datetime import datetime, timezone
from ..domain.agents import allowed, identifier, online
from ..domain.scope import validate_request
from ..domain.network.plan import validate_plan
from ..model.responses import ModelError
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
    def __init__(self, settings, database, assistant, *, agent_loop_version=3):
        self.settings, self.db, self.assistant = settings, database, assistant
        self.agent_loop_version = agent_loop_version
        self.lock = threading.RLock()
        self.background_jobs = set()
        self.closing = False
        self.chat_locks = {}
        self.active_analysis = set()
        self.decision_jobs = {}
        self.agent = AgentEngine(database, assistant)
        # Work interrupted by a center restart is recoverable from durable snapshots.
        for run in self.db.all('run'):
            if run.get('planning'):
                self._submit(self._prepare, run['id'])
            elif run.get('phase') == 'analysis' and run['status'] == 'running':
                self._submit(self._analyze, run['id'])

    def _submit(self, function, *args):
        """Each conversation can make progress without a shared task-count queue."""
        future = Future()
        def execute():
            try:
                future.set_result(function(*args))
            except BaseException as error:
                future.set_exception(error)
            finally:
                with self.lock:
                    self.background_jobs.discard(threading.current_thread())
        worker = threading.Thread(target=execute, name='control-center-task', daemon=True)
        with self.lock:
            if self.closing:
                raise RuntimeError('控制中心正在关闭')
            self.background_jobs.add(worker)
            worker.start()
        return future

    def agents(self):
        result = []
        registered = {value['id']: value for value in self.db.all('agent')}
        for ident, policy in self.settings.agents.items():
            if not policy.get('enabled', True):
                continue
            agent = registered.get(ident, {'id': ident, 'lastSeen': None, 'network': {'available': False, 'interfaces': []}, 'networkTools': []})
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
        parallel_tasks = body.get('parallelTasks', False)
        if type(parallel_tasks) is not bool:
            raise ValueError('采集端并行任务能力无效')
        if not isinstance(network, dict) or not isinstance(network.get('interfaces', []), list) or not isinstance(tools, list) or not isinstance(host_tools, list):
            raise ValueError('Agent 能力格式无效')
        agent = {'id': ident, 'name': policy['name'], 'siteId': policy['siteId'], 'networkId': policy['networkId'],
                 'lastSeen': now(), 'network': network, 'networkTools': tools, 'hostTools': host_tools,
                 'parallelTasks': parallel_tasks,
                 'execution': body.get('execution', {}), 'version': str(body.get('version', ''))[:40],
                 'agentLoopVersion': body.get('agentLoopVersion') if body.get('agentLoopVersion') in (1, 2, 3) else 0}
        self.db.put('agent', agent)
        return {'agentId': ident, 'siteId': policy['siteId'], 'networkId': policy['networkId'], 'heartbeatSeconds': 5}

    def _agent(self, ident):
        return next((agent for agent in self.agents() if agent['id'] == ident), None)

    def get(self, ident):
        return self.db.get('run', ident)

    @staticmethod
    def _client_view(run, agents, leased_agents):
        result = client_snapshot(run)
        result['waitingReason'] = ''
        agent = agents.get(run.get('agentId'), {})
        if (run.get('dispatchState') == 'queued' and run.get('desiredStatus') == 'running'
                and run.get('status') == 'running' and agent.get('online')
                and not agent.get('parallelTasks') and run.get('agentId') in leased_agents):
            result['waitingReason'] = '采集 Agent 尚未加载并行更新，请重启 Agent；任务和证据保留。'
        return result

    def client_run(self, value):
        run = self.get(value) if isinstance(value, str) else value
        agents = {agent['id']: agent for agent in self.agents()}
        leased_agents = {item.get('agentId') for item in self.db.all('run') if item.get('dispatchState') == 'leased'}
        return self._client_view(run, agents, leased_agents)

    def client_runs(self):
        runs = self.db.all('run')
        agents = {agent['id']: agent for agent in self.agents()}
        leased_agents = {item.get('agentId') for item in runs if item.get('dispatchState') == 'leased'}
        # The rail only needs identity and status. Returning every operation and evidence body
        # made one large scan (54 MB) stall the whole list endpoint; detail stays on GET /v1/runs/{id}.
        result = []
        for run in runs:
            # Strip the heavy arrays before the snapshot deep-copies the run; otherwise one
            # 54 MB scan still costs a full copy even though the list drops it afterwards.
            light = {**run, 'operations': [], 'evidence': []}
            for key in ('workerSnapshot', 'legacySnapshot', 'executionRequest', 'submission', 'planning',
                        'plan', 'stepResults'):
                light.pop(key, None)
            state = light.get('agentState')
            if isinstance(state, dict):
                light['agentState'] = {key: state[key] for key in ('phase', 'lastAction', 'lastError', 'lastTool')
                                       if key in state}
            view = self._client_view(light, agents, leased_agents)
            view['operationCount'] = len(run.get('operations') or [])
            view['evidenceCount'] = len(run.get('evidence') or [])
            view['decisionCount'] = len((run.get('agentState') or {}).get('decisions') or [])
            result.append(view)
        return result

    def remove(self, ident):
        with self.lock:
            self.db.delete_run(ident)
        return {'id': ident, 'deleted': True}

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
        if raw.get('external') is True and not raw.get('hostname'):
            from .external_targets import resolve_target
            targets = resolve_target(raw)
            if targets[0].get('hostname'):
                runs = []
                for target in targets:
                    # Stable per-address submissions make retries idempotent without silently dropping DNS answers.
                    target = {**target, 'requestId': str(raw.get('requestId', ''))[:60] + '-' + target['scope'].split('/')[0]}
                    children = self.create(target)
                    if runs:
                        for child in children:
                            self.update(child['id'], lambda value: value.update(parentRunId=runs[0]['id']))
                    runs.extend(children)
                return runs
            raw = targets[0]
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
        if raw.get('external') and (per_agent_network or per_agent_address):
            raise RequestError('外网检查请直接输入域名或 IP')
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
        if mode in ('network', 'tcp') and not request.get('external'):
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
                if mode in ('network', 'local') and self.agent_loop_version >= 3:
                    manual = bool(local_request.get('selectedTools'))
                    run.update(agentLoopVersion=3, planning=False, phase='queued',
                        plan={'summary': local_request.get('note', ''), 'steps': [], 'source': 'user' if manual else 'model'}, stepResults={},
                        total=len(local_request.get('selectedTools', [])) if manual else 0,
                        agentState={'version': 3, 'autonomousMode': not manual, 'executionMode': 'manual' if manual else 'autonomous',
                                    'goal': local_request.get('note', ''),
                                    'currentGoal': '按用户自选功能依次执行' if manual else (local_request.get('note', '') or '分析目标并制定首轮自主探测方案'),
                                    'taskPlan': [], 'actionCount': 0,
                                    'actionLimit': len(local_request.get('selectedTools', [])) if manual else 128,
                                    'phase': 'observing', 'decisions': [],
                                    'lastAction': '正在按用户自选功能依次派发执行' if manual else '正在等待智能体自主决策首轮动作'})
                if runs:
                    run['parentRunId'] = runs[0]['id']
                self.db.put('run', run)
                runs.append(run)
                if mode in ('network', 'local') and self.agent_loop_version < 3:
                    self._submit(self._prepare, ident)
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

    def _model_blocked(self, ident, phase, message, error=None, *, expected_version=None):
        detail = {**failure_detail(error), 'at': now()} if error else None
        if detail:
            message += ' 原因：' + detail['message']
        def save(value):
            if expected_version is not None and value['commandVersion'] != expected_version:
                return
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

    def claim(self, agent_id, known_run_ids=None):
        if known_run_ids is not None and (not isinstance(known_run_ids, list) or len(known_run_ids) > 100000
                                          or any(not isinstance(ident, str) for ident in known_run_ids)):
            raise ValueError('采集端已领取任务列表无效')
        with self.lock:
            runs = [run for run in self.db.all('run') if run.get('agentId') == agent_id]
            active = [run for run in runs if run.get('dispatchState') == 'leased']
            known = set(known_run_ids or [])
            recovering = next((run for run in active if run['id'] not in known), None)
            if recovering:
                return self._assignment(recovering)
            queued = [run for run in runs if run['status'] == 'running' and not run.get('planning')
                      and run.get('dispatchState') == 'queued' and run['desiredStatus'] == 'running']
            if not queued:
                return None
            expected = queued[0].get('agentLoopVersion', 2)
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
        return {'protocolVersion': 1, **{key: copy.deepcopy(run.get(key)) for key in ('id', 'agentId', 'siteId', 'networkId', 'leaseToken', 'executionRequest', 'plan', 'desiredStatus', 'commandVersion', 'steeringVersion', 'agentLoop', 'agentLoopVersion')}}

    def decide(self, agent_id, ident, body):
        reply = self.report(agent_id, ident, body)  # Authenticate lease and retain new evidence before deciding.
        if reply.get('deleted'):
            return {'deferred': True}
        run = self.get(ident)
        if not run.get('agentLoop') or run['dispatchState'] != 'leased':
            raise ValueError('此任务未启用逐步智能体编排')
        if run['desiredStatus'] != 'running':
            return {'deferred': True}
        if body.get('async') is True:
            with self.lock:
                job = self.decision_jobs.get(ident)
                if job is None:
                    self.decision_jobs[ident] = (run.get('steeringVersion', 0), run['commandVersion'],
                                                self._submit(self._decide_action, agent_id, ident))
                    return {'pending': True}
                version, command_version, future = job
                if not future.done():
                    return {'pending': True}
                del self.decision_jobs[ident]
                result = future.result()
                latest = self.get(ident)
                if (result.get('steeringVersion', version) != latest.get('steeringVersion', 0)
                        or command_version != latest['commandVersion']):
                    return {'pending': True}
                return result
        return self._decide_action(agent_id, ident)

    def _decide_action(self, agent_id, ident):
        attempt = 0
        while True:
            run = self.get(ident)
            if run['desiredStatus'] != 'running':
                return {'deferred': True}
            try:
                self.agent.assistant = self.assistant
                decision = self.agent.choose(run, self._agent(agent_id).get('hostTools' if run['request']['mode'] == 'local' else 'networkTools', []))
                if decision.get('contextChanged'):
                    continue  # A new instruction superseded an in-flight model response.
                if decision.get('replanRequired'):
                    return decision
                break
            except ModelError as error:
                if self.get(ident)['desiredStatus'] != 'running':
                    return {'deferred': True}
                if (self.get(ident).get('steeringVersion', 0) != run.get('steeringVersion', 0)
                        or self.get(ident)['commandVersion'] != run['commandVersion']):
                    continue
                attempt += 1
                detail = {**failure_detail(error), 'at': now(), 'attempt': attempt}
                if detail['retryable'] and attempt < 3:
                    def retry(value):
                        state = value.setdefault('agentState', {})
                        state.update(phase='retrying_model', lastError=detail, retryAttempt=attempt, retryLimit=2,
                                     message=detail['message'] + f' 正在自动重试（{attempt}/2）。')
                        state.setdefault('decisionFailures', []).append(detail)
                        state['decisionFailures'] = state['decisionFailures'][-10:]
                    self.update(ident, retry)
                    time.sleep(attempt)
                    continue
                message = '智能体下一步决策未完成，已有证据保留。'
                self._model_blocked(ident, 'collecting', message, error, expected_version=run['commandVersion'])
                return {'deferred': True, 'reason': self.get(ident)['error'], 'blockedBy': 'model'}
        # State or user instructions can change while the provider is responding.
        with self.lock:
            latest = self.get(ident)
            if latest['desiredStatus'] != 'running':
                return {'deferred': True}
            if decision.get('steeringVersion', 0) != latest.get('steeringVersion', 0):
                return {'pending': True}
            if decision.get('blockedBy') == 'user':
                return self._ask_user(ident, decision)
            def save(value):
                state = value.setdefault('agentState', {'version': 1, 'decisions': []})
                if not decision.get('done') and not any(item.get('checkpoint') == decision['checkpoint'] for item in state['decisions']):
                    state['decisions'].append(decision)
                state['phase'] = 'observing' if decision.get('done') else 'executing'
                state.pop('blockedAt', None)
                state.pop('message', None)
                for key in ('lastError', 'retryAttempt', 'retryLimit'):
                    state.pop(key, None)
            self.update(ident, save)
            return decision

    def _ask_user(self, ident, decision):
        def save(value):
            if value['status'] in TERMINAL and value.get('dispatchState') != 'chat':
                return
            question = decision['question']
            value.update(status='paused', desiredStatus='paused', error='', interaction={
                'id': decision['checkpoint'], 'question': question, 'options': decision.get('options', [])})
            value['commandVersion'] += 1
            value.setdefault('agentState', {}).update(phase='waiting_user', lastAction=decision['reason'])
            value['conversation'] = (value.get('conversation', []) + [{'role': 'assistant', 'content': question}])[-40:]
        run = self.update(ident, save)
        return {'deferred': True, 'blockedBy': 'user', 'reason': run.get('interaction', {}).get('question', '')}

    def input(self, ident, interaction_id, answer, *, continue_chat=True):
        if not isinstance(answer, str) or not 1 <= len(answer.strip()) <= 4000:
            raise RequestError('请输入补充信息')
        with self.lock:
            run = self.get(ident)
            question = run.get('interaction')
            if not question or question['id'] != interaction_id:
                raise RequestError('当前问题已更新，请刷新后回答')
            if question.get('answer'):
                if question['answer'] == answer.strip():
                    return run
                raise RequestError('该问题已回答')
            if run['status'] in TERMINAL:
                raise RequestError('任务已结束')
            def save(value):
                response = {**value['interaction'], 'answer': answer.strip(), 'answeredAt': now()}
                value.update(interaction=response, status='completed' if value['dispatchState'] == 'chat' else 'running', desiredStatus='running', error='')
                value.setdefault('inputHistory', []).append(response)
                value['commandVersion'] += 1
                value['steeringVersion'] = value.get('steeringVersion', 0) + 1
                value.setdefault('agentState', {}).update(phase='observing', lastAction='已收到补充信息，继续判断下一步')
                value['conversation'] = (value.get('conversation', []) + [{'role': 'user', 'content': answer.strip()}])[-40:]
            updated = self.update(ident, save)
        if updated['dispatchState'] == 'chat' and continue_chat:
            turn = self.chat_turn(ident, answer.strip())
            def reply(value):
                if value.get('interaction', {}).get('id') == interaction_id:
                    value['interaction']['response'] = turn['text']
            updated = self.update(ident, reply)
            updated['relatedRuns'] = turn.get('startedRuns', [])
        return updated

    def report(self, agent_id, ident, body):
        with self.lock:
            try:
                run = self.get(ident)
            except KeyError:
                deleted = self.db.get('run-deletion', ident)
                if (deleted.get('agentId') != agent_id or not deleted.get('leaseToken')
                        or not isinstance(body.get('leaseToken'), str)
                        or not secrets.compare_digest(body['leaseToken'], deleted['leaseToken'])):
                    raise PermissionError('采集租约无效')
                snapshot = body.get('snapshot') or {}
                return {'deleted': True, 'ackRevision': snapshot.get('revision', 0),
                        'desiredStatus': 'cancelled', 'commandVersion': deleted['commandVersion']}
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
                    for key in ('operations', 'evidence', 'processed', 'total', 'progress', 'summary', 'stepResults', 'failure', 'failureHistory'):
                        if key in snapshot:
                            value[key] = copy.deepcopy(snapshot[key])
                    # Center model failures carry richer diagnostics than the worker's last local message.
                    if not value.get('agentState', {}).get('blockedAt') and 'error' in snapshot:
                        value['error'] = snapshot['error']
                    state = snapshot['status']
                    value['phase'] = snapshot.get('phase', 'collecting')
                    if state in TERMINAL:
                        value['dispatchState'] = 'finished'
                        value['collectionStatus'] = state
                        if state in ('completed', 'partial') and value['request']['analyze'] and (not value['request'].get('selectedTools') or bool(self.settings.api_key)):
                            value.update(status='running', phase='analysis')
                        else:
                            value.update(status=state, phase='finished')
                            if value.get('agentState'):
                                value['agentState']['phase'] = 'finished'
                    elif value['desiredStatus'] == 'cancelled':
                        value['status'] = 'running'  # Wait for the worker to save the last atomic result.
                    else:
                        # A worker may still be unwinding its previous pause when the user has already answered.
                        value['status'] = 'running' if state == 'paused' and value['desiredStatus'] == 'running' else state
                run = self.update(ident, save)
                if run['status'] in TERMINAL:
                    self.agent.memory.remember(run)
                if run['phase'] == 'analysis':
                    self._submit(self._analyze, ident)
            return {'ackRevision': run.get('workerRevision', 0), 'desiredStatus': run['desiredStatus'], 'commandVersion': run['commandVersion'],
                    'steeringVersion': run.get('steeringVersion', 0)}

    def steer(self, ident, instruction, resume=True):
        if not isinstance(instruction, str) or not 1 <= len(instruction.strip()) <= 4000 or type(resume) is not bool:
            raise RequestError('任务调整要求无效')
        with self.lock:
            run = self.get(ident)
            if run.get('agentLoopVersion', 0) < 3 or run['status'] in TERMINAL or run.get('phase') == 'analysis':
                raise RequestError('当前采集已结束或不支持动态调整，请为新要求发起追加任务')
            def save(value):
                instruction_id = str(uuid.uuid4())
                value.setdefault('inputHistory', []).append({'id': instruction_id, 'kind': 'instruction',
                    'answer': instruction.strip(), 'answeredAt': now()})
                pending = value.get('interaction')
                if pending and not pending.get('answer'):
                    value.setdefault('interactionHistory', []).append({**pending, 'supersededAt': now(),
                        'reason': '用户调整了当前要求，智能体将重新判断信息是否仍有必要'})
                    value.pop('interaction', None)
                value['steeringVersion'] = value.get('steeringVersion', 0) + 1
                value['commandVersion'] += 1
                state = value.setdefault('agentState', {})
                state.update(goal=instruction.strip(), lastAction='已接收任务调整，正在重新判断后续行动')
                if resume:
                    value.update(status='running', desiredStatus='running', error='')
                    state.update(phase='observing')
                    for key in ('blockedAt', 'message', 'lastError', 'retryAttempt', 'retryLimit'):
                        state.pop(key, None)
            return self.update(ident, save)

    def _analyze(self, ident):
        analyze_run(self, ident)

    def command(self, ident, action):
        if action not in ('pause', 'resume', 'cancel'):
            raise ValueError('未知任务指令')
        with self.lock:
            run = self.get(ident)
            if action == 'resume' and run.get('interaction') and not run['interaction'].get('answer'):
                raise RequestError('请先回答智能体的问题')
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
                    self._submit(self._prepare, ident)
                elif blocked_at == 'analysis':
                    self._submit(self._analyze, ident)
                return result
            retry = action == 'resume' and retryable(run)
            if run['status'] in TERMINAL and not retry:
                raise ValueError('任务已结束，请新建任务；已有证据保留')
            if run.get('dispatchState') == 'archived':
                raise ValueError('旧任务只读归档，请新建中心任务；原始证据保留')
            if run.get('phase') == 'analysis' and action != 'cancel':
                raise ValueError('采集已结束，正在生成中心分析；可等待或取消总结')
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
                if action == 'cancel':
                    value.pop('interaction', None)
            return self.update(ident, change)

    def chat_turn(self, ident, question, context=''):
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
            try:
                answer = self.assistant.chat(run, question, run.get('conversation', []), actions)
            except Exception:
                if not actions.changed:
                    raise
                latest = self.get(ident)
                answer = ('操作已生效，' + ('正在等待你补充信息。' if latest.get('interaction') and not latest['interaction'].get('answer')
                    else '当前任务已' + {'running': '继续运行', 'paused': '暂停', 'cancelled': '取消'}.get(latest['desiredStatus'], '更新') + '。')
                    + '本轮文字答复未完成，实际状态和已有证据已保留。')
            self.update(ident, lambda value: value.update(conversation=(value.get('conversation', []) + [
                {'role': 'user', 'content': question}, {'role': 'assistant', 'content': answer}])[-40:]))
            return {'text': answer, 'run': self.client_run(ident),
                    'startedRuns': [self.client_run(value) for value in actions.started_ids]}
        finally:
            lock.release()

    def close(self):
        with self.lock:
            self.closing = True
            workers = list(self.background_jobs)
        for worker in workers:
            worker.join()
