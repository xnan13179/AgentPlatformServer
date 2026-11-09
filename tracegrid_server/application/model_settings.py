"""Operator settings are private, atomic, and never return the model credential."""
import json
import os
import tempfile
import hashlib
import hmac
import secrets
import time
from dataclasses import replace
from urllib.parse import urlsplit
from ..domain.errors import RequestError
from ..model.responses import ResponsesModel, ModelError


def public_model(settings):
    return {'baseUrl': settings.base_url, 'model': settings.model, 'reasoning': settings.reasoning,
            'configured': bool(settings.api_key), 'keySource': settings.api_key_source,
            'wireApi': 'responses', 'executionPolicy': 'ai-required'}


def prepare_model(runtime, raw):
    if not isinstance(raw, dict) or set(raw) - {'baseUrl', 'model', 'reasoning', 'apiKey', 'clearApiKey'}:
        raise RequestError('模型设置字段无效')
    if ('apiKey' in raw and not isinstance(raw['apiKey'], str)) or ('clearApiKey' in raw and type(raw['clearApiKey']) is not bool):
        raise RequestError('模型密钥或清除选项无效')
    current = runtime.settings
    base_url, model = raw.get('baseUrl', current.base_url), raw.get('model', current.model)
    reasoning = raw.get('reasoning', current.reasoning)
    if raw.get('clearApiKey') is True:
        base_url, model, reasoning = current.base_url, current.model, current.reasoning
    key = '' if raw.get('clearApiKey') is True else raw.get('apiKey') or current.api_key
    if not all(isinstance(value, str) for value in (base_url, model, reasoning, key)):
        raise RequestError('模型设置必须使用文本')
    base_url = base_url.strip().rstrip('/')
    url = urlsplit(base_url)
    if url.scheme != 'https' or not url.hostname or url.username or url.password or url.query or url.fragment or len(base_url) > 1000:
        raise RequestError('模型接口地址应为 HTTPS 基础地址，不含密钥、查询参数或 /responses 后缀')
    if base_url.endswith('/responses') or not model.strip() or len(model) > 120 or reasoning not in ('none', 'minimal', 'low', 'medium', 'high', 'xhigh') or len(key) > 8192:
        raise RequestError('模型名称、推理强度或接口基础地址无效')
    settings = replace(current, base_url=base_url, model=model.strip(), reasoning=reasoning,
                       api_key=key, api_key_source='settings-ui')
    return settings


def fingerprint(settings):
    return hashlib.sha256(json.dumps([settings.base_url, settings.model, settings.reasoning, settings.api_key]).encode()).hexdigest()


def test_model(runtime, raw):
    with runtime.lock:
        runtime.model_validation = None
    settings = prepare_model(runtime, raw)
    model = ResponsesModel(settings)
    model.opener = runtime.assistant.model.opener
    tool = {'type': 'function', 'name': 'verify_connection', 'description': '连接检查，请调用此工具并传入 ok=true。',
            'parameters': {'type': 'object', 'properties': {'ok': {'type': 'boolean'}},
                           'required': ['ok'], 'additionalProperties': False}, 'strict': True}
    inputs = [{'role': 'user', 'content': '这是接口兼容性检查，不执行扫描。请先调用 verify_connection，参数 ok=true。'}]
    output = model.respond(inputs, [tool])
    calls = [item for item in output if item.get('type') == 'function_call']
    try:
        valid = len(calls) == 1 and calls[0].get('name') == 'verify_connection' and bool(calls[0].get('call_id')) and json.loads(calls[0].get('arguments', '')) == {'ok': True}
    except (TypeError, ValueError):
        valid = False
    if not valid:
        raise ModelError('接口已连接，但没有返回有效的工具调用；请检查所选模型及中转站的 Responses 支持。')
    inputs.extend(output)
    inputs.append({'type': 'function_call_output', 'call_id': calls[0]['call_id'], 'output': '{"ok":true}'})
    inputs.append({'role': 'user', 'content': '检查完成，请用一句话确认连接成功。'})
    answer = model.respond(inputs, [])
    if not any(part.get('type') == 'output_text' and part.get('text', '').strip()
               for item in answer if item.get('type') == 'message' for part in item.get('content', []) if isinstance(part, dict)):
        raise ModelError('工具调用成功，但模型未返回文字答复；配置尚未保存。')
    receipt = secrets.token_urlsafe(32)
    with runtime.lock:
        runtime.model_validation = (receipt, fingerprint(settings), time.monotonic() + 300)
    return {'ok': True, 'validationToken': receipt, 'message': '连接和工具调用检查成功，可以保存当前配置（5 分钟内有效）。'}


def update_model(runtime, raw):
    if not isinstance(raw, dict):
        raise RequestError('模型设置字段无效')
    receipt = raw.get('validationToken', '')
    settings = prepare_model(runtime, {key: value for key, value in raw.items() if key != 'validationToken'})
    if raw.get('clearApiKey') is not True:
        saved = getattr(runtime, 'model_validation', None)
        if not saved or not isinstance(receipt, str) or not hmac.compare_digest(saved[0], receipt) or saved[1] != fingerprint(settings) or time.monotonic() > saved[2]:
            raise RequestError('请先检查当前填写的模型连接，成功后再保存；修改配置后需重新检查。')
    current = runtime.settings
    key = settings.api_key
    path = settings.config_file
    path.parent.mkdir(parents=True, exist_ok=True)
    raw_config = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {
        'token': current.token, 'agents': current.agents, 'host': current.host, 'port': current.port}
    raw_config['model'] = {'baseUrl': settings.base_url, 'name': settings.model, 'reasoning': settings.reasoning,
                           'apiKey': key, 'managedInUi': True}
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as file:
            temporary = file.name
            json.dump(raw_config, file, ensure_ascii=False, indent=2)
            file.flush(); os.fsync(file.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
    runtime.settings = settings
    runtime.assistant.model.settings = settings
    runtime.model_validation = None
    return public_model(settings)
