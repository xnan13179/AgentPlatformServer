# 控制中心与采集 Agent 协议 v1

服务端实现与采集端分别独立发布，使用 JSON 契约通信，不在运行时导入对方项目。

## 身份与连接

- 客户端使用中心访问令牌；各 Agent 使用独立配置的采集令牌。两种身份不能互相调用接口。
- 站点 `siteId`、网络区域 `networkId`、采集点 `agentId` 由中心预配置，注册不能修改这些身份。扫描范围来自认证 Agent 上报的实际网卡 CIDR，不采用初始化时的静态列表。
- 远程连接使用 HTTPS 和操作系统证书信任链；HTTP 仅用于回环联调。采集端主动连接中心，不监听远程命令端口。
- `networkId` 表示一个实际的地址空间；同站点不同隔离网络应使用不同区域标识。资产显示身份为 `siteId/networkId:原始资产ID`，原始证据不改写。

## 客户端接口

| 方法 | 接口 | 用途 |
| --- | --- | --- |
| GET | `/v1/status` | 中心模型配置状态与采集点在线/能力清单，不返回密钥 |
| GET | `/v1/agents` | 站点、网络区域、Agent、当前网卡范围及最近心跳 |
| POST | `/v1/runs` | 传原有采集参数及 `agentIds`；返回首个任务及 `relatedRuns` |
| GET | `/v1/runs` | 恢复中心历史任务 |
| GET | `/v1/runs/{id}` | 任务最新 revision 快照 |
| POST | `/v1/runs/{id}/commands` | `pause/resume/cancel` |
| POST | `/v1/runs/{id}/chat` | 中心模型对话与后台派发 |

任务 `requestId` 为提交幂等键。同一提交生成一个 `groupId`，每个 Agent 一个独立任务。相同提交重试不重复执行，参数变化会被拒绝。网络模式可设置 `useAgentNetwork=true` 或 `useAgentAddress=true`，在各点独立解析并验证实际默认网段或 IP，两者不能同时为 true；派发始终包含明确、不可变的 CIDR。客户端可省略 ports/udpPorts/timeout/reverseDns，由中心规范化默认策略。

## 采集端接口

1. `POST /v1/agent/heartbeat`：上报实际网卡、工具能力、执行权限。中心以认证身份记录 `lastSeen`，超过 30 秒无心跳显示离线。
2. `POST /v1/agent/claim`：返回 `assignment` 或 null。派发含稳定任务 ID、执行请求、中心计划、租约令牌、控制版本和期望状态。同一 Agent 同时最多一个已领取任务；不同 Agent 并行。
3. `POST /v1/agent/runs/{id}/report`：传 `leaseToken` 和采集快照。中心确认 `ackRevision`，并返回 `desiredStatus` 与 `commandVersion`。已确认的操作和证据仅允许追加，不可覆盖、删除；旧 revision 幂等确认。
4. `POST /v1/agent/runs/{id}/decision`：逐步智能体编排专用，传相同租约与当前快照。中心先保存证据，再返回依赖已就绪的 `stepId/tool/reason/source/checkpoint`；相同检查点重试复用决策。`source` 区分 `model/fallback`。任务暂停或取消时返回 `deferred`。

新采集端在心跳中声明 `agentLoopVersion=1`，中心为其新网络任务派发 `agentLoop=true`。每项操作完成并保存后请求下一次决策，采集端重新校验就绪条件。未声明此能力的旧采集端仍执行原计划，已有任务保持兼容。

领取后先持久化任务再执行。断网时已经开始的工具保存本地结果；逐步模式在下一次决策不可达时暂停，旧计划模式继续既定步骤。恢复后重传，未收到终态确认前不丢弃任务。中心不会因暂时心跳超时把同一任务派给其他 Agent，避免重复扫描。执行器重启先暂停未结束记录，重新联系中心后按原游标恢复。

`desiredStatus` 控制原子操作之间的暂停与继续。取消必须保留正在执行的原子操作返回的最后证据，再上报终态。工具不适用/不存在时按原有工作流明确跳过。

状态返回 `scopeSource=agent-interfaces` 和从 `network.interfaces` 派生的 `allowedScopes`，不是从私有配置读取的白名单。采集端定期刷新网卡，并在实际启动/恢复任务前重新读取 OS 网卡；中心通过派发前校验，采集端通过执行前校验。换网后的旧任务不会自动改成新范围，执行前发现不匹配时回传失败及原始网络读数，并继续调度后续任务。

可向操作者展示的参数错误返回 HTTP 400、具体 `error` 和 `code`；例如 `NETWORK_UNAVAILABLE`、`SCOPE_NOT_ON_AGENT_NETWORK`。内部异常不向客户端暴露堆栈或配置。

失败的网络任务若已保存计划和采集租约，可通过 `resume` 重试未完成步骤。中心复用原任务、租约与证据确认版本，采集端按保存的原子游标继续，保留失败历史；已完成工具不重跑。同一采集点已有其他任务执行时，需等待其结束后重试。旧只读归档任务不能恢复执行。

## 数据与模型边界

中心存 SQLite，采集端保存本地 JSON 执行游标和待确认派发。生产初版使用单个中心进程；SQLite 数据库不能放到共享文件系统供多个中心进程并发调度。后续多实例需要数据库事务队列与租约仲裁。

中心负责任务规划、意图判断、证据驱动的下一步决策和结果解释；采集端运行请求 `analyze=false`，不需要模型密钥。中心不能把模型文本保存为工具验证结果，也不直接运行系统扫描命令。任务和决策保存短期状态；SQLite episode 保存按地点及范围隔离的历史执行摘要，不能用作本次证据。详见 [智能体架构](agent-architecture.md)。
