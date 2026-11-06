# AgentPlatformServer · TraceGrid 控制中心

控制中心承载 TraceGrid 智能体的决策层，负责需求理解、任务规划、逐步工具决策、采集点管理、集中证据与结果分析。`AgentPlatformClient` 只连接中心；各地点的 `AgentPlatformAgent` 主动连接中心并执行工具。同一套采集端代码可部署到多个地点。

Python 3.10+，当前服务仅使用标准库。任务与注册信息保存为私有 SQLite 数据库；接口使用带版本的 JSON 契约。中心不导入采集项目、不运行扫描工具。

首次拉取请按 [全新环境安装与离线交付](docs/fresh-install.md) 准备三个项目。`python scripts/setup.py` 创建虚拟环境，`scripts/bootstrap.py` 生成自己的私有配置，不依赖开发机 `.local`。无密钥配置模板位于 `config/`。

## 本机启动

```powershell
cd D:\Desktop\Tanprojects\AgentPlatformServer
python -m venv .venv
.venv\Scripts\python.exe scripts\bootstrap.py --agent-id local-agent --site-id local-site --network-id local-lan --worker-profile ..\AgentPlatformAgent\.local\worker.json
.venv\Scripts\python.exe -m tracegrid_server
```

无需预先填写网段。Agent 上报实际网卡与默认路由，中心动态生成当前网络范围；客户端从中心读取并选择检查目标。切换 Wi-Fi/热点后，Agent 定期刷新，客户端点击“检查连接”即可更新。首次初始化询问模型密钥；也可使用 `OPENAI_API_KEY`。本机从旧 Agent 迁移模型设置时显式添加 `--import-agent-model`，原设置不会删除。全部私有配置在 `.local/`，不会打印密钥。

另一个终端启动采集端：

```powershell
cd ..\AgentPlatformAgent
.venv\Scripts\python.exe -m tracegrid.worker
```

客户端默认读取同级 Server 的 `.local/client.json`，启动 `npm run desktop`。新任务页只需检查连接、选择采集 Agent 与采集方式、选择默认 IP 或网段、填写检查需求；工具策略由后台安排。多选时，中心分别解析每个 Agent 的默认 IP/网段，生成可并行执行的独立任务。离线地点有历史网络信息时可排队等待，在线地点不受影响；从未上报网卡的 Agent 需先连接。“Agent 主机体检”始终检查所选采集点的部署主机。

## 智能体执行闭环

```text
用户目标 → 意图与规划 → 校验操作和依赖 → 中心选择下一项工具
                                            ↓
客户端 ← 证据解释与报告 ← 保存观测结果 ← 采集 Agent 执行
                           └→ 更新任务状态与记忆 → 下一次决策
```

新版本采集端通过心跳声明 `agentLoopVersion=1`。网络任务先生成结构化计划，再在每项操作后回传证据，中心结合当前结果、可用工具、内置能力组合和同地点历史执行摘要，从依赖已满足的操作中选择下一项。采集端重新核对选择和目标后执行，最终由规则复核和模型解释汇总结果。执行依据、模型/回退来源、检查点均持久化；重复请求复用同一决策，不重复调用工具。

- 短期状态：任务目标、计划、步骤结果、证据和决策记录。中心重启后继续读取保存的检查点。
- 长期记忆：SQLite 中按 Agent、地点、网络及任务范围隔离的执行摘要，最近三条供决策参考。只记工具覆盖与结果状态，不把历史结果当作本次证据；当前没有向量检索。
- 内置能力组合：资源发现、服务识别与体检、风险复核，映射到独立工具操作；主机体检沿用采集端的 Windows/Linux Skill 和逐项证据。
- 模型决策失败时明确记录“计划回退”，继续执行已校验、依赖就绪的步骤。工具不支持或不适用时保存原因并跳过，不阻断后续步骤。

当前是项目自建的受控智能体：在注册的工具和任务计划内决策，网络检查按发现、服务体检、风险复核顺序推进。尚未实现任意新工具生成、无限自主重规划或自动修改主机配置。现有工具可直接调用，因此没有额外引入 MCP 服务；后续接入外部工具时在工具适配层扩展即可。详见 [智能体架构](docs/agent-architecture.md)。

