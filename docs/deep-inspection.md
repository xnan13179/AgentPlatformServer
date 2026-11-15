# 深入体检与发现覆盖

本次选型以开源工具的官方文档为依据。已实现的检查由中心 AI 根据实际发现结果选择，通过采集 Agent 运行；表中“已接入”不表示当前机器已安装、执行成功或已经完成现场验证。每次执行均保留工具证据、适用范围与失败原因。

## 已接入的服务原子检查

| 操作 | Nmap 固定脚本 | 检查内容 |
| --- | --- | --- |
| nmap_smb_audit | smb-protocols、smb2-security-mode | SMB 协议和签名协商 |
| nmap_ssh_audit | ssh2-enum-algos、ssh-hostkey | SSH 算法与主机公钥 |
| nmap_tls_audit | ssl-enum-ciphers、ssl-cert | TLS 协议、套件与证书 |
| nmap_database_audit | mysql-info、redis-info | MySQL 握手信息、Redis INFO 的访问暴露 |
| nmap_rdp_audit | rdp-enum-encryption | RDP 加密与身份验证协商 |
| nmap_smb_vuln | smb-vuln-ms17-010 | 指定 SMB 漏洞检测，保留命中候选，不执行漏洞利用 |

官方说明：[SMB 协议](https://nmap.org/nsedoc/scripts/smb-protocols.html)、[SMB 签名](https://nmap.org/nsedoc/scripts/smb2-security-mode.html)、[SSH 算法](https://nmap.org/nsedoc/scripts/ssh2-enum-algos.html)、[TLS 套件](https://nmap.org/nsedoc/scripts/ssl-enum-ciphers.html)、[MySQL](https://nmap.org/nsedoc/scripts/mysql-info.html)、[Redis](https://nmap.org/nsedoc/scripts/redis-info.html)、[RDP](https://nmap.org/nsedoc/scripts/rdp-enum-encryption.html)、[MS17-010](https://nmap.org/nsedoc/scripts/smb-vuln-ms17-010.html)。

Nmap 适配器只接收登记操作、已观测开放端口和任务范围内的单个目标，固定参数、限速、超时、无 Shell；不能由模型传入脚本 URL、任意模板或命令。XML 按地址、端口和脚本过滤，限制大小并拒绝实体声明。没有适用服务、脚本缺失、超时或输出为空都不能算检查通过。

TLS 套件枚举需要重复握手，官方分类同时含 discovery 与 intrusive；不把所有 NSE 都称为被动或无影响。范围限于用户发起的体检任务和已知服务。脚本命中、服务版本或端口可达都不直接证明漏洞已被利用，也不能据此生成攻击链或归因。

## 已有能力和后续选型

- 自有 HTTP/TLS/SSH 适配器：HTTP HEAD、安全响应头，证书信任、名称/IP 匹配和时效，以及 SSH 声明信息。
- [Nuclei](https://github.com/projectdiscovery/nuclei)：项目已接入 SDK 和嵌入的 HEAD 配置规则；当前未自动加载全量社区 CVE 模板。后续如接模板包，需锁定版本、检查影响与适用条件，并单独适配结果，不能宣称已经具备全量漏洞扫描。
- Lynis：已有 Linux 部署主机的可选审计适配。没有在目标部署 Agent 时，不把它当成远端主机配置检查。
- [Greenbone](https://greenbone.github.io/docs/latest/architecture.html)、[testssl.sh](https://github.com/testssl/testssl.sh)：可作为后续独立漏洞管理和 TLS 审计方案评估，当前未接入，不计入本次实际覆盖。

主机检查由 `hostTools` 上报 Windows/Linux 原子能力。AI 选择控制项，`HostActions` 一次执行一个项目，再将实际读数交给规则与 AI 解读。当前没有远程凭证 SSH/WinRM 基线、完整 CIS/STIG 或全量 CVE 数据库，不能仅凭端口列表声称所有资源已完成系统体检。

## 为什么不同电脑的发现数可能不同

同项目也可能受部署网卡、工具构建、权限/驱动、时间、路由、防火墙和网络响应影响。还应先统一计数：响应资源、仅有名称/缓存线索、采集视点不是同一种对象。没有另一轮逐项证据时，不把数量差异直接归因于漏扫，也不将更多数量视为更准确。

例如本地一份历史记录的 81 个图谱节点包含 65 个响应地址、15 条未确认线索和 1 个采集视点。该记录不能用于推断其他环境中 251 个结果的真伪或差异原因。新版分开显示计数，并保存任务网卡/权限/工具环境及逐路径记录供比较。

发现路径保持独立，不先按 Ping 筛选。Nmap TCP 发现允许一次重传；发现计划必须以一次 `response_verify` 收尾，由 AI 派发，以较长等待对已发现但尚未收到有效响应的线索独立复核 TCP、ICMP 和已授权 UDP；不重扫所有静默地址。每个地址保存“收到响应 / 复核无响应 / 复核受限”与证据引用。缺少记录时明确标为缺口，不能强制改成在线。Nmap `-Pn` 的 user-set、DNS 名称及可能来自缓存的 ARP 不能直接算多台独立在线设备。
