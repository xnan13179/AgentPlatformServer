"""Provisioned Agent identities; scan networks come from their interface reports."""
import hmac
import re
from datetime import datetime, timezone
from .network.scopes import contains_scope, interface_scopes

IDENTIFIER = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')


def identifier(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError('标识必须为 1–64 位字母、数字、下划线或短横线')
    return value


def authenticate(settings, token):
    for ident, policy in settings.agents.items():
        if policy.get('enabled', True) and hmac.compare_digest(token, policy['token']):
            return identifier(ident)
    raise PermissionError('Agent 身份无效')


def allowed(agent, scope):
    return contains_scope(interface_scopes(agent.get('network')), scope)


def online(agent):
    return (datetime.now(timezone.utc) - datetime.fromisoformat(agent['lastSeen'])).total_seconds() < 30
