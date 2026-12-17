"""Separate client and Agent credentials; HTTPS terminates at a trusted reverse proxy."""
import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from ..domain.agents import authenticate
from ..domain.snapshots import client_snapshot
from ..domain.errors import RequestError
from ..application.model_settings import public_model, update_model, test_model
from ..model.responses import ModelError
from ..application.inspection import InspectionSummaries, history


def make_server(settings, runtime):
    summaries = InspectionSummaries()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *_):
            pass

        def reply(self, status, body):
            data = json.dumps(body, ensure_ascii=False).encode('utf-8')
            try:
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(data)
            except ConnectionError:
                # Reloading/closing a client can discard a pending polling response.
                # The task is already persisted; do not try writing a second error.
                self.close_connection = True

        def dispatch(self):
            try:
                if self.headers.get('Origin'):
                    raise PermissionError('当前接口不接受浏览器跨域请求')
                path = urlsplit(self.path).path
                token = self.headers.get('Authorization', '')
                if not token.startswith('Bearer '):
                    raise PermissionError('缺少认证凭据')
                worker = path.startswith('/v1/agent/')
                if worker:
                    agent_id = authenticate(settings, token[7:])
                elif not hmac.compare_digest(token[7:], settings.token):
                    raise PermissionError('控制中心令牌无效')
                body = {}
                if self.command == 'POST':
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= (32 * 1024 * 1024 if worker else 65536):
                        raise ValueError('请求过大或为空')
                    body = json.loads(self.rfile.read(length))
                    if not isinstance(body, dict):
                        raise ValueError('请求必须为对象')
                if worker:
                    if self.command == 'POST' and path == '/v1/agent/heartbeat':
                        return self.reply(200, runtime.register(agent_id, body))
                    if self.command == 'POST' and path == '/v1/agent/claim':
                        return self.reply(200, {'assignment': runtime.claim(agent_id)})
                    parts = path.strip('/').split('/')
                    if self.command == 'POST' and len(parts) == 5 and parts[:3] == ['v1', 'agent', 'runs'] and parts[4] == 'report':
                        return self.reply(200, runtime.report(agent_id, parts[3], body))
                    if self.command == 'POST' and len(parts) == 5 and parts[:3] == ['v1', 'agent', 'runs'] and parts[4] == 'decision':
                        return self.reply(200, runtime.decide(agent_id, parts[3], body))
                if self.command == 'GET' and path == '/v1/status':
                    agents = runtime.agents()
                    primary = next((agent for agent in agents if agent['online']), agents[0] if agents else {})
                    return self.reply(200, {'schemaVersion': 1, 'name': 'TraceGrid 控制中心', 'version': '0.1.0',
                        'model': runtime.settings.model, 'modelConfigured': bool(runtime.settings.api_key), 'agents': agents,
                        'network': primary.get('network'), 'networkTools': primary.get('networkTools', []),
                        'capabilities': ['multi-agent', 'site-scoped-evidence', 'central-ai', 'chat-task-orchestration', 'evidence-decision-loop', 'site-scoped-memory']})
                if path == '/v1/settings/model':
                    if self.command == 'GET':
                        return self.reply(200, public_model(runtime.settings))
                    if self.command == 'POST':
                        with runtime.lock:
                            return self.reply(200, update_model(runtime, body))
                if self.command == 'POST' and path == '/v1/settings/model/test':
                    return self.reply(200, test_model(runtime, body))
                if self.command == 'GET' and path == '/v1/agents':
                    return self.reply(200, {'agents': runtime.agents()})
                if self.command == 'GET' and path == '/v1/runs':
                    return self.reply(200, {'runs': [client_snapshot(run) for run in runtime.db.all('run')]})
                if self.command == 'POST' and path == '/v1/runs':
                    runs = [client_snapshot(run) for run in runtime.create(body)]
                    return self.reply(200, {**runs[0], 'relatedRuns': runs[1:]})
                parts = path.strip('/').split('/')
                if len(parts) >= 3 and parts[:2] == ['v1', 'runs']:
                    ident = parts[2]
                    if self.command == 'GET' and len(parts) == 3:
                        return self.reply(200, client_snapshot(runtime.get(ident)))
                    if self.command == 'GET' and parts[3:] == ['revision']:
                        return self.reply(200, {'revision': runtime.db.run_revision(ident)})
                    if self.command == 'GET' and parts[3:] == ['review-history']:
                        return self.reply(200, history(runtime, ident))
                    if self.command == 'POST' and parts[3:] == ['review-summary']:
                        return self.reply(200, summaries.generate(runtime, ident, body))
                    if self.command == 'POST' and parts[3:] == ['commands']:
                        return self.reply(200, client_snapshot(runtime.command(ident, body.get('action'))))
                    if self.command == 'POST' and parts[3:] == ['chat']:
                        return self.reply(200, runtime.chat_turn(ident, body.get('question'), body.get('context', ''),
                                                                  body.get('analysisProfile')))
                return self.reply(404, {'error': '接口不存在'})
            except ConnectionError:
                self.close_connection = True
            except PermissionError:
                self.reply(403, {'error': '身份、采集租约或接口权限无效'})
            except KeyError:
                self.reply(404, {'error': '记录不存在'})
            except RequestError as error:
                self.reply(400, {'error': str(error), 'code': error.code})
            except (ValueError, TypeError):
                self.reply(400, {'error': '参数无效，请核对采集点、目标范围和任务状态'})
            except ModelError as error:
                self.reply(502, {'error': str(error)})
            except Exception:
                self.reply(502, {'error': '中心请求未完成，已记录的任务和证据保留'})

        do_GET = dispatch
        do_POST = dispatch

    server = ThreadingHTTPServer((settings.host, settings.port), Handler)
    server.daemon_threads = True
    return server
