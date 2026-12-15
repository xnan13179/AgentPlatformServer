# AgentPlatformServer · TraceGrid 控制中心

控制中心承载 TraceGrid 智能体的决策层，负责需求理解、任务规划、逐步工具决策、采集点管理、集中证据与结果分析。`AgentPlatformClient` 只连接中心；各地点的 `AgentPlatformAgent` 主动连接中心并执行工具。同一套采集端代码可部署到多个地点。

Python 3.10+，当前服务仅使用标准库。任务与注册信息保存为私有 SQLite 数据库；接口使用带版本的 JSON 契约。中心不导入采集项目、不运行扫描工具。

客户端删除任务时，中心通过 `DELETE /v1/runs/{id}` 同步删除该任务的操作、证据、对话、决策记录和任务记忆。仅保留不含采集内容的删除标记，用于通知未完成的 Agent 任务停止，并拒绝旧快照恢复已删除记录。Agent 本机的历史文件不在此接口的清理范围内；连接正常时，客户端会按中心任务列表清除过期缓存。

资产类型识别、逐资产问题检查和全网汇总已接入本轮代码，具体范围与尚未实现的能力见 [资产问题体检实施说明](docs/vulnerability-assessment-plan.md)。

自主决策使用 `high` 推理强度和 16,384 输出上限；最终分析与对话使用设置中的推理强度。缺少有效模型决策时暂停并保留证据，不回退固定扫描计划。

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

初始化时输入自己的中转 API Key；默认使用 `https://api.ovooo.cfd/v1`、Responses 协议和 `gpt-6.1-sol`。首次初始化可传 `--base-url https://你的中转地址/v1 --model 模型名称`，也可通过 `OPENAI_API_KEY` 提供密钥。使用 `--no-model` 可先完成部署，随后在客户端“设置 → 智能体模型”填写接口基础地址、模型名称、推理强度与 API Key，先检查当前配置的连接与工具调用，成功后再保存生效（验证 5 分钟内有效；编辑参数后需重新检查）。没有可用模型时，任务在下一步决策处暂停，不执行扫描工具。

脚本创建中心 `.local/settings.json`、客户端 `.local/client.json` 和同级 Agent `.local/worker.json`，通信令牌自动独立生成，不打印密钥。它们不上传 GitHub，由每个部署环境自行初始化。无需预先填写网段，范围由 Agent 上报的实际网卡和默认路由确定。本机从旧 Agent 迁移模型设置时可显式添加 `--import-agent-model`，原配置保留。

另一个终端启动采集端：

```powershell
cd ..\AgentPlatformAgent
python scripts/setup.py --tools sdk
.\.venv\Scripts\python.exe -m tracegrid.worker
```

客户端默认读取同级 Server 的 `.local/client.json`，启动 `npm run desktop`。新任务页只需检查连接、选择采集 Agent 与采集方式、选择默认 IP 或网段、填写检查需求；工具策略由后台安排。多选时，中心分别解析每个 Agent 的默认 IP/网段，生成可并行执行的独立任务。离线地点有历史网络信息时可排队等待，在线地点不受影响；从未上报网卡的 Agent 需先连接。“Agent 主机体检”始终检查所选采集点的部署主机。

同一个 Agent 可同时执行多个会话的任务，不设置会话数量上限；每个任务独立保存进度、证据和控制状态，暂停或等待输入不会阻塞其他任务。工具自身的批次、速率和超时保持原有控制。升级时同时重启 Server 与 Agent；旧采集端沿用原领取方式。

域名任务已创建却一直等待采集点时，先确认运行中的 Agent 已重启加载更新。在线旧 Agent 若被现有租约阻挡，客户端会显示具体等待原因；重启 Agent 后继续领取已有任务，无需删除或重建。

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

新任务使用 `agentLoopVersion=3`，Server、Agent、Client 需一起更新并重启。旧任务保留原协议用于恢复；新任务不会回退固定扫描计划。

```text
用户目标 → AI 拆解子目标 → 选择工具 / 询问用户 / 结束
                         ↓             ↓
                    Agent 实际执行   聊天输入卡片
                         ↓             ↓
                     保存真实观测 ← 保存用户回答
                         └────→ AI 再判断下一步
```

每轮模型返回结构化动作。工具清单包含资源发现、服务识别、专项问题检查和证据汇总；AI 可以补查、更换工具、重复必要检查、调整子目标或结束，不强制补齐工具、TCP 前置或固定收尾顺序。公网域名任务还可按需并行查询 crt.sh、AlienVault OTX、HackerTarget、RapidDNS、Anubis、ThreatMiner、Wayback Machine；每个来源分别记录状态，解析地址只作为候选，不会自动拓展批准范围。当前轻度/深度字段仅保留兼容，均使用同一套检查，不影响工具选择、步骤、范围或执行强度。没有有效模型动作就不执行工具。

所有任务统一提供服务识别强度 7、Cookie、CORS、目录索引、Git/环境配置/适用诊断页暴露检查及 SMB/RDP 协议信息。`service_audit` 对 Redis、Memcached、MongoDB、Elasticsearch/OpenSearch、Docker 执行实际协议请求，检查无凭据元数据访问与访问控制；不读取业务记录或执行管理写操作。具体工具由 AI 根据目标和已有结果选择，不要求全部运行。Nmap TLS 检查使用业务域名 SNI，空脚本输出记为未完成。

