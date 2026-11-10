# AgentPlatformServer · TraceGrid 控制中心

控制中心承载 TraceGrid 智能体的决策层，负责需求理解、任务规划、逐步工具决策、采集点管理、集中证据与结果分析。`AgentPlatformClient` 只连接中心；各地点的 `AgentPlatformAgent` 主动连接中心并执行工具。同一套采集端代码可部署到多个地点。

Python 3.10+，当前服务仅使用标准库。任务与注册信息保存为私有 SQLite 数据库；接口使用带版本的 JSON 契约。中心不导入采集项目、不运行扫描工具。

资产类型识别、逐资产问题检查和全网汇总已接入本轮代码，具体范围与尚未实现的能力见 [资产问题体检实施说明](docs/vulnerability-assessment-plan.md)。

首次拉取请按 [全新环境安装与离线交付](docs/fresh-install.md) 准备三个项目。`python scripts/setup.py` 创建虚拟环境，`scripts/bootstrap.py` 生成自己的私有配置，不依赖开发机 `.local`。无密钥配置模板位于 `config/`。

本分支是 `feat/yunfan`。任务记录在本机 `.local/data/control.db`，网页关掉后再打开，只要这个库还在、中心进程重新拉起，已完成的扫描结果还能查看。`.local/` 里的模型密钥、通信令牌和数据库不要提交。

## macOS 上和网页、采集端一起拉起

三个仓库放在同级目录，都检出 `feat/yunfan`。需要 Python 3.10 以上。中心不运行 Nmap，Nmap 装在采集端那台机器上。

```sh
git clone --branch feat/yunfan https://github.com/xnan13179/AgentPlatformServer.git
cd AgentPlatformServer
python3 scripts/setup.py
.venv/bin/python scripts/bootstrap.py --worker-profile ../AgentPlatformAgent/.local/worker.json
```

初始化时输入自己的模型密钥，也可以先用 `--no-model` 把中心和采集端配置生成出来。密钥写进 `.local/settings.json`。没有密钥、又要先把发现和体检跑起来时，启动命令加上：

```sh
TRACEGRID_BASELINE_WITHOUT_MODEL=1 .venv/bin/python -m tracegrid_server
```

这个变量只影响带上它的那一个进程。它让网络任务在模型未配置时使用仓库里的内置顺序，也让模型没有返回有效下一步时继续执行计划里已经排好的那一项。采集端必须用同一个变量启动，才会接受这种内置计划。配好密钥并且希望每一步都由模型决定时，启动中心和采集端都不要加这个变量。

中心监听 `http://127.0.0.1:8766`。这个地址只给本机代理和采集端调用，不要用浏览器直接打开。接着按采集端 README 启动采集进程，再在网页仓库执行 `npm run dev:scan`，用 `http://127.0.0.1:5182` 打开任务页。

## 获取代码与环境

Windows 与 Linux 服务部署沿用下面的步骤，克隆时使用本分支 `feat/yunfan`。全新环境先准备 Git、Python 3.10+；中心不需要 Node.js、Go 或扫描器。Windows 本地联调时，把 Client、Server、Agent 三个仓库放在同级目录。

```powershell
git clone --branch feat/yunfan https://github.com/xnan13179/AgentPlatformServer.git
cd AgentPlatformServer
```

以下本地命令均在 Server 根目录执行。已有代码时先切换到 `feat/yunfan`，保留自己的私有配置。

## Windows 本地部署

```powershell
python scripts/setup.py
.\.venv\Scripts\python.exe scripts\bootstrap.py --worker-profile ..\AgentPlatformAgent\.local\worker.json
.\.venv\Scripts\python.exe -m tracegrid_server
```

初始化时输入自己的中转 API Key；默认使用 `https://api.ovooo.cfd/v1`、Responses 协议和 `gpt-6.1-sol`。首次初始化可传 `--base-url https://你的中转地址/v1 --model 模型名称`，也可通过 `OPENAI_API_KEY` 提供密钥。使用 `--no-model` 可先完成部署，随后在客户端“设置 → 智能体模型”填写接口基础地址、模型名称、推理强度与 API Key，先检查当前配置的连接与工具调用，成功后再保存生效（验证 5 分钟内有效；编辑参数后需重新检查）。没有可用模型时，新任务停在规划阶段，不派发扫描。本分支若启动时设置了 `TRACEGRID_BASELINE_WITHOUT_MODEL=1`，网络任务改为按内置顺序执行，见上面的 macOS 拉起说明。

脚本创建中心 `.local/settings.json`、客户端 `.local/client.json` 和同级 Agent `.local/worker.json`，通信令牌自动独立生成，不打印密钥。它们不上传 GitHub，由每个部署环境自行初始化。无需预先填写网段，范围由 Agent 上报的实际网卡和默认路由确定。本机从旧 Agent 迁移模型设置时可显式添加 `--import-agent-model`，原配置保留。

另一个终端启动采集端：

```powershell
cd ..\AgentPlatformAgent
python scripts/setup.py --tools sdk
.\.venv\Scripts\python.exe -m tracegrid.worker
```

