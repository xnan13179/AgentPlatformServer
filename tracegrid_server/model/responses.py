import json
import socket
import urllib.error
import urllib.request
from .errors import ModelError


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ResponsesModel:
    def __init__(self, settings):
        self.settings = settings
        self.opener = urllib.request.build_opener(NoRedirect)

    def respond(self, inputs, tools, *, reasoning='', max_output_tokens=8192):
        settings = self.settings  # A concurrent UI save applies to the next complete request.
        if not settings.api_key:
            raise ModelError("尚未配置模型密钥；智能体任务不会自动执行工具，请在设置中配置后继续。", code='unconfigured')
        payload = {"model": settings.model, "input": inputs, "tools": tools,
                   "reasoning": {"effort": reasoning or settings.reasoning}, "store": False,
                   "max_output_tokens": max_output_tokens, "parallel_tool_calls": False,
                   "include": ["reasoning.encrypted_content"], "stream": False}
        request = urllib.request.Request(settings.base_url + "/responses",
                    data=json.dumps(payload).encode("utf-8"), method="POST",
                    headers={"Authorization": "Bearer " + settings.api_key, "Accept": "application/json",
                             "Content-Type": "application/json", "User-Agent": "TraceGrid-Agent/0.1"})
        try:
            with self.opener.open(request, timeout=180) as response:
                body = response.read(2 * 1024 * 1024 + 1)
            if len(body) > 2 * 1024 * 1024:
                raise ModelError("模型返回超过大小限制", code='invalid_response')
            try:
                data = json.loads(body)
            except (ValueError, UnicodeError):
                # Some compatible relays stream even when stream=false was requested.
                data = None
                for line in body.decode('utf-8', errors='replace').splitlines():
                    if line.startswith('data:'):
                        try:
                            event = json.loads(line[5:].strip())
                            if isinstance(event, dict) and event.get('type') == 'response.completed':
                                data = event.get('response')
                        except ValueError:
                            continue
                if data is None:
                    raise ModelError('模型接口未返回完整的 Responses 数据，请检查中转站接口兼容性；已有采集结果保留。', code='invalid_response') from None
            if not isinstance(data, dict):
                raise ModelError('模型接口返回格式无效，应为 Responses 对象；已有采集结果保留。', code='invalid_response')
            if data.get("status") in ("failed", "incomplete", "cancelled") or data.get("error"):
                reason = data.get('incomplete_details') or {}
                if isinstance(reason, dict) and reason.get('reason') == 'max_output_tokens':
                    raise ModelError('模型输出达到长度上限，尚未生成完整结论。', code='output_limit')
                failure = data.get('error') or {}
                transient = isinstance(failure, dict) and failure.get('code') in ('server_error', 'rate_limit_exceeded')
                raise ModelError("模型没有完成回答，请重试", code='incomplete', retryable=transient)
            if not isinstance(data.get("output"), list) or any(not isinstance(item, dict) for item in data['output']):
                raise ModelError("中转站未返回兼容 Responses 的 output", code='invalid_response')
            return data["output"]
        except urllib.error.HTTPError as error:
            raise ModelError(f"模型中转站返回 HTTP {error.code}，请检查额度、模型权限和接口配置", code='http',
                             status_code=error.code, retryable=error.code in (408, 429) or 500 <= error.code <= 599) from None
        except (TimeoutError, socket.timeout):
            raise ModelError('模型响应超时，请稍后重试或在设置中检查模型连接；已有采集结果保留。', code='timeout', retryable=True) from None
        except urllib.error.URLError as error:
            message = '模型响应超时' if isinstance(error.reason, TimeoutError) else '无法连接模型接口，请检查中转站地址、网络和证书'
            raise ModelError(message + '；已有采集结果保留。', code='timeout' if isinstance(error.reason, TimeoutError) else 'connection',
                             retryable=isinstance(error.reason, (TimeoutError, ConnectionError))) from None
        except OSError:
            raise ModelError('模型连接中断，请稍后重试；已有采集结果保留。', code='interrupted', retryable=True) from None
