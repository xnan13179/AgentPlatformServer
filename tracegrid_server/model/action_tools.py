"""Versioned model-facing execution contracts; implementations live outside the model layer."""


def function(name, description, properties):
    return {'type': 'function', 'name': name, 'description': description, 'strict': True,
            'parameters': {'type': 'object', 'properties': properties,
                           'required': list(properties), 'additionalProperties': False}}


ACTION_TOOLS = [
    function('get_current_task_status', '读取当前任务实际运行状态、暂停原因、等待的问题、采集 Agent 状态与当前执行进度；解释暂停前先读取，不让用户手动粘贴已有状态。', {}),
    function('control_current_task', '实际控制当前任务继续、暂停或取消，返回控制中心保存后的状态。继续保留已完成操作和证据；指令到采集端生效可能需等待当前原子操作结束。', {
        'action': {'type': 'string', 'enum': ['resume', 'pause', 'cancel']}}),
    function('update_current_task', '将用户的新要求、重点或补充信息实际写入当前任务，后续决策按更新上下文重新判断。不会扩大原目标范围；resume=true 时同时继续已暂停任务。', {
        'requirement': {'type': 'string', 'description': '用户本轮对当前任务提出的具体调整要求，不能凭空新增目标。'},
        'resume': {'type': 'boolean', 'description': '用户希望执行或继续时为 true；仅补充并保持暂停时为 false。'}}),
    function('answer_current_question', '用户明确回答当前等待的问题时，保存答案并继续该任务。用户改要求、询问状态或让取消时不要当成答案，分别使用调整、查询或控制工具。', {
        'answer': {'type': 'string', 'description': '用户对当前问题给出的答案；不能猜测、编造或把无关指令当作答案。'}}),
    function('list_execution_tools', '查看部署主机的命令、发现与体检工具以及实际进程权限。', {}),
    function('execute_diagnostic_command', '在所选采集 Agent 上排队执行已注册的本机只读诊断命令，返回任务编号；原始输出后续回传，不能说已经执行完毕。', {
        'command_id': {'type': 'string', 'enum': ['host_identity', 'network_interfaces', 'routing_table', 'listening_ports', 'firewall_status']}}),
    function('start_security_task', '按用户明确指定的新目标启动追加采集和体检任务。若只是调整当前运行任务，应使用 update_current_task；若只是继续，应使用 control_current_task。network 由智能体决定发现与专项检查；local 检查 Agent 本机系统基线。返回任务编号不代表执行完成。', {
        'mode': {'type': 'string', 'enum': ['network', 'local']},
        'scope': {'type': ['string', 'null'], 'description': '用户明确输入的域名或 IPv4/CIDR；null 沿用当前范围或明确要求的当前网段。'},
        'requirement': {'type': 'string', 'description': '用户要完成的检查目标，交给后台规划器选择原子工具。'},
        'extended': {'type': 'boolean', 'description': '是否启用已安装的扩展只读审计工具。'},
        'external': {'type': 'boolean', 'description': '用户要求公网/域名检查时为 true，内网和主机体检为 false。'},
        'depth': {'type': 'string', 'enum': ['light', 'deep'], 'description': '兼容字段，当前两个值使用相同检查；默认 light。'}}),
    function('request_user_input', '缺少执行必需的信息时向用户提问，在聊天中等待回答后继续。', {
        'question': {'type': 'string'}, 'options': {'type': 'array', 'items': {'type': 'string'}}}),
]
