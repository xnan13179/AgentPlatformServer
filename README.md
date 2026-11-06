# AgentPlatformServer · TraceGrid 控制中心

控制中心承载 TraceGrid 智能体的决策层，负责需求理解、任务规划、逐步工具决策、采集点管理、集中证据与结果分析。`AgentPlatformClient` 只连接中心；各地点的 `AgentPlatformAgent` 主动连接中心并执行工具。同一套采集端代码可部署到多个地点。

Python 3.10+，当前服务仅使用标准库。任务与注册信息保存为私有 SQLite 数据库；接口使用带版本的 JSON 契约。中心不导入采集项目、不运行扫描工具。

首次拉取请按 [全新环境安装与离线交付](docs/fresh-install.md) 准备三个项目。`python scripts/setup.py` 创建虚拟环境，`scripts/bootstrap.py` 生成自己的私有配置，不依赖开发机 `.local`。无密钥配置模板位于 `config/`。

## 获取代码与环境

当前可部署代码在 `featureLou` 分支。全新环境先准备 Git、Python 3.10+；中心不需要 Node.js、Go 或扫描器。Windows 本地联调时，把 Client、Server、Agent 三个仓库放在同级目录。

```powershell
git clone --branch featureLou https://github.com/xnan13179/AgentPlatformServer.git
cd AgentPlatformServer
```

以下本地命令均在 Server 根目录执行。已有代码时先切换到 `featureLou`，保留自己的私有配置。

## Windows 本地部署

```powershell
python scripts/setup.py
.\.venv\Scripts\python.exe scripts\bootstrap.py --worker-profile ..\AgentPlatformAgent\.local\worker.json
.\.venv\Scripts\python.exe -m tracegrid_server
```

初始化时输入自己的中转 API Key；默认使用 `https://api.ovooo.cfd/v1`、Responses 协议和 `gpt-6.1-sol`。首次初始化可传 `--base-url https://你的中转地址/v1 --model 模型名称`，也可通过 `OPENAI_API_KEY` 提供密钥；暂不启用模型可加 `--no-model`。已有配置不会被这些参数覆盖，后续修改模型地址、名称或密钥请编辑 `.local/settings.json` 并重启中心。

脚本创建中心 `.local/settings.json`、客户端 `.local/client.json` 和同级 Agent `.local/worker.json`，通信令牌自动独立生成，不打印密钥。它们不上传 GitHub，由每个部署环境自行初始化。无需预先填写网段，范围由 Agent 上报的实际网卡和默认路由确定。本机从旧 Agent 迁移模型设置时可显式添加 `--import-agent-model`，原配置保留。

另一个终端启动采集端：

```powershell
cd ..\AgentPlatformAgent
python scripts/setup.py --tools sdk
.\.venv\Scripts\python.exe -m tracegrid.worker
```

客户端默认读取同级 Server 的 `.local/client.json`，启动 `npm run desktop`。新任务页只需检查连接、选择采集 Agent 与采集方式、选择默认 IP 或网段、填写检查需求；工具策略由后台安排。多选时，中心分别解析每个 Agent 的默认 IP/网段，生成可并行执行的独立任务。离线地点有历史网络信息时可排队等待，在线地点不受影响；从未上报网卡的 Agent 需先连接。“Agent 主机体检”始终检查所选采集点的部署主机。

Agent 的 SDK 构建需要 Go；只用内置协议可改为 `--tools none`，完整扫描工具构建见 [Agent 部署说明](https://github.com/xnan13179/AgentPlatformAgent/blob/featureLou/README.md)。三个进程在独立终端启动，顺序为 Server → Agent → Client。模块启动写作 `-m tracegrid_server`，不要写成目录路径 `-m .\tracegrid_server\`。

## Linux 服务部署

以下以 Debian/Ubuntu、systemd 和 `/opt/tracegrid-server` 为例。准备 Python 3.10+、`python3-venv`、Git；远程访问还需要域名、HTTPS 证书和 Nginx。系统依赖可通过发行版包管理器安装。

```bash
sudo apt-get update
sudo apt-get install python3 python3-venv git nginx
sudo git clone --branch featureLou https://github.com/xnan13179/AgentPlatformServer.git /opt/tracegrid-server
sudo useradd --system --user-group --home-dir /opt/tracegrid-server --shell /usr/sbin/nologin tracegrid
sudo chown -R tracegrid:tracegrid /opt/tracegrid-server
cd /opt/tracegrid-server
sudo -u tracegrid python3 scripts/setup.py
sudo -u tracegrid .venv/bin/python scripts/bootstrap.py \
  --agent-id office-a --site-id office-a --network-id office-lan \
  --server-url https://tracegrid.example.com
```

`tracegrid` 账号已存在时跳过 `useradd`；将示例域名替换为实际中心地址。初始化交互输入模型密钥，生成的文件属于服务账号。`.local/provision/office-a.json` 交付对应 Agent，`.local/client.json` 交付客户端；模型配置留在中心。

安装并启动随仓库提供的服务：

```bash
sudo install -m 644 deploy/tracegrid-server.service /etc/systemd/system/tracegrid-server.service
sudo systemctl daemon-reload
sudo systemctl enable --now tracegrid-server
sudo systemctl status tracegrid-server --no-pager
```

服务模板使用 `tracegrid` 账号、项目 `.venv` 和 `.local` 写目录；使用其他安装路径时同步修改模板中的 `WorkingDirectory`、`ExecStart`、`ReadWritePaths`。

远程连接必须经过 HTTPS。先准备域名对应的证书，再复制并编辑代理配置，填入实际域名和证书路径，保留上游 `127.0.0.1:8766`：

```bash
sudo install -m 644 deploy/nginx.conf.example /etc/nginx/conf.d/tracegrid.conf
sudoedit /etc/nginx/conf.d/tracegrid.conf
sudo nginx -t
sudo systemctl enable --now nginx
sudo systemctl reload nginx
```

中心默认仅监听回环端口 `8766`，由 Nginx 对外提供 `443`；部署主机的防火墙或云安全组需允许客户端与 Agent 访问 HTTPS。模型中转也需能从中心访问。诊断中心日志：`sudo journalctl -u tracegrid-server -n 100 --no-pager`。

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

中心只部署一套，每个网络地点部署一个或多个独立 Agent。为新采集点在中心目录执行，例如新增广州办公室：

```bash
sudo -u tracegrid .venv/bin/python scripts/bootstrap.py \
  --agent-id office-b --site-id guangzhou --network-id guangzhou-lan \
  --name '广州办公室' \
  --server-url https://tracegrid.example.com
```

上例使用新的 `office-b` 身份；已有身份对应的地点与网络不能改写。把生成的 `.local/provision/office-b.json` 放到该采集端 `.local/worker.json`，然后 `sudo systemctl restart tracegrid-server` 加载新身份。Agent 按其 README 创建本机环境并启动，主动访问中心 HTTPS，无需在 Agent 上开放入站控制端口。

客户端设置 `TRACEGRID_SERVER_PROFILE` 指向中心生成的私有 `client.json`。同一 Agent 身份同时只运行一个实例；不同地点使用独立 `agentId/siteId/networkId`。中心、Agent、客户端不要求部署在同一台机器，模型密钥仅保存在中心。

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