客户端默认读取同级 Server 的 `.local/client.json`，启动 `npm run desktop`。新任务页只需检查连接、选择采集 Agent 与采集方式、选择默认 IP 或网段、填写检查需求；工具策略由后台安排。多选时，中心分别解析每个 Agent 的默认 IP/网段，生成可并行执行的独立任务。离线地点有历史网络信息时可排队等待，在线地点不受影响；从未上报网卡的 Agent 需先连接。“Agent 主机体检”始终检查所选采集点的部署主机。

Agent 的 SDK 构建需要 Go；只用内置协议可改为 `--tools none`，完整扫描工具构建见 [Agent 部署说明](https://github.com/xnan13179/AgentPlatformAgent/blob/feat/yunfan/README.md)。三个进程在独立终端启动，顺序为 Server → Agent → Client。模块启动写作 `-m tracegrid_server`，不要写成目录路径 `-m .\tracegrid_server\`。

## Linux 服务部署

以下以 Debian/Ubuntu、systemd 和 `/opt/tracegrid-server` 为例。准备 Python 3.10+、`python3-venv`、Git；远程访问还需要域名、HTTPS 证书和 Nginx。系统依赖可通过发行版包管理器安装。

```bash
sudo apt-get update
sudo apt-get install python3 python3-venv git nginx
sudo git clone --branch feat/yunfan https://github.com/xnan13179/AgentPlatformServer.git /opt/tracegrid-server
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

新版本采集端通过心跳声明 `agentLoopVersion=2`，同时上报网络工具和主机原子检查能力。AI 先拆解目标并提交结构化计划，再在每项操作后读取证据，结合可用工具与同地点历史摘要选择下一项。网络发现结束后，AI 根据真实结果规划服务体检；每项服务结果回传后再次调整剩余检查。采集端重新核对选择、依赖和目标后执行，最终由 AI 解读实际证据并给出结果。公开执行依据、检查点、工具证据均持久化；相同检查点重试复用模型决策。

- 短期状态：任务目标、计划、步骤结果、证据和决策记录。中心重启后继续读取保存的检查点。
- 长期记忆：SQLite 中按 Agent、地点、网络及任务范围隔离的执行摘要，最近三条供决策参考。只记工具覆盖与结果状态，不把历史结果当作本次证据；当前没有向量检索。
- 内置能力组合：资源发现、服务识别与体检、风险复核，映射到独立工具操作；主机模式由模型选择 Windows/Linux 的单项检查，每次决策只授权一项工具。
- 模型缺失、接口失败或返回非法动作时暂停，保留证据。默认不使用固定扫描回退。本分支在 `TRACEGRID_BASELINE_WITHOUT_MODEL=1` 下，网络任务会改走已经排好的内置计划。修复设置后点击继续，从规划、下一步决策或结果分析的阻塞位置恢复。
- 最终 AI 总结遇到超时、连接中断、限流或临时服务故障时最多自动重试两次，仅重新分析已有证据，不重新扫描。无效密钥、无效响应、输出长度上限等问题会保留具体错误并显示“AI 总结待重试”。只读证据查询最多进行四轮，随后单独生成总结，避免查询完证据却没有文字结论。
- 工具不支持、不适用或超时时记录原因；后续步骤仍由 AI 决定。未知与跳过不算通过。

当前是项目自建的受控智能体：模型负责拆解、编排、工具选择、观察后的剩余计划调整和最终分析；代码负责执行、持久化及范围约束。独立发现的最低覆盖策略由领域层保留，AI 不能用 Ping 结果删掉其他发现路径。当前不生成任意新工具、不执行模型自由 Shell，也不自动修改主机配置。现有工具可直接调用，因此没有额外引入 MCP 服务。详见 [智能体架构](docs/agent-architecture.md) 和 [深入体检能力与工具调研](docs/deep-inspection.md)。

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

“问题”包括配置、证书、旧协议、信息暴露、访问控制与已支持的漏洞检测，不要求必须有 CVE。中心沿用现有观察 → 决策 → 工具执行 → 再规划流程；先取得资产/服务指纹，再由模型选择适用检查，最终依据实际结果分析影响与建议。

服务计划增加可选 `targets`，每项包含已观测的 `target`、`port` 和 `templateIds`。`nuclei_checks` 必须明确选择端点和采集端上报的规则 ID；其他工具可用空 `targets` 表示全部适用服务。采集端再次校验端点，模型不能编造目标。工具选择、执行结果和失败原因仍保存在原任务，不新增独立调度服务。

设备识别使用 `device_identity` 与 `nmap_smb_identity`；Nuclei 专项目录目前包含 Git 元数据、Web 目录索引、Spring 环境信息、PHP 诊断页四项项目规则。Nmap 专项检查输出按具体问题归一化；端口可达保留端口分析及待复核等级。未细分设备默认显示电脑主机，识别可信状态、无匹配、无权限和未覆盖均保留事实，不因任务完成而标为安全。

本轮不接入 Greenbone/OpenVAS，也不引入 Docker 或新的 MCP。升级时更新三个项目并按 Agent README 重建 Nuclei SDK，然后重启已有部署。完整范围及未实现能力见 [资产问题体检方案](docs/vulnerability-assessment-plan.md)。
