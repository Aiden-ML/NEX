# PipesHub 发布边界：上游客户端验收

本批实现 `providers/pipeshub_knowledge.py`，封装真实 PipesHub 知识库、文件和 reader 权限 API。
本记录仅覆盖当批上游端口。后续增加了 [发布台账](publication-ledger.md) 与
[受管发布和检索配置](managed-pipeshub.md)，验收范围见各自记录。

## 当前能力

`PipesHubKnowledgeClient(base_url)` 接收明确 HTTP origin，HTTPS 验证证书。
每个方法要求调用方传入可信部署绑定的 PipesHub 用户 Token；客户端不保存 Token，
不转发平台 HMAC 身份，不允许 Agent 参数选择上游凭据或任意 URL。
注入的 HTTP pool 由调用方关闭，默认 pool 由客户端 `close()` 关闭。

| 方法 | 上游操作 | 结果与边界 |
| --- | --- | --- |
| `create_knowledge_base(token, name)` | `POST /api/v1/knowledgeBase` | 建立 Token 所属账号的私有 KB，返回 id；不创建用户或组织 |
| `get_knowledge_base(token, kb_id)` | `GET /api/v1/knowledgeBase/{id}` | 校验响应 id 与请求一致；403/404 保留为安全错误 |
| `upload_text(token, kb_id, filename, text)` | multipart `POST /api/v1/knowledgeBase/{id}/upload` | 只上传一个有界 UTF-8 `.txt`；返回 `UploadedRecord`，不代表索引完成 |
| `get_record(token, record_id)` | `GET /api/v1/knowledgeBase/record/{id}` | 校验 record id，可供编排层检查 `indexingStatus`、删除状态和来源 |
| `grant_reader` / `revoke_reader` | KB permissions POST/DELETE | 参数是上游 document-store user id，不是平台 id 或 graph id；仅授予 READER，不授予 OWNER/WRITER |
| `delete_record` / `delete_knowledge_base` | 指定资源 DELETE | 仅作用于明确 id；404 按幂等缺失处理，不批量删除或按名称清理 |

受信调用示例：

```python
client = PipesHubKnowledgeClient("https://pipeshub.internal")
try:
    kb_id = client.create_knowledge_base(owner_token, "NEX managed document")
    receipt = client.upload_text(owner_token, kb_id, "version-one.txt", cleaned_text)
    metadata = client.get_record(owner_token, receipt.record_id)
finally:
    client.close()
```

该示例没有自动重试或本地事务。创建 KB/上传响应丢失时，不要直接重跑示例；
持久编排必须先核对前一次操作结果及已有记录。

## 传输与上传语义

客户端禁止 URL 凭据、query、fragment、非 origin 路径和重定向；注入 pool 的默认 auth/query 不会覆盖请求。
单次 socket 超时为 30 秒，响应最多 4 MiB；没有全操作墙钟期限保证，也不自动重试 HTTP 写入。
文件名称只允许有界 ASCII `.txt`，文本非空且最多 2,000,000 字符。资源 id 不接受路径或控制字符。
错误仅含安全 code 及 `uncertain`，不返回提供方正文、凭据或源文本。

上传可能使用 JSON 回执或 SSE。本客户端校验单文件回执，拒绝失败标记、重复/错误 JSON 字段及资源错配。
SSE 必须有一项 `file:succeeded` 和最终 `done`，汇总必须是 total=1、succeeded=1、failed=0；
HTTP 200、心跳、文件失败、流中断或没有最终汇总均不能视为成功。
`UploadedRecord` 只确认上传/记录创建，编排仍需检查原生索引状态。

`KnowledgeApiError.uncertain=True` 表示写入可能已经产生外部副作用，
如已创建 KB/文件但响应丢失。它不提供重试幂等保证，更不构成跨数据库/索引事务。
reader 撤销只移除显式用户授权；若用户仍从团队获得访问权，不能据此承诺全部撤权。
上游 OWNER、原生账号或直接调用 PipesHub 的用户仍受其原生权限控制。

## 真实实例验证

本批复用已有镜像 `sha256:afe697d596d39cc1c840e1196e264e72ac776ca0be72445bf2f8fb11d8b46839`
及原有专用测试数据卷，启动 API、connectors、Mongo、Neo4j、Redis、Qdrant。
没有启动 query/indexing、Docling、本地 embedding 或模型服务，也没有拉取/构建镜像。
只新建随机私有 KB 和合成文本，验证另一真实账号的拒绝→reader 授权→可读→撤权→再次拒绝，
以及记录读取和删除；最后删除仅本批新建的 KB，移除本批临时容器，保留原有卷及其他项目容器。

`scripts/verify_pipeshub_knowledge.py` 从 stdin 接收：

```json
{
  "base_url": "https://pipeshub.internal",
  "owner_token": "<部署凭据>",
  "reader_token": "<不同真实账号的部署凭据>",
  "reader_user_id": "<上游 document-store user id>"
}
```

只用于操作员选定的隔离测试实例。它创建一个随机 KB/文件，在失败时也尝试定向删除该 KB；
不会配置用户、操作 Docker、遍历或删除已有 KB。通过退出 0，失败退出 1，输出仅含检查与计数/错误类型。
本批测试覆盖实际 HTTP API 和原生权限；没有执行检索、模型、Embedding 或索引就绪验收。
完整证据见 [PipesHub 知识客户端验收](evidence/pipeshub-knowledge-2026-11-28.json)。
源码与安装 wheel 的 604 项测试通过，其中新增 14 项客户端传输/失败契约测试；
173 个 Python 文件的 lint/格式、构建、依赖兼容性与已配置密钥排除检查通过。

本次只运行知识库 API 的服务已观测到约 2 GiB 合计容器内存样本；这不是峰值或完整检索容量。
完整 PipesHub 服务仍可放在远端服务器，本地平台只通过 API 连接。
本批不据此宣称其符合笔记本整个平台容量目标。

## 继续实施

1. 建立租户、逻辑文档、版本/分块与 KB/record 的持久映射，以及绑定到明确原生账号的身份桥。
2. 写入前记录意图；处理未知结果、部分上传、索引未完成、重启恢复和原件/引用映射。
3. 将本地授权的继承、授予、撤销及删除同步到原生资源，并提供可检查的同步状态。
4. 检索结果必须根据本地当前授权、发布状态、删除墓碑及已登记记录再次校验，保留引用位置。
5. 用相同候选验证上传→原生索引→真实 `rag_search`、跨租户拒绝、撤权与删除后不可检索。

以上仍是原数据中台目标中的未完成工作，没有通过这次客户端验收被替换或缩减。