模型每轮会看到逐资产、逐端口的有效专项结果与缺口；专项检查完成后立即更新资产报告，不依赖额外运行“暴露面汇总”。没有适用工具或有效证据时报告缺口，不承诺全量漏洞覆盖。

缺少必需信息时，任务保存问题与进度，客户端聊天显示选项和自由输入；通过 `POST /v1/runs/{id}/input` 回答后继续。普通聊天也可查询暂停原因、继续/暂停/取消，或调整检查重点、追加检查；模型调用对应工具后才改变真实任务状态。等待回答时，普通发言由模型区分回答、追问与修改要求，不会一律当作答案。新要求使后续决策重新读取上下文，当前原子检查先保存结果；超出原范围的新目标另建经过验证的追加任务。工具结果、用户回答、当前子目标与决策检查点保存在 SQLite，重启后可恢复。

外网检查可直接粘贴 HTTP/HTTPS 网址，也可输入域名、IPv4 或 CIDR。默认提供 160 个常见 TCP 端口，显式请求最多 1,024 个，网段分批处理；网址保留指定协议和端口，同时覆盖常见端口，不再只检查网址入口。域名由中心解析为具体 IPv4 任务并固定目标地址，采集端按域名发送 HTTP Host/TLS SNI。外网任务不执行内网 ARP/多播发现；DNS 多地址最多 16 个。当前不支持 IPv6。域名 Nuclei 尚无固定 IP 的虚拟主机适配，会明确跳过；具体工具可用性由 Agent 上报。

具体问题附检测事实、影响、修复步骤、复测方法和官方参考，区分实际确认的问题、待复核线索和未检查项。开放端口保留为暴露面信息，不能据此断言漏洞或整机安全。历史记忆按 Agent/地点/网络隔离，只用于安排检查；不作为本次证据。最终模型总结可以单独恢复，不重新扫描。

本轮复用现有 Python 执行器和 SQLite，不依赖 LangGraph、LangChain、向量库或外部 MCP。当前支持已注册工具，未实现任意新工具生成、远程凭证审计或自动修复。详见 [智能体架构](docs/agent-architecture.md)。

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

发现收尾由 AI 派发一次候选线索补充复核，逐条记录响应、无响应或受限结果。客户端分别展示这些终态；历史任务没有复核记录时明确标出，不补造结果。任务结束表示计划处理完毕，不意味着静默地址已被证明在线或离线。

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

对话使用有大小预算的结构化摘要，模型按资产或证据 ID 查询明细，完整采集记录保留在数据库中。不会截断 JSON 证据再发给模型。中转请求显式使用非流式 Responses，也兼容返回完整 `response.completed` 事件的中转站；超时、连接失败、HTTP 错误与格式错误分别提示。单次模型请求超时为 180 秒。

## 按资产问题编排体检

设备分类优先使用设备协议声明、Nmap 服务与系统指纹、SMB 身份及 IPP/设备发现信息。拓扑可按 Windows/Linux/Mac、数据库与 Web 服务、打印机、网络设备等细分类分组；智能体会看到身份不足的资产与可选识别工具，再决定是否补探。设备硬件身份和运行的服务角色分开记录，缺少依据时保留电脑主机默认分类，不根据单一端口猜型号。

任务执行过程中，聊天可查询现场状态、补充信息、调整检查重点、继续/暂停/取消，或针对新目标派发追加任务。模型必须调用实际工具才能改变状态；等待问题时，普通聊天不会自动当成答案，问题卡或明确回答才提交。新要求在当前原子批次保存结果后生效，并使旧的未执行决策失效。HTTP 5xx（包括 520）、超时等临时模型故障最多自动重试两次；仍失败时显示具体原因，已有采集证据保留。更新三个项目并重启后生效。

“问题”包括配置、证书、旧协议、信息暴露、访问控制与已支持的漏洞检测，不要求必须有 CVE。中心沿用现有观察 → 决策 → 工具执行 → 再规划流程；先取得资产/服务指纹，再由模型选择适用检查，最终依据实际结果分析影响与建议。Web 任务按需选择 Agent 的 `web_audit` 后，可检查受限数量的同源脚本凭据特征；只把脱敏后的类型与路径作为复核线索，绝不保存匹配值。

服务计划增加可选 `targets`，每项包含已观测的 `target`、`port` 和 `templateIds`。`nuclei_checks` 必须明确选择端点和采集端上报的规则 ID；其他工具可用空 `targets` 表示全部适用服务。采集端再次校验端点，模型不能编造目标。工具选择、执行结果和失败原因仍保存在原任务，不新增独立调度服务。

设备识别使用 `device_identity` 与 `nmap_smb_identity`；Nuclei 专项目录目前包含 Git 元数据、Web 目录索引、Spring 环境信息、PHP 诊断页四项项目规则。Nmap 专项检查输出按具体问题归一化；端口可达保留端口分析及待复核等级。未细分设备默认显示电脑主机，识别可信状态、无匹配、无权限和未覆盖均保留事实，不因任务完成而标为安全。

本轮不接入 Greenbone/OpenVAS，也不引入 Docker 或新的 MCP。升级时更新三个项目并按 Agent README 重建 Nuclei SDK，然后重启已有部署。完整范围及未实现能力见 [资产问题体检方案](docs/vulnerability-assessment-plan.md)。
