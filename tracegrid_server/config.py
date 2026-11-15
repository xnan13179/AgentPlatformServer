import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    token: str
    agents: dict = field(default_factory=dict)
    api_key: str = ''
    base_url: str = 'https://api.ovooo.cfd/v1'
    model: str = 'gpt-6.1-sol'
    reasoning: str = 'high'
    host: str = '127.0.0.1'
    port: int = 8766
    data_dir: Path = ROOT / '.local/data'
    config_file: Path = ROOT / '.local/settings.json'
    api_key_source: str = 'settings-file'

    @classmethod
    def load(cls):
        config_file = Path(os.environ.get('TRACEGRID_SERVER_CONFIG', ROOT / '.local/settings.json'))
        raw = json.loads(config_file.read_text(encoding='utf-8-sig'))
        model = raw.get('model', {})
        environment = not model.get('managedInUi') and 'OPENAI_API_KEY' in os.environ
        settings = cls(token=raw['token'], agents=raw.get('agents', {}), api_key=os.environ['OPENAI_API_KEY'] if environment else model.get('apiKey', ''),
                       base_url=model.get('baseUrl', cls.base_url).rstrip('/'), model=model.get('name', cls.model),
                       reasoning=model.get('reasoning', 'high'), host=raw.get('host', '127.0.0.1'), port=int(raw.get('port', 8766)),
                       config_file=config_file, api_key_source='environment' if environment else 'settings-ui' if model.get('managedInUi') else 'settings-file')
        url = urlsplit(settings.base_url)
        if url.scheme != 'https' or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError('模型接口必须使用不含凭据的 HTTPS 地址')
        if len(settings.token) < 32 or not 1024 <= settings.port <= 65535:
            raise ValueError('中心令牌或端口无效')
        from .domain.agents import identifier
        tokens = {settings.token}
        for ident, policy in settings.agents.items():
            identifier(ident); identifier(policy['siteId']); identifier(policy['networkId'])
            if not isinstance(policy.get('token'), str) or len(policy['token']) < 32 or policy['token'] in tokens:
                raise ValueError('Agent 身份必须使用独立令牌')
            tokens.add(policy['token'])
        return settings
