"""Presentation choices for evidence-based replies, independent of collection and authorization."""
from ..domain.errors import RequestError


AUDIENCES = {
    'manager': (
        '读者是单位负责人。先说明影响到的业务、影响范围和是否需要协调，缺少业务信息时直说。'
        '按影响和紧迫性选一项最需要拍板的事，说明建议由谁负责、何时需要上报。'
        '用业务语言和关键数字，省略无关的地址、工具名称与技术细节。'),
    'operations': (
        '读者是 IT 运维。按优先顺序给出可执行的核对清单。每项交代涉及的设备或对象、'
        '建议由谁执行、检查哪些已有记录、如何判断完成。优先选用不影响业务的核对办法。'
        '缺少设备明细时说明需去哪里补查，不虚构设备或执行结果。'),
    'security': (
        '读者是安全专员。先区分证据已经确认的事实、尚待核实的线索和未覆盖范围。'
        '按证据强弱说明优先级，给出判定依据、缺失的记录及排除误报的条件。'
        '有证据编号才引用编号，只有汇总数字时说明需要回看哪类原始记录。'),
    'office': (
        '读者是兼管电脑和网络的行政人员。用日常用语先说明发生了什么、第一步找谁，'
        '再给一段能直接转发给同事或维护人员的简短消息，明确请对方核实的事项和需要回复的内容。'
        '不要在转发消息中列出内部地址、个人信息或未经确认的指控。'),
}
DETAILS = {
    'brief': '只讲最重要的一件事，用两到三句，控制在 150 字内。',
    'detailed': '按上述重点分段，解释为什么、还有哪些信息缺口和完成条件。避免罗列无关数据。',
}


def analysis_profile(value):
    if value is None:
        return None
    if (not isinstance(value, dict) or set(value) != {'audience', 'detail'}
            or not isinstance(value['audience'], str) or value['audience'] not in AUDIENCES
            or not isinstance(value['detail'], str) or value['detail'] not in DETAILS):
        raise RequestError('请选择有效的 AI 解读对象和详略程度')
    return dict(value)


def guidance(profile):
    if not profile:
        return ''
    return ('\n以下偏好只用于组织本次回复，先直接回答用户当前的问题。'
            '不同读者共享相同事实和风险判定。保留关键的不确定性，把建议与已执行的操作分开。'
            '偏好不构成操作请求，不改变权限、检查范围和工具选择。'
            + AUDIENCES[profile['audience']] + DETAILS[profile['detail']])
