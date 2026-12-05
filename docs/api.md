# HTTP API 与授权边界

本页面向接入 NEX 的开发者。完整的方法、路径、处理函数、声明依赖和源码调用提示见
[接口清单](api-endpoints.csv)。请求字段、默认值和约束以同一版本的 OpenAPI 及输入模型为准。
本页及静态清单不代替逐接口安全验证。

## 连接与身份

主服务使用 `/v1` 路径前缀。浏览器通过同源 `/api/nex-session` 登录，
会话保存在 HttpOnly Cookie；业务请求经 `/api/nex-backend` 转发。
`POST /api/nex-session` 接收最多 8 KiB 的登录 JSON。超出上限返回 413。
代理只转发固定部署地址和允许的路径族，不接受客户端指定上游地址。
任务看板另经 `/api/nex-taskboard` 与受限桥接入口访问。

同源标签页收到登录或退出通知后会释放已绑定的本地目录，重新读取服务端会话。
浏览器在窗口重新获得焦点或恢复页面时也会检查会话。同一账号通过重查后可继续使用原目录。
密码登录及组织注册为每次会话分配独立编号，默认有效一小时。浏览器先向后端结束当前会话，再清除 Cookie。
同账号的其他密码会话继续有效。部署凭据及升级前签发的旧凭据仍按签名和到期时间校验。
前端和全部 API 实例切换到同一版本后，再向用户提供新版退出流程。
支持 Web Locks 的浏览器会按同源顺序执行登录和退出。退出请求必须携带当前显示会话的版本，
代理遇到版本缺失或不匹配时返回 409，工作台随后重查真实会话。升级前已打开的页面需要刷新。
未提供 Web Locks 的浏览器仍检查版本，并发请求的 Cookie 响应顺序仍有待验证。

