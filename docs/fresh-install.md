# 从全新环境安装

仓库保存源码、锁定依赖、Skill、工具版本清单和构建脚本；`.local`、`.venv`、`node_modules` 与工具二进制由初始化或构建生成。其他人不需要开发机的密钥、历史记录或虚拟环境。

三个项目可放同级目录，运行时不要求共享源码。准备 Python 3.10+、Node.js 22.12+，构建 SDK 还需要 Go。以下初始化操作不会启动服务。

## Windows 本地联调

在 Agent 项目中运行：

```powershell
python scripts/setup.py --tools sdk
```

创建独立虚拟环境，并从 `go.mod/go.sum` 锁定的源码构建 Naabu/Nuclei SDK。Nmap 源码构建需要 CMake、Visual Studio 2022 C++ 工具链，使用 `--tools all`。只使用内置协议采集可选 `--tools none`。缺失工具明确跳过，不冒充已执行。

在 Server 项目中运行：

```powershell
python scripts/setup.py
.venv\Scripts\python.exe scripts/bootstrap.py --worker-profile ..\AgentPlatformAgent\.local\worker.json
```

初始化询问自己的中转 API Key，也支持 `OPENAI_API_KEY`。用 `--base-url`、`--model` 指定中转和模型；可加 `--no-model` 先部署。启动客户端后，在设置中保存中心地址、客户端令牌以及中转站模型配置，模型设置即时生效。模型未配置或不可用时任务暂停，不自动扫描。脚本生成随机独立令牌、中心 `.local/settings.json`、`.local/client.json` 和 Agent 的 `.local/worker.json`。重复初始化保留已有身份与配置。

在 Client 项目中运行：

```powershell
npm ci
npm run build
```

随后在三个终端分别启动：

```text
Server: .venv\Scripts\python.exe -m tracegrid_server
Agent:  .venv\Scripts\python.exe -m tracegrid.worker
Client: npm start
```

客户端默认读取同级 Server 的连接文件。不同目录或跨机器时，通过受控方式交付中心生成的客户端配置，并用 `TRACEGRID_SERVER_PROFILE` 指定它。每个 Agent 使用自己的身份文件，远程中心使用 HTTPS。

## Linux 和离线交付

Python 初始化命令使用 `python3 scripts/setup.py`，后续命令使用 `.venv/bin/python`。Agent 的 `--tools sdk` 构建 SDK，`--tools all` 还构建 Nmap/ZMap/Lynis；系统编译依赖见 Agent `tools/README.md`。正式部署可使用各自 `deploy/` 服务模板。

联网构建机可执行 Agent `scripts/package_agent.py --target <平台/架构>` 生成迁移包，携带该平台已构建的工具、数据和许可证。未构建的工具不会自动出现在迁移包中。目标机仍需 Python 和中心登记的身份；不复制虚拟环境、API Key 或历史任务。

无密钥配置模板在 Server `config/settings.example.json` 和 Agent `config/worker.example.json`。占位令牌不能直接用于生产，请用初始化脚本生成。

## 存储位置

| 位置 | 内容 | 交付方式 |
| --- | --- | --- |
| Server `.local/settings.json`、`.local/client.json` | 模型与通信配置 | 每次安装初始化，不进入 Git |
| Server `.local/data/` | 任务、Agent 最近上报和证据 | 运行生成，不进入 Git |
| Agent `.local/worker.json` | 中心登记的身份 | 中心生成，不进入 Git |
| Agent `.local/worker-data*`、`.local/data` | 采集记录和回传游标 | 运行生成，不进入 Git |
| Agent `.local/tools/` | 本机工具产物 | 源码构建或迁移包交付 |
| Agent `.local/build/`、`.local/sources/` | 编译缓存和下载源码 | 按需重新生成 |
| Client `%APPDATA%/honeyagent/Local Storage` | 桌面任务和对话缓存 | 运行生成，位于项目外 |

清历史不等于删除整个 `.local`。保留连接配置和工具可继续运行；全新安装由脚本重建，完全不依赖开发者的历史数据。

Windows 手动清理旧任务：先退出三个应用，在 Server 目录执行 `powershell -NoProfile -File scripts/clear-runtime-data.ps1` 预览，加 `-Execute` 清理三个同级项目的历史、日志、测试输出、编译缓存和旧迁移包。连接配置、登记令牌和已构建工具保留。客户端系统用户目录缓存另由 Client 中的 `node_modules/.bin/electron.cmd scripts/clear-history.cjs --confirm` 清理；该命令不会启动客户端窗口或删除独立凭据文件。清理历史是显式维护操作，正常启动不会执行。
