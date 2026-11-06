import json
import urllib.error
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ModelError(RuntimeError):
    pass


class ResponsesModel:
    def __init__(self, settings):
        self.settings = settings
        self.opener = urllib.request.build_opener(NoRedirect)

    def respond(self, inputs, tools):
        if not self.settings.api_key:
            raise ModelError("尚未配置模型密钥；采集和规则分析可独立使用")
        payload = {"model": self.settings.model, "input": inputs, "tools": tools,
                   "reasoning": {"effort": self.settings.reasoning}, "store": False,
                   "max_output_tokens": 2400, "parallel_tool_calls": False,
                   "include": ["reasoning.encrypted_content"]}
        request = urllib.request.Request(self.settings.base_url + "/responses",
                    data=json.dumps(payload).encode("utf-8"), method="POST",
                    headers={"Authorization": "Bearer " + self.settings.api_key,
                             "Content-Type": "application/json", "User-Agent": "TraceGrid-Agent/0.1"})
        try:
            with self.opener.open(request, timeout=90) as response:
                body = response.read(2 * 1024 * 1024 + 1)
            if len(body) > 2 * 1024 * 1024:
                raise ModelError("模型返回超过大小限制")
            data = json.loads(body)
            if data.get("status") in ("failed", "incomplete", "cancelled") or data.get("error"):
                raise ModelError("模型没有完成回答，请重试")
            if not isinstance(data.get("output"), list):
                raise ModelError("中转站未返回兼容 Responses 的 output")
            return data["output"]
        except urllib.error.HTTPError as error:
            raise ModelError(f"模型中转站返回 HTTP {error.code}，请检查额度、模型权限和接口配置") from None
        except (OSError, ValueError):
            raise ModelError("模型请求失败或响应格式无效；已有采集结果不受影响") from None
