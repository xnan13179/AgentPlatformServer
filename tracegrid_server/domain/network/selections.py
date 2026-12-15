"""Validate model-selected endpoints against observed services, not model claims."""
import ipaddress


def validate_selections(items):
    if not isinstance(items, list) or len(items) > 1024:
        raise ValueError('服务选择数量无效')
    seen = set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {'target', 'port', 'templateIds'}:
            raise ValueError('服务选择字段无效')
        ipaddress.IPv4Address(item['target'])
        if type(item['port']) is not int or not 1 <= item['port'] <= 65535:
            raise ValueError('服务端口无效')
        ids = item['templateIds']
        if not isinstance(ids, list) or len(ids) > 8 or any(not isinstance(v, str) or len(v) > 100 for v in ids):
            raise ValueError('检测模板选择无效')
        key = item['target'], item['port']
        if key in seen:
            raise ValueError('重复的服务选择')
        seen.add(key)
    return items


def select_units(units, selections, tool):
    if not selections:
        # Product checks must be selected explicitly; do not run the whole catalog.
        return [] if tool == 'nuclei_checks' else units
    indexed = {(unit['target'], port): unit for unit in units for port in unit['ports']}
    chosen = []
    for item in validate_selections(selections):
        unit = indexed.get((item['target'], item['port']))
        if unit is None:
            raise ValueError('AI 选择的端点没有适用的已观测服务')
        if tool not in ('nuclei_checks', 'app_exposure_audit') and item['templateIds']:
            raise ValueError('此工具不接受模板参数')
        chosen.append({**unit, 'ports': [item['port']], 'templateIds': item['templateIds']})
    return chosen
