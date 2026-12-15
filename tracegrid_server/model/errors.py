"""Safe model failures: stable diagnostics without provider bodies, URLs or credentials."""
MESSAGES = {
    'unconfigured': '尚未配置模型密钥，请在设置中配置模型。',
    'timeout': '模型响应超时。',
    'connection': '无法连接模型接口，请检查网络、地址与证书。',
    'interrupted': '模型连接中断。',
    'http': '模型接口返回 HTTP 错误，请检查额度、权限与服务状态。',
    'invalid_response': '中转站未返回完整兼容的 Responses 数据。',
    'incomplete': '模型回答未完成。',
    'output_limit': '模型输出达到长度上限，尚未生成完整结论。可调低推理强度后重试。',
    'empty_answer': '模型没有返回文字结论。',
    'tool_limit': '模型读取证据达到轮数限制，尚未生成总结。',
    'processing': '分析处理发生异常，请检查服务端运行记录。',
}


class ModelError(RuntimeError):
    def __init__(self, message, *, code='processing', retryable=False, status_code=None):
        super().__init__(message)
        self.code = code if code in MESSAGES else 'processing'
        self.retryable = retryable
        self.status_code = status_code


def failure_detail(error):
    current = error
    for _ in range(8):
        cause = current.__cause__
        if cause is None:
            break
        current = cause
    typed = current if isinstance(current, ModelError) else error if isinstance(error, ModelError) else None
    code = typed.code if typed else 'processing'
    result = {'code': code, 'message': MESSAGES[code], 'retryable': bool(typed and typed.retryable),
              'errorType': type(current).__name__}
    if typed and type(typed.status_code) is int:
        message = (f'模型中转站暂时异常（HTTP {typed.status_code}）。' if 500 <= typed.status_code <= 599
                   else f'模型接口请求受限（HTTP {typed.status_code}）。' if typed.status_code in (408, 429)
                   else f'模型接口返回 HTTP {typed.status_code}，请检查额度、权限与服务状态。')
        result.update(httpStatus=typed.status_code, message=message)
    return result