`/api/nex-backend` 的读、写和下载也绑定页面显示的会话版本。版本与当前 Cookie 不匹配时，
代理返回 412，工作台释放本地目录并重查会话。原操作由用户在当前账号下重新发起。
独立任务看板使用自己的代理，见[任务面板](#任务面板)。

直接接入后端的客户端使用 `Authorization: Bearer <token>`。
组织代码用于注册或登录；业务请求中的租户和用户由服务端身份解析，不能靠请求体切换。
开发用 `X-Tenant-ID`、`X-User-ID` 模式可指定身份，只能用于可信本机环境，不能用于公开部署。
本地启动时显式指定回环地址：

```powershell
uv run --no-sync nex-rag-api --host 127.0.0.1 --port 8000
```

CLI 默认监听 `127.0.0.1`。需要接受其他主机连接的部署可显式设置 `--host` 或 `AGENTIC_RAG_HOST`。
容器入口已显式设置容器内的监听地址，外部访问由部署端口与反向代理配置控制。
默认生产 Nginx 入口只转发 `/v1/`、`/health/live` 和 `/health/ready`。指标及交互文档地址在入口返回 404。
生产配置要求 bearer、至少 32 字符密钥、明确的 CORS 白名单、PostgreSQL 和关闭文档。
这些启动校验不代替 TLS、入口访问策略、密钥保护和外部服务的网络隔离。
配置与安装见[可复现运行说明](reproducibility.md#从公开源码安装)。

开发环境开启文档时，FastAPI 注册 `/docs`、`/docs/oauth2-redirect`、`/redoc` 和 `/openapi.json`。
关闭文档会移除这四个路由。保持生产文档关闭。

[运行时路由回归](../tests/test_api_runtime_inventory.py)对照清单核对完整 bearer 配置、最小本机配置和独立清洗服务。
主 API 在完整配置下注册 205 个方法与路径绑定。身份依赖逐条核对至 `_principal` 或 `_evaluation_principal`，包括经管理员依赖间接调用的路径。
健康、注册和登录是明确的匿名入口。退出在处理函数内校验 bearer，清洗服务使用独立凭据。资源授权证据见各接口组。

## 认证、监控与独立服务

| 服务 | 方法与路径 | 调用方 | 用途与授权 |
| --- | --- | --- | --- |
| 主 API | `GET /health/live` | 部署探针 | 匿名读取存活状态，响应无业务记录 |
| 主 API | `GET /health/ready` | 部署探针、启动器 | 匿名检查存储、队列和索引就绪状态。失败返回 503 |
| 主 API | `POST /v1/auth/organizations` | 注册页面、HTTP 示例 | 匿名创建新组织及首位管理员。凭据字段采用专用输入模型 |
| 主 API | `POST /v1/auth/login` | 登录页面、HTTP 客户端 | 校验组织和账号密码后签发令牌。无效凭据返回 401 |
| 主 API | `DELETE /v1/auth/session` | 退出页面、HTTP 客户端 | 校验 bearer 并结束该密码会话 |
| 主 API | `GET /metrics` | Prometheus | 校验请求身份。默认部署在服务内网直连采集进程级指标，公网 HTTPS 入口返回 404 |
| Data-Juicer | `GET /health/ready` | 清洗服务探针 | 匿名读取独立清洗服务的就绪状态 |
| Data-Juicer | `POST /v1/clean` | NEX 远程清洗后端 | 验证清洗服务专用 bearer。限制输入字节和字符 |

主 API 的四个匿名入口属于明确的产品/运维入口。
退出按会话编号、租户和用户删除对应记录。对同一未到期凭据重复退出返回 204，
缺少、无效或已到期的凭据返回 401。部署凭据调用该接口返回 204，继续按其既有有效期使用。
后端暂时无法结束会话时，浏览器显示失败并保留 Cookie，供用户重试。
Data-Juicer 清洗入口未声明 `Depends`，但在读取正文前执行恒定时间令牌比较；
因此不能把“没有 Depends”直接解释成匿名可用。

## 业务接口与授权检查位置

下表列出接口用途和应追踪的服务边界。具体每个方法/路径仍需结合当前调用链核查，
不能仅凭目录名、前端按钮或这一张表断言资源隔离已验证。

| 路径族/模块 | 支持用途 | 身份之后的检查位置 |
| --- | --- | --- |
| `organization_accounts` | 组织账号列表、管理员创建普通账号 | `OrganizationAccounts._require_admin`，账号存储以当前租户查询 |
| `/v1/session`、`studio` | 当前身份、中台摘要与配置状态 | `Caller`；管理员摘要另经 `require_admin` |
| `workspace`、`personal_space` | 私人对话、分支、附件、待办、定时任务及个人文件 | `WorkspaceService`、个人空间存储；追踪当前租户、用户和对象归属 |
| `user_settings`、`workspace_notices` | 个人偏好、档案、真实用量和站内通知 | 当前账号范围；公开成员档案与私人设置分别处理 |
| `collaboration` | 组织成员、私聊申请、频道、消息与共享引用 | `Collaboration` 的成员资格、申请状态、对象访问和附件归属 |
| `enterprise_access` | 角色规则、申请审批、成员覆盖、服务及知识源授权 | `EnterpriseAccessService` 的管理员/申请人检查与租户事务；审批应修改实际授权 |
| `app`、`data_catalog`、`data_files` | 数据源注册、资料入库、版本、发布、重建与目录 | `DataPlatformService` 的资源 ACL、租户和版本归属；企业源创建另要求管理员 |
| `data_access` | 资源授权、撤权、文档继承规则 | `service.access` 的管理权限；直接撤权不自动删除来源继承权限 |
| `database_connections`、`semantic_models` | 数据库连接、固定视图/列查询和语义模型 | 来源 ACL、管理/查看角色及读前读后的授权；不接受任意客户端 SQL |
| `source_collection`、`source_sync` | 来源采集、同步计划及手动同步 | 来源管理/读取授权、固定连接配置及同步状态 |
| `models`、`mcp_services`、`skills`、`subagents`、`web_search` | 个人配置与企业服务使用 | 各服务的所有者、管理员、当前授权与配置修订检查；目录可见不等于可执行 |
| `business`、`long_horizon` | 能力执行、模型问答及长程任务 | 能力执行器、模型选择/授权、任务所有者及资源检查 |
| `evaluation*`、`data_governance`、`analytics` | 数据集、评测执行、观测和治理 | 评测身份依赖、管理员检查与当前租户数据；分析仅聚合当前组织 |
| `write_operations` | 待审批写入及审批决定 | `WriteOperations` 的申请人、审批人、当前授权和状态检查 |
| `taskboard` | 项目、议题、自动提取、执行队列及桥接 | `TaskboardGateway`、`TaskboardJobs` 的租户项目和对象授权；原服务独立存在 |

管理员评测依赖为 `app._evaluation_principal`：受管组织或配置管理员名单时要求管理员。
未受管、没有名单的旧本机模式行为不同，不能将其结果当作企业角色隔离证据。
声明 `principal_dependency` 的路由还需在应用组合处检查具体注入的依赖。

主要实现：[应用组合](../src/agentic_rag/api/app.py)、
[身份解析](../src/agentic_rag/runtime/auth.py)、
[数据库访问](../src/agentic_rag/runtime/database_connections.py)、
[组织分析](../src/agentic_rag/runtime/analytics.py)、
[看板桥接](../src/agentic_rag/api/taskboard.py)。

### 组织账号、设置、通知与运行摘要

工作台使用同源代理和会话 Cookie，直接调用使用 bearer。组织注册、登录、退出与成员账号接口在启用密码账号服务时注册。

| 方法与路径 | 调用方 | 用途和对象约束 |
| --- | --- | --- |
| `GET /v1/session` | 登录代理、HTTP 示例 | 返回当前身份、角色、组织代码及模型与任务能力状态。凭据由认证层持有 |
| `GET /v1/workspace/accounts` | 用户管理、模型与企业工具的成员选择器 | 当前组织管理员按账号名分页读取本组织成员。`limit` 为 1–100，默认 50。`offset` 默认 0。每项返回 `id`、`username`、`role` |
| `POST /v1/workspace/accounts` | 用户管理 | 当前组织管理员提交 `username` 和初始 `password`，创建本组织的普通成员。成功返回 201，重复账号返回 409 |
| `GET /v1/workspace/settings`、`PUT /v1/workspace/settings` | 账号与工作台设置 | 读取本人档案、偏好与 Agent 指令，或按当前 `revision` 保存设置。旧版本返回 409 |
| `GET /v1/workspace/member-profiles` | 成员选择器、授权和分析面板 | 读取同组织的成员显示字段。私人偏好与 Agent 指令只经本人设置接口返回 |
| `GET /v1/workspace/usage` | 个人用量页 | 按有效时区读取本人模型用量与执行汇总 |
| `GET /v1/workspace/notices` | 工作台通知菜单 | 读取本人最近 200 条站内通知及各条已读状态 |
| `POST /v1/workspace/notices/read-all`、`POST /v1/workspace/notices/{notice_id}/read` | 工作台通知菜单 | 确认本人全部或一条通知已读。确认成功返回 204 |
| `GET /v1/workspace/admin/analytics` | 组织分析页 | 管理员读取当前组织 7、30 或 90 天的汇总，可按本组织成员筛选。响应只含汇总指标 |
| `GET /v1/workspace/admin/data` | 数据中台概览 | 管理员读取本人有权访问的来源类别计数及资料目录首个页面 |
| `GET /v1/workspace/admin/data/runtime` | 数据中台运行配置 | 管理员查看配置的清洗和发布组件。此响应描述部署配置 |
| `POST /v1/workspace/admin/data/clean` | 数据治理清洗预览 | 管理员使用当前租户的清洗策略处理至多 20,000 字符的样本。预览不保存文档 |

账号列表和创建通过当前组织的持久化管理员角色授权。无凭据请求返回 401，普通成员调用返回 403。
账号写入的租户来自认证身份，输入模型拒绝调用者指定 `role`。
[组织账号回归](../tests/test_organization_accounts.py)覆盖管理员分页、同组织成员拒绝和另一组织的账号列表隔离。

### 业务能力和长程任务

业务和长程任务要求调用方经过身份校验。工作台经同源代理访问，也支持直接 bearer 客户端。
长程任务需要配置 `AGENTIC_RAG_LONG_HORIZON_DB_PATH` 和部署 Agent。任务与归档按租户和账号归属读取和更新。

| 方法与路径 | 调用方 | 用途和对象约束 |
| --- | --- | --- |
| `GET /v1/capabilities` | 业务工具页、运行验收 | 读取已注册能力的名称、说明和输入结构。资源权限在执行时检查 |
| `POST /v1/capabilities/{name}/execute` | 业务工具页、HTTP 示例与验收脚本 | 校验能力入参，并以当前认证身份执行。检索来源、外部服务或模型访问由相应能力检查 |
| `POST /v1/agent/chat` | 独立 HTTP 客户端、Agent 验收脚本 | 使用调用方可选的模型处理一条独立请求。工作台持久对话使用 `/v1/workspace/chats` |
| `POST /v1/agent/conversations` | 长程任务页 | 创建本人长程任务，保存目标和验收条件 |
| `GET /v1/agent/conversations/{task_id}` | 长程任务页 | 查看本人任务最新修订和候选结果引用 |
| `POST /v1/agent/conversations/{task_id}/run` | 长程任务页 | 按当前 `revision` 推进本人任务，单次运行 1 至 3 个执行窗口 |
| `POST /v1/agent/conversations/{task_id}/guidance` | 长程任务页 | 按当前 `revision` 为本人任务追加后续窗口可读取的指导 |
| `POST /v1/agent/conversations/{task_id}/review` | 长程任务页 | 任务所有者使用当前 `revision` 逐项确认验收条件，完成任务或继续执行 |
| `GET /v1/agent/conversations/{task_id}/archive` | HTTP 客户端、长程任务回归 | 按关键词查找本人任务归档。`query` 为 1–200 字符，返回至多 10 条归档引用 |
| `GET /v1/agent/conversations/{task_id}/archive/{entry_id}` | 长程任务页、验收脚本 | 按字符偏移读取本人任务的指定归档条目，每次最多 3500 字符 |

七个长程任务接口在 bearer 模式下收到匿名请求时返回 401。读取、推进、指导、评审和归档操作均核对任务的租户和所有者。
同组织管理员或不同组织内的同名账号访问他人任务时返回 404。归档条目还须属于 URL 中的任务。
[长程任务回归](../tests/test_long_horizon.py)覆盖这些拒绝路径、归档内容回读及拒绝后修订未变。推进与评审的成功流程使用本地模型替身验证。

### 企业权限接口

以下路径均以 `/v1/workspace/access` 为前缀，并使用服务端解析的当前组织和账号。
“用户管理”指后台的成员与岗位规则页面，“权限申请”指工作空间的申请和审批页面。
角色、成员、来源和申请列表接收 `limit`（1–100，默认 50）与 `offset`（默认 0）。

| 方法与路径 | 产品调用方 | 角色、对象与状态约束 |
| --- | --- | --- |
| `GET /services` | 用户管理 | 管理员读取当前组织的四类企业服务目录，返回类型、ID、名称和启用状态 |
| `GET /sources` | 权限申请、用户管理 | 已登录账号读取当前组织已上架的来源 ID、名称和类别。读取内容仍需来源授权 |
| `PUT /sources/{source_id}` | 工作空间的来源管理 | 当前组织内的来源所有者可上架。上架后其他成员可以提出申请 |
| `DELETE /sources/{source_id}` | 工作空间的来源管理 | 来源所有者或当前组织管理员可下架。下架撤销来源的企业派生授权 |
| `DELETE /sources/{source_id}/approvals/{user_id}` | 权限申请中的审批历史 | 当前组织管理员撤销指定成员对该来源的有效审批授权，保留审批记录 |
| `GET /roles` | 用户管理 | 管理员读取当前组织的岗位规则及其来源和服务引用 |
| `POST /roles` | 用户管理 | 管理员创建岗位规则，只能引用当前组织已上架的来源和企业服务目录中的条目 |
| `PUT /roles/{role_id}` | 用户管理 | 管理员更新当前组织岗位规则。省略 `service_refs` 或传 `null` 保留原服务引用，传空数组清空 |
| `DELETE /roles/{role_id}` | 用户管理 | 管理员删除当前组织的岗位规则，撤销该岗位派生的授权 |
| `GET /members` | 用户管理 | 管理员读取当前组织的岗位分配列表 |
| `PUT /members/{user_id}/role` | 用户管理 | 管理员为当前组织成员分配本组织岗位，`role_id: null` 清除分配 |
| `GET /members/{user_id}/overrides` | 用户管理 | 管理员读取当前组织成员的来源权限例外 |
| `PUT /members/{user_id}/overrides` | 用户管理 | 管理员更新当前组织成员在已上架来源上的指定例外。`inherit` 清除对应例外，省略的条目按原规则生效 |
| `GET /members/{user_id}/service-overrides` | 用户管理 | 管理员读取当前组织成员的服务权限例外 |
| `PUT /members/{user_id}/service-overrides` | 用户管理 | 管理员更新当前组织成员对企业服务目录中指定条目的权限例外。`inherit` 清除对应例外 |
| `GET /requests` | 权限申请 | 默认读取本人的申请。`inbox=true` 仅供管理员读取当前组织的审批列表 |
| `POST /requests` | 权限申请 | 已登录账号以本人身份申请当前组织已上架来源的只读访问 |
| `GET /requests/{request_id}` | 已保留的 HTTP API，当前页面从列表读取申请记录 | 仅申请人和同组织管理员可读。对其他身份返回 404 |
| `POST /requests/{request_id}/decision` | 权限申请的审批列表 | 同组织管理员审批他人的申请。同一事务保存决定并应用所选来源的只读授权 |

部分批准须选择申请来源的非空真子集。部分批准和拒绝都须填写 `note`。
原审批人重送相同决定会读回已保存记录，重复决定不会恢复已撤销的授权。冲突决定返回 409。
岗位调整和来源权限例外作用于企业派生授权。独立直接授权仍按资源访问规则处理。

授权实现在[企业权限服务](../src/agentic_rag/runtime/enterprise_access.py)。
现有后端回归覆盖[申请、岗位与撤权](../tests/test_workspace.py)、
[组织来源的只读授权与申请列表](../tests/test_workspace_source_scope.py)和[企业服务规则](../tests/test_enterprise_services.py)。

### 数据源与文档的直接授权

以下路径均以 `/v1/data` 为前缀。知识库和数据库的来源管理、文档详情共用
[成员授权面板](../frontend/components/workspace/ResourceGrants.tsx)。四个接口均要求调用者对当前组织内的目标资源拥有 `manager` 权限。
`resource_type` 取 `sources` 或 `documents`。文档路径传版本 ID，权限按逻辑文档生效，覆盖该文档的所有版本。

| 方法与路径 | 面板操作 | 效果 |
| --- | --- | --- |
| `GET /{resource_type}/{resource_id}/permissions` | 打开成员授权 | 返回资源政策、直接授权和最近的权限变更记录 |
| `PUT /{resource_type}/{resource_id}/permissions/{user_id}` | 保存成员权限 | 创建或更新直接授权。`role` 取 `reader`、`editor` 或 `manager`，返回 204 |
| `DELETE /{resource_type}/{resource_id}/permissions/{user_id}` | 撤销直接授权 | 删除指定账号的直接授权并记录操作，返回 204。岗位、审批与继承授权仍按各自规则生效 |
| `PATCH /documents/{version_id}/permissions` | 启用或关闭文档继承 | `inherit_from_source` 接收 JSON 布尔值，返回 204。现有直接授权仍然有效 |

在已注册组织，保存直接授权时使用接收人的本组织账号 ID。账号不存在或属于其他组织时返回 404，且不写入授权或审计记录。
未注册租户沿用部署方提供的账号 ID。资源所有权由服务端维护，这四个接口均不支持转移所有权。
关闭文档继承后，只通过来源访问文档的成员会失去该文档访问权限。

实现见[直接授权服务](../src/agentic_rag/data_platform/access.py)。
相关回归覆盖[管理角色、版本继承和撤权](../tests/test_data_access_api.py)以及[注册组织的接收人规则](../tests/test_workspace_source_scope.py)。

### 资料入库与处理

以下路径均以 `/v1/data` 为前缀，使用当前组织及调用者身份。`reader`、`editor` 和 `manager` 指对应资源的有效权限。
资料目录和历史版本均在分页前过滤不可见文档。`after_key` 用于目录向后翻页，`before_version` 用于历史版本向旧版本翻页。
每条目录或版本记录的 `can_edit` 表示当前调用者具有该文档的 `editor` 或 `manager` 权限。
处理和重试请求执行时仍将复查文档权限及作业状态。

| 方法与路径 | 调用方 | 授权和结果 |
| --- | --- | --- |
| `GET /sources` | 工作空间、数据中台、业务工具 | 返回调用者可读的来源及对应有效权限。企业派生只读授权隐藏连接地址和来源配置 |
| `POST /sources` | 工作空间、数据中台、HTTP 示例 | 已登录账号可创建个人来源。企业来源只允许组织管理员创建，并在同一事务内上架 |
| `POST /sources/{source_id}/collect` | 数据中台、数据库连接面板 | 来源 `editor` 可从服务端绑定的上游采集。采集前及入库时校验权限，返回 202 和作业 ID |
| `GET /sources/{source_id}/sync` | 数据中台同步管理 | 组织管理员还需具备该来源的 `manager` 权限。返回策略和最近 30 次尝试，可将超时的尝试标记为中断 |
| `PUT /sources/{source_id}/sync` | 数据中台同步管理 | 同上，须已有采集绑定。用 `revision` 检查并发变更，保存策略不触发执行 |
| `POST /sources/{source_id}/sync/run` | 数据中台同步管理 | 同上，触发手动同步并返回策略和尝试记录。已有执行时返回 409 |
| `GET /sources/{source_id}/delivery-backlog` | 运行监控、投递验收脚本 | 来源 `manager` 读取可见文档的投递汇总，无逐作业明细 |
| `GET /documents` | 工作空间、数据中台、业务工具 | 返回可读逻辑文档的最新版本目录，不返回原件或正文 |
| `POST /documents/file` | 工作空间、数据中台 | 来源 `editor` 上传原始字节。覆盖既有逻辑文档时还需文档编辑权。返回 202 和处理作业 ID |
| `POST /documents/text` | HTTP 示例、接入与验收脚本 | 认证后读取最多 25 MiB 的 JSON 请求体，超限返回 413。来源 `editor` 可以提交文本，覆盖时同样检查文档编辑权。返回 202 和当前作业状态 |
| `GET /documents/{version_id}` | 文档详情 | 文档 `reader` 读取版本详情和有效权限。响应省略 `cleaned_text` |
| `GET /documents/{version_id}/versions` | 文档详情 | 文档 `reader` 读取同一逻辑文档的版本元数据，采用当前权限 |
| `GET /documents/{version_id}/preview` | 文档预览、HTTP 示例 | 文档 `reader` 分页读取已发布版本的清洗文本。草稿和已删版本返回 409，响应禁止缓存 |
| `GET /documents/{version_id}/lineage` | 文档详情 | 文档 `reader` 读取该版本的处理事件 |
| `GET /documents/{version_id}/publication` | 文档详情 | 文档 `reader` 读取当前索引发布状态。无发布回执时返回 `null` |
| `POST /documents/{version_id}/process` | 资料目录、文档详情、HTTP 示例 | 文档 `editor` 执行该版本的处理作业。先验证编辑权，再校验 `job_id` 与版本及操作匹配。发布前再次检查编辑权 |
| `POST /documents/{version_id}/rebuild` | 文档详情 | 文档 `editor` 从保留原件建立新草稿和作业，返回 202 |
| `DELETE /documents/{version_id}` | 文档详情 | 文档 `editor` 将版本标记为已删并清除对应索引，成功返回 204。保留原件 |
| `GET /jobs/{job_id}` | 文档详情 | 对应文档的 `reader` 读取处理状态 |
| `POST /jobs/{job_id}/retry` | 资料目录、文档详情 | 对应文档的 `editor` 将可重试失败作业重新排队。启用队列时同时记录投递意图 |
| `GET /jobs/{job_id}/delivery` | 运行监控、投递验收脚本 | 对应文档的 `reader` 查看最新投递记录。手动作业可返回 `null` |
| `POST /jobs/{job_id}/delivery` | 投递恢复脚本 | 对应文档的 `editor` 为仍排队的草稿处理作业补建投递意图，须配置队列。同一执行次数复用已有意图 |
| `GET /uploads/{raw_object_id}` | 原件存储验收脚本 | 所属来源的 `manager` 查看上传和清理状态，响应省略存储对象键 |

同步接口只在启用数据库连接服务时注册。资料处理的 202 回执表示已接受，处理进度通过作业状态读取。
关于上传正文、任务状态、队列和原件保存，见[数据中台运行说明](data-platform.md)和[最小可运行示例](../examples/README.md)。

### 数据库连接与语义模型

以下路径均以 `/v1/data` 为前缀。服务配置密钥后注册这组接口。
请求使用当前组织和账号。查询始终访问来源配置中的 PostgreSQL 表或视图及列。

| 方法与路径 | 调用方 | 授权和结果 |
| --- | --- | --- |
| `GET /sources/{source_id}/connection` | 数据库连接面板、语义模型编辑页 | 来源 `manager` 读取连接配置。响应保留 `has_password` 并省略密码，禁止缓存 |
| `PUT /sources/{source_id}/connection` | 数据库连接面板 | 来源 `manager` 保存主机、数据库、表或视图、列和排序。省略 `password` 或传 `null` 保留原密码 |
| `POST /sources/{source_id}/connection/test` | 数据库连接面板 | 来源 `manager` 通过同一只读查询链路测试连接。响应返回列和行数，不包含行内容 |
| `POST /sources/{source_id}/query` | 数据库查询面板 | 来源 `reader` 可按已配置列做精确值过滤。`limit` 取 1–200，默认 50。`truncated` 表示展示行少于匹配行 |
| `GET /semantic-models` | 语义工作台 | 返回当前账号可读来源的模型定义。`can_manage` 表示账号拥有对应来源管理权 |
| `POST /semantic-models` | 语义工作台 | 来源 `manager` 创建模型。维度和指标只能引用来源已配置的列，返回 201 |
| `PUT /semantic-models/{model_id}` | 语义工作台 | 来源 `manager` 使用当前 `revision` 更新定义或启停模型。模型来源固定，版本冲突返回 409 |
| `POST /semantic-models/{model_id}/query` | 语义工作台 | 来源 `reader` 可查询启用的模型。结果基于完整的有界快照，数值指标以字符串保留精度 |

数据库行查询与语义聚合都使用校验字段时的连接版本。连接在捕获前或捕获期间变更时返回 409，客户端可重新发起查询。
语义模型的缓存最多复用 60 秒。读取缓存仍检查当前来源授权和连接、模型版本。`refresh: true` 请求重算。
如果完整快照超出连接限制，语义查询失败并返回错误。按结果窗口截取数据行的普通查询不适用于计算完整总额。

实现见[数据库连接](../src/agentic_rag/runtime/database_connections.py)和[语义模型](../src/agentic_rag/runtime/semantic_models.py)。
Agent 中的查询工具调用同一组服务。[独立数据库验收](../tests/test_database_connections.py)依赖一次性 PostgreSQL 实例。
[本地回归](../tests/test_data_capabilities.py)使用真实应用权限状态和合成查询结果，覆盖连接并发变更、撤权和缓存。

### 对话、个人空间和写入审批

下列路径以 `/v1/workspace` 为前缀。工作台经同源代理使用会话 Cookie，直接调用使用 bearer。
对话、附件、待办、定时任务及个人空间均按当前租户和账号持有。组织管理员访问自己的记录时适用同一规则。

| 方法与路径 | 调用方 | 用途和对象约束 |
| --- | --- | --- |
| `GET /chats`、`POST /chats` | 对话侧栏、新建对话 | 列出本人对话或创建空对话 |
| `GET /chats/{chat_id}`、`PUT /chats/{chat_id}`、`DELETE /chats/{chat_id}` | 对话与侧栏 | 读取、改名或删除本人对话。删除需要对话处于空闲状态，并移除其历史和附件 |
| `POST /chats/{chat_id}/branches` | 对话分支 | 以本人对话已结束的回合为锚点创建独立快照，复制截至该时点的历史和附件 |
| `GET /chats/{chat_id}/turns`、`POST /chats/{chat_id}/turns` | 对话 | 分页读取本人回合，或使用当前获准的模型、工具和资料执行新回合。运行中的对话拒绝重叠发送 |
| `POST /chats/{chat_id}/stop` | 对话停止按钮 | 请求停止本人对话中的当前回合。已完成工具动作不会回滚 |
| `GET /chats/{chat_id}/attachments`、`POST /chats/{chat_id}/attachments` | 对话附件 | 列出本人对话附件，或上传最多 2 MiB 的可读原件。上传前检查对话归属 |
| `GET /chats/{chat_id}/attachments/{file_id}` | 对话附件 | 下载归属于本人指定对话的附件原件 |
| `GET /chats/{chat_id}/operations`、`POST /chats/{chat_id}/operations/{operation_id}/decision` | 对话写入审批 | 本人读取最近 50 条操作，或对同一对话内的既有请求作决定。批准使用保存的参数并复核资源授权，重复决定只返回已有回执 |
| `GET /reference-documents` | 对话资料与频道分享选择器 | 列出当前账号可读取的已发布文档。资料实际使用时再次检查授权 |
| `GET /personal-space`、`PUT /personal-space` | 个人空间 | 读取本人目录，或按当前 `revision` 更新目录。更新在认证后读取最多 25 MiB JSON 和 5,000 个条目。文件条目引用本人已保存原件，版本冲突返回 409 |
| `GET /personal-space/files/{file_id}`、`PUT /personal-space/files/{file_id}` | 个人空间 | 下载或上传本人原件，上传上限 8 MiB。原件与可见目录分开保存 |
| `GET /todos`、`POST /todos` | 待办与日历 | 列出或新增本人待办。未完成的待办可保存提醒时间 |
| `GET /todos/{todo_id}`、`PUT /todos/{todo_id}`、`DELETE /todos/{todo_id}` | 待办、日历与通知 | 打开通知对应的本人待办，或更新、删除其记录 |
| `GET /automations`、`POST /automations` | 定时任务 | 列出或创建本人的定时任务，启用要求有可用模型和将来的执行时间 |
| `PUT /automations/{automation_id}`、`DELETE /automations/{automation_id}`、`GET /automations/{automation_id}/runs` | 定时任务 | 更新、删除或分页查看本人任务回执。调度使用任务所有者的当前模型权限 |

### 频道与私聊

下列路径以 `/v1/workspace/collaboration` 为前缀，由工作台频道页调用。
接口要求当前组织账号。频道数据要求会话成员身份，私聊内容还要求收件人接受申请。

| 方法与路径 | 用途和对象约束 |
| --- | --- |
| `GET /members` | 读取同租户最多 1,000 条公开成员资料。频道访问及创建时单独查询指定账号和成员关系 |
| `GET /channels`、`POST /channels` | 列出本人最近的频道及私聊，或创建同组织群组、发起私聊申请 |
| `POST /channels/{channel_id}/decision` | 待处理申请的指定收件人接受或拒绝。按申请 ID 返回本次决定 |
| `GET /channels/{channel_id}/messages`、`POST /channels/{channel_id}/messages` | 读取或发送活动会话中的消息。提及对象须为会话成员，附加文件须为发送人同会话的未发送草稿，同作者和 `nonce` 可重试 |
| `POST /channels/{channel_id}/files` | 向活动会话上传最多 8 MiB 的文件。读取请求正文前检查会话成员和私聊同意状态，保存时再检查一次 |
| `POST /channels/{channel_id}/shares` | 将本人有权读取的文件或资料复制为会话附件草稿。发送后成员可读取该副本，源资源授权沿用原规则 |
| `GET /channels/{channel_id}/files/{file_id}` | 活动会话成员下载已经发送的附件，未发送草稿限其所有者 |
| `GET /channels/{channel_id}/files/{file_id}/entries`、`GET /channels/{channel_id}/files/{file_id}/entries/{index}` | 使用相同的附件检查查看分享快照目录或读取其中一个条目 |

消息每页最多 50 条，按时间和消息 ID 升序返回。`before` 非空时，将其值和本页首条消息的
`id` 分别作为 `before` 和 `before_id` 读取更早一页。`before` 为空表示已到最早一页。

[协作回归](../tests/test_collaboration.py)覆盖私聊同意、附件草稿归属与分享副本。
[受管账号回归](../tests/test_organization_accounts.py)覆盖上传正文前拒绝未同意的私聊与外部租户。

### 工作空间模型和工具服务

下列路径以 `/v1/workspace` 为前缀。浏览器使用同源代理和会话 Cookie，直接调用使用 bearer。
企业模型、MCP、Subagent 和搜索引擎按当前租户解析分发名单、岗位及成员例外。成员显式拒绝优先于分发和岗位授权。
个人配置由本人管理，企业配置由当前组织管理员管理。企业 Skill 使用单独的成员分发名单。

| 方法与路径 | 调用方 | 用途和对象约束 |
| --- | --- | --- |
| `GET /models` | 模型设置 | 列出个人模型、当前租户的企业模型目录及已配置的部署模型。`can_use` 指示可用性，密钥由服务器保管 |
| `POST /models`、`PUT /models/{model_id}` | 模型设置 | 创建或修改连接。普通成员管理个人模型需组织策略允许。企业配置限管理员，更新需当前 `revision`，省略密钥保留已有值 |
| `GET /models/policy`、`PUT /models/policy` | 模型设置 | 读取当前租户的个人模型策略。修改要求当前组织管理员 |
| `GET /models/selection`、`PUT /models/selection` | 对话模型与模型设置、工具和评测配置 | 读取当前账号可用模型与默认选择，或保存有权使用的默认模型。已设默认模型撤权后返回不可用状态 |
| `GET /models/requests` | 模型设置 | 申请人读取本人申请，当前组织管理员读取组织申请队列 |
| `POST /models/{model_id}/requests` | 模型设置 | 申请使用当前租户已启用的企业模型。重复待处理申请返回 409 |
| `POST /models/requests/{request_id}/decision` | 模型设置审批 | 当前组织管理员处理待审批申请。批准时更新实际授权，决定已处理时返回 409 |
| `POST /models/{model_id}/test`、`POST /models/{model_id}/discover` | 模型设置 | 配置管理者测试指定模型或发现服务商模型列表。测试会实际发送一次请求，服务商可能计费 |
| `GET /mcp`、`GET /mcp/{service_id}` | 工具页、API 客户端 | 读取本人及当前受权的 MCP。可编辑配置仅对管理者返回，已保存凭据在配置中以占位符表示 |
| `POST /mcp/import`、`PUT /mcp/{service_id}` | MCP 配置页 | 导入选定作用域的配置，或用当前 `revision` 修改一项服务。作用域固定，企业分发由管理员设置 |
| `POST /mcp/{service_id}/connect` | 工具页 | 对已启用、当前获授权的 MCP 发现工具。响应包含 NEX 生成的 `requires_write_approval` |
| `POST /mcp/{service_id}/tools/{tool_name}/call` | 工具页、API 客户端 | 调用已授权服务中允许的精确工具名。手动调用的 `allow_write` 默认 `false`，对话工具执行走对话写入策略 |
| `GET /skills`、`GET /skills/{skill_id}` | Skill 页、API 客户端 | 读取本人或已分发的 `SKILL.md`。对话只使用当前账号有权访问且启用的指令 |
| `POST /skills`、`PUT /skills/{skill_id}` | Skill 页 | 导入或修改指令。个人 Skill 禁止分发，企业 Skill 由管理员管理。更新需当前 `revision` |
| `GET /subagents`、`GET /subagents/{subagent_id}` | 工具页、API 客户端 | 读取本人或获授权的 Subagent 定义。`can_run` 同时取决于启用状态和当前账号的模型权限 |
| `POST /subagents`、`PUT /subagents/{subagent_id}` | Subagent 配置页 | 保存当前作用域的定义。更新需当前 `revision`，指定模型须为管理者当前可用的模型 |
| `POST /subagents/{subagent_id}/runs` | 工具页 | 在当前账号权限下运行 Subagent 并保留回执。企业分发同时需要可用模型授权 |
| `GET /subagents/{subagent_id}/runs` | API 客户端 | 分页读取本人在仍可见的 Subagent 上执行的历史。默认 50 条，最多 100 条 |
| `GET /web-search`、`PUT /web-search` | 搜索设置 | 当前组织管理员读取或按 `revision` 替换租户搜索配置。密钥采用只写字段，默认引擎必须启用 |
| `POST /web-search/search` | 搜索设置、API 客户端 | 使用当前租户已启用且调用方获授权的引擎查询。省略 `engine_id` 使用租户默认引擎，返回最多 10 条结果 |

[企业服务回归](../tests/test_enterprise_services.py)覆盖岗位、分发、成员例外和服务执行期间撤权。
[MCP 与 Subagent 回归](../tests/test_workspace_tools.py)覆盖 MCP 协议、写入审批和 Subagent 的独立模型授权。

生产部署用 `AGENTIC_RAG_MCP_ALLOWED_ORIGINS` 指定 HTTP 和 SSE 服务的来源，按协议、主机和端口匹配。
空列表禁止这两类连接。导入、编辑、发现工具和调用工具均检查该策略，拒绝时返回 403。
列表和详情仍可显示已保存的服务。部署方从列表中移除来源并重启 API 后，已有服务也失去连接权限。
[MCP 来源回归](../tests/test_mcp_endpoints.py)覆盖生产默认值、请求发送前检查和已有配置的重新检查。

### 任务面板

下列路径以 `/v1/workspace/taskboard` 为前缀。连接模式使用 NEX 会话与固定的 Taskboard 服务地址。
前端面板经 `/api/nex-taskboard` 转发桥接请求，常规工作区代理转发 NEX 自动处理请求。
访问项目以当前租户的项目登记为准。项目内的议题和执行历史对该租户的账号可见，队列设置另检查管理权限。

| 方法与路径 | 调用方 | 用途和对象约束 |
| --- | --- | --- |
| `GET /projects` | 自动处理面板 | 列出当前租户已登记的项目 ID 与名称 |
| `POST /projects/import` | 管理员 API 客户端 | 导入运维通过 `AGENTIC_RAG_TASKBOARD_IMPORT_IDS` 允许的现有项目。已有租户归属的项目不能导入另一租户 |
| `GET /projects/{project_id}/issues` | 自动处理面板 | 列出当前租户指定项目的议题 ID、编号、标题和状态 |
| `GET /projects/{project_id}/runs` | 自动处理面板 | 返回指定项目最近 50 条 NEX 执行回执 |
| `GET /projects/{project_id}/policy`、`PUT /projects/{project_id}/policy` | 自动处理面板 | 已登记项目的成员可读或首次设置。后续由当前策略所有者或租户管理员修改，启用时需要调用方可用的模型。间隔 1 至 60 分钟 |
| `POST /issues/{task_id}/extract` | 自动处理面板 | 在当前调用方模型权限下，从已登记项目的议题生成子议题。同一未修改议题复用已有成功回执 |
| `POST /issues/{task_id}/execute` | 自动处理面板 | 在当前调用方模型权限下领取等待中的议题，保存结果并进入人工确认 |
| `GET /bridge/{path:path}`、`HEAD /bridge/{path:path}`、`POST /bridge/{path:path}`、`PUT /bridge/{path:path}`、`PATCH /bridge/{path:path}`、`DELETE /bridge/{path:path}` | 内嵌任务面板 | 提供允许的静态资源、项目和议题操作。后端在转发前检查路径及对象归属，操作人来自 NEX 会话。面板偏好按租户与账号保存 |

自动扫描使用领取租约时的当前策略。策略暂停或替换后，旧扫描不能再领取议题。已领取的执行可按原回执完成。
`AGENTIC_RAG_TASKBOARD_URL` 指定后端连接的固定 HTTP(S) 源，默认 `http://127.0.0.1:47823`。源地址只含协议、主机和端口。部署时将 Taskboard 源服务置于受控网络，浏览器使用 NEX 的认证入口。内嵌 HTML 与脚本在工作台同源运行，部署方需控制所用的 Taskboard 构建及其来源。
看板桥接要求工作台会话，写入还需要同源 `Origin`。无法识别的 `Origin`（包括浏览器为不透明来源发送的 `null`）返回 403。
[任务面板测试](../tests/test_taskboard_integration.py)包含 SQLite 策略回归，以及用一次性数据目录运行的上游集成测试。
运行后者需用 `NEX_TASKBOARD_TEST_ROOT` 指向已有 Taskboard 源码目录，测试模型使用固定的合成结果。

Windows Chrome 对 Taskboard `9d1446df3feefffee932ed6698eb1246dd93ee56` 的本机验收覆盖 NEX 密码登录、同源加载上游构建资源、显示测试项目及刷新后读取。生产入口配置和独立安全复核仍需各自的验证证据。

### 评测中台和数据治理

部署入口可路由以下业务接口。浏览器使用同源代理和会话 Cookie，直接调用使用 bearer。
受管组织的评测接口要求本组织管理员，任务、评测概览和数据治理另有管理员检查。
未受管且无管理员名单的旧本机模式，其余评测接口保留已识别调用方的租户内访问。

下表路径以 `/v1/evaluations` 为前缀。表中的 API 客户端指直接接入，无需工作台页面。

| 方法与路径 | 调用方 | 用途和对象约束 |
| --- | --- | --- |
| `GET /datasets`、`POST /datasets` | 评测数据集、评测任务 | 列出当前租户数据集及冻结状态，或创建明确的名称和版本。同租户同名同版本冲突返回 409 |
| `GET /datasets/{dataset_id}/cases`、`POST /datasets/{dataset_id}/cases` | 数据集与评测结果页面 | 读取当前租户指定数据集的用例，或向可编辑草稿添加用例。冻结后写入返回 409 |
| `PUT /datasets/{dataset_id}/cases/{case_id}` | 数据集编辑器 | 使用当前草稿 `revision` 修改属于该数据集的用例。冻结或版本冲突返回 409 |
| `POST /datasets/{dataset_id}/versions` | 数据集编辑器 | 复制当前租户的数据集。新版本号必须更高，且重新分配用例 ID |
| `GET /cases/{case_id}` | 评测任务的追踪详情 | 读取当前租户用例的题目和参考数据 |
| `POST /cases/{case_id}/execute` | API 客户端 | 用当前授权模型执行指定用例，保存执行追踪 |
| `POST /datasets/{dataset_id}/execute` | 数据集页面 | 用当前授权模型执行最多 5 个已保存用例，可选内联或预设门禁 |
| `GET /runs`、`GET /runs/{run_id}`、`GET /runs/{run_id}/results` | 评测结果与观测页面、API 客户端 | 读取可见的运行、详情或分页结果。按租户隔离，含私有 Trace 的运行限执行人查看 |
| `POST /runs`、`POST /traces` | API 客户端 | 对同租户可见追踪评分，或导入同租户共享追踪。显式指定的追踪须匹配数据集和目标版本。未指定时，选择当前账号可见的每个用例最近一次追踪 |
| `GET /traces/{trace_id}` | 评测结果、任务追踪详情 | 读取当前租户的共享导入追踪或调用者自己的执行追踪及步骤 |
| `GET /traces/{trace_id}/reviews`、`POST /traces/{trace_id}/reviews` | 追踪详情 | 读取或新增当前账号有权查看的追踪的人工评审。新评审的作者来自当前认证会话 |
| `GET /comparisons` | 评测运行比较页 | 比较当前账号可见的基线和候选运行，读取结果并计算差异 |
| `GET /presets/metrics`、`GET /presets/{kind}` | 门禁、评估器和提示词配置页 | 读取实现支持的指标，或读取当前租户对应类型的预设 |
| `POST /presets/prompt`、`POST /presets/gate`、`POST /presets/evaluator` | 提示词、门禁和评估器配置页 | 在当前租户新增版本。门禁引用的自定义评估器必须属于当前租户且已启用 |
| `PUT /presets/{kind}/{preset_id}` | 提示词、门禁和评估器配置页 | 启停当前租户指定类型和 ID 的预设。修改定义需另建版本 |
| `GET /tasks`、`POST /tasks`、`PUT /tasks/{task_id}` | 评测任务页面 | 读取或保存当前租户管理员任务。保存校验模型权限、数据集及启用的预设。更新使用当前 `revision`，成功后任务定义与数据集冻结一同提交 |
| `PUT /tasks/{task_id}/enabled`、`POST /tasks/{task_id}/execute`、`GET /tasks/{task_id}/attempts` | 评测任务页面 | 启停、运行或查看当前租户任务的执行回执。后台任务使用当前管理员和模型授权，每次最多执行 50 个用例 |
| `POST /tasks/{task_id}/ci-trigger`、`GET /tasks/{task_id}/ci-requests/{request_key}` | 评测任务页面、CI 客户端 | 提交或查询当前租户任务的构建回执。提交要求启用的 CI 任务、当前任务版本及已保存门禁。构建键与参数相同的同账号重试复用原回执 |

| 方法与路径 | 调用方 | 用途和对象约束 |
| --- | --- | --- |
| `GET /v1/workspace/admin/evaluations` | 评测概览 | 当前租户管理员读取数据集数量和当前账号可见的运行摘要 |
| `GET /v1/workspace/admin/data/governance`、`PUT /v1/workspace/admin/data/governance` | 数据治理页面 | 当前租户管理员读取附加脱敏规则与历史，或用当前 `revision` 原子保存规则和审计。仅接受两个固定的布尔开关 |
| `GET /v1/workspace/admin/data/governance/access-events` | 数据治理页面 | 当前租户管理员按事件时间和 ID 降序读取资源授权事件。每页最多 100 条，将 `next_cursor` 原样传为 `before` 读取下一页 |

[组织账号回归](../tests/test_organization_accounts.py)使用受管组织的真实密码会话核对匿名拒绝、成员拒绝、
管理员本租户访问及另一个租户的管理员无法读取用例。[评测任务回归](../tests/test_evaluation_ci.py)
核对失效任务保存的回滚和构建回执复用。[数据治理回归](../tests/test_data_governance.py)核对策略与审计按租户隔离，
并验证相同时间戳及 256 字符事件 ID 的分页。

## 请求、响应和错误

账号、模型、文件、授权等输入分别使用对应 API 模块的模型；不要假定所有接口接受同一组字段。
文件上传入口读取有界原始正文，具体类型、文件名和大小限制见 `data_files`、`workspace`、
`personal_space` 及各自调用的正文读取函数。不要向 JSON 接口发送 multipart 表单。

| 状态 | 常见含义与客户端处理 |
| --- | --- |
| 201 / 202 / 204 | 已创建 / 已接受任务 / 无响应正文；202 之后查询任务状态，不视为已经完成 |
| 400 / 413 / 415 / 422 | 请求头、大小、媒体类型或字段无效；按该接口约束修改后再提交 |
| 401 / 403 | 身份无效或无权操作；重新登录或申请相应授权 |
| 404 | 路由、记录不存在，或资源对当前身份不可见；不自动换身份重试 |
| 409 / 429 | 状态冲突或当前处理繁忙；刷新状态，按接口规则等待或重试 |
| 502 / 503 / 504 | 上游失败、未配置/不可用或超时；保留请求编号排查 |

部分错误为 `error`、`code`、`retryable`、`request_id` 等字段，
FastAPI 校验和显式 HTTP 错误也可能使用 `detail`；不要假定所有错误有同一正文结构。
不承诺任意 POST/审批/执行调用可安全重试。重试前先读取当前对象或任务状态，避免重复副作用。

最小可运行流程见[知识库 HTTP 示例](../examples/README.md)，覆盖注册、登录、
入库、发布、检索和预览，不要求模型密钥。不要在 URL、日志或报告中写入真实令牌和密码。

## 更新和审查接口清单

从仓库根目录执行：

```powershell
uv run --no-sync python scripts/export_api_inventory.py
uv run --no-sync python scripts/export_api_inventory.py --check
uv run --no-sync python -m unittest discover -s tests -p test_api_inventory.py -v
```

导出程序只解析源码，不导入应用、不读取运行配置、不启动服务。
当前主 API 有 205 个方法/路径绑定，包含 199 个装饰器声明和看板桥接的 6 个方法。
独立 Data-Juicer 另有 2 个绑定，总计 207 个。部分接口按配置注册。
框架生成的文档入口及前端代理方法不计入此 CSV。
上文表格逐项列出这 207 个绑定。`test_api_inventory.py` 对照源码导出的清单检查缺项、重复项和过时项。

`declared_dependencies` 是声明和别名信息；`direct_calls` 是处理函数正文中的属性调用，
包括条件分支，不是完整调用图。`frontend_literal_hints` 仅匹配前端路径常量/模板，
不推断拼接 URL、SDK、脚本和监控调用。空提示不是删除接口的依据。

审查每个接口时确认用途、真实调用方、部署开关、身份、角色、资源与租户检查，
再核对正反例、异常和状态变更。完整逐接口授权验证尚未完成，
当前进展与缺口见[工程化记录](engineering-review-2026-12-03.md)。