## 多地点部署

1. 在持续运行的 Linux 上部署本项目，重建 `.venv`、初始化私有配置，使用 `deploy/tracegrid-server.service`。中心不需要 root。
2. 在中心前部署 HTTPS 反向代理，转发到 `127.0.0.1:8766`。客户端和采集端都验证服务器证书；不要使用跳过证书验证的方式。
3. 为每个采集点运行初始化脚本，例如：

```bash
.venv/bin/python scripts/bootstrap.py \
  --agent-id office-a --site-id guangzhou --network-id office-lan \
  --name '广州办公室' \
  --server-url https://tracegrid.example.com
```

4. 把 `.local/provision/office-a.json` 通过受控方式放到对应采集端的 `.local/worker.json`，使用该平台的 Python 环境及扫描工具，启动 `python -m tracegrid.worker`。采集机只需能访问中心 HTTPS 及允许检查的本地网络。
5. 后续添加身份后重启中心加载配置。Linux 采集端服务模板位于 Agent 项目 `deploy/tracegrid-collector.service`。高权限工具只在采集机按需要授权；模型密钥不下发给采集机。
6. 客户端设置 `TRACEGRID_SERVER_PROFILE` 指向私有 `client.json`。中心、Agent、客户端不要求放在同一台机器。

网络发现不等于远程系统配置审计。对每台主机做本机配置体检，需要该主机部署 Agent；当前尚未加入远程 SSH/WinRM 凭证审计。

扫描网络由 Agent 环境决定，不在配置中保存 CIDR 允许列表。旧配置的 `allowedScopes` 不再作为范围来源，状态接口的同名字段表示从最新网卡报告计算出的当前范围。执行前采集端重新读取本机网卡；若排队期间网络已经改变，明确记录未执行原因并释放任务队列。旧任务的目标和证据保持原值，需要对新网络创建新任务。当前扫描器支持私网 IPv4，单次地址数量限制仍适用。

## 数据迁移和恢复

旧客户端本地历史继续保留。中心可只读导入旧 Agent JSON：

```powershell
.venv\Scripts\python.exe scripts\import_legacy.py --source ..\AgentPlatformAgent\.local\data --agent-id local-agent
```

迁移重复执行不会重复导入，源文件和证据不会修改。旧执行中的任务变为只读归档，不自动重新扫描；新任务通过中心发起。已领取任务在采集端持久化，网络断开时保留记录，恢复后重传；中心重启不清空任务。

模型、客户端令牌、各 Agent 令牌、数据库及证据均留在 `.local/`。迁移项目时不要复制 `.venv`，并通过受控备份分别保存中心数据与采集点缓冲。

## 项目结构

```text
tracegrid_server/
  agent/           决策引擎、动作就绪策略、能力组合、隔离记忆
  domain/          范围、计划、站点身份与证据校验
  application/     派发、并行调度、控制和模型分析
  model/           Responses、意图路由、规划、下一步决策与证据解读
  storage/         SQLite 持久化
  transport/       客户端及采集端 HTTP 接口
scripts/           初始化、历史迁移及启动
deploy/            Linux 服务模板
docs/              版本化协议和部署约束
tests/             合成采集点与真实回环传输测试
```

[协议与恢复语义](docs/protocol-v1.md)。初版支持单个中心进程和多个采集点，使用独立访问令牌；尚未实现多用户角色、SSO、中心高可用和自动工具升级，不应当作这些功能已经具备。

## 验证

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

多采集点集成测试要求同级 Agent 源码，用注入的合成采集器与回环 HTTP 验证真实派发/回传，不扫描实际网络，也不调用真实模型。

真实联调可单独运行 `.venv/Scripts/python.exe scripts/smoke_center.py --agent-id <已登记Agent> --execute-diagnostic`，会调用已配置模型、让对应采集点执行主机信息命令并回传证据，由中心生成解读；不扫描网段。记录保留在 Git 忽略的 `.local/validation-center/`。
