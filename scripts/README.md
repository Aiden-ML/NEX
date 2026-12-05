# 维护与原生验收脚本

从仓库根目录运行 `uv run --no-sync python scripts/<脚本>.py`。先按[安装说明](../docs/reproducibility.md#从公开源码安装)准备固定依赖。
每个脚本的文件头和参数定义给出完整输入契约。本页帮助选择验收入口和确认外部依赖。
默认回归走[后端测试入口](../tests/README.md)。原生验收脚本按具体场景单独运行。

为写入、清理、回滚或中断恢复测试准备专用服务。提供租户、数据库、队列、存储桶或知识库配置时，先确认它们归本轮验收使用。
凭据按脚本要求通过标准输入、受控环境变量或忽略的配置文件提供。把输出中的候选版本、前置服务和通过范围写入证据记录。

## 数据平台与运行依赖

| 脚本 | 验收内容 | 准备与影响 |
| --- | --- | --- |
| [verify_data_file_pipeline.py](verify_data_file_pipeline.py) | PDF 上传、页码、原件校验和发布 | `--pdf` 指定本地合成资料，`--expected-text` 和 `--expected-page` 可核对已知页码。使用临时 SQLite 和进程内 API |
| [verify_data_access.py](verify_data_access.py) | 来源和文档授权、继承与拒绝 | 从标准输入读取空 PostgreSQL 和独立 Redis。创建合成数据 |
| [verify_data_catalog.py](verify_data_catalog.py) | 目录、版本、ACL 和质量状态 | 空 PostgreSQL、独立 Redis，运行进程内 API 和 SQL 索引 |
| [verify_data_intake_reliability.py](verify_data_intake_reliability.py) | 原生入库、会话恢复和队列投递 | 专用 PostgreSQL 和 Redis。创建唯一租户及流，并清理对应记录 |
| [verify_intake_dedup.py](verify_intake_dedup.py) | 同内容重复入库和并发去重 | 专用 PostgreSQL。创建唯一租户并清理对应记录 |
| [verify_data_outbox.py](verify_data_outbox.py) | 作业投递、重放、恢复和清理 | 空 PostgreSQL、独立 Redis。包含旧版本恢复夹具及受控子进程 |
| [verify_data_lifecycle.py](verify_data_lifecycle.py) | 生命周期、旧版迁移和 Worker 恢复 | 专用 PostgreSQL、Redis、Qdrant 和嵌入服务。会改写测试数据库的迁移状态 |
| [verify_data_production.py](verify_data_production.py) | 生产配置下的 API、Worker、采集、清洗和发布 | 空 PostgreSQL、独立 Redis、空 S3 桶、Data-Juicer 和专用 PipesHub 用户。会创建服务记录并启动本地子进程 |
| [verify_postgres_collection.py](verify_postgres_collection.py) | 从固定表或视图采集合成资料 | 可丢弃 PostgreSQL。账号需能创建测试 schema 和受限查询角色 |
| [verify_publication_storage.py](verify_publication_storage.py) | 发布台账、事务回滚和重启后读取 | 专用 PostgreSQL。创建唯一租户并清理其记录 |
| [verify_object_storage.py](verify_object_storage.py) | 原件对象写入、读回和隔离 | 专用 S3 兼容服务和存储桶。写入并清理合成对象 |
| [verify_remote_originals.py](verify_remote_originals.py) | 远程原件写入、清理和中断后恢复 | 空 PostgreSQL、独立 Redis Streams 和专用 S3 桶。使用 SQL 索引，包含合成故障夹具 |
| [verify_office_cleaning.py](verify_office_cleaning.py) | Office/CSV 上传、远程清洗和入库 | 空 PostgreSQL、独立 Redis 和事先启动的指定 Data-Juicer 网关 |
| [verify_remote_ocr.py](verify_remote_ocr.py) | 真实 OCR 和扫描件入库 | 已配置的 HTTPS OCR 服务、Pillow 和合成资料。会提交供应商请求 |
| [verify_embedding_api.py](verify_embedding_api.py) | 嵌入服务及向量维度 | `--config` 指定忽略的服务配置。请求可用额度取决于供应商 |

## 检索与 PipesHub

| 脚本 | 验收内容 | 准备与影响 |
| --- | --- | --- |
| [verify_managed_pipeshub.py](verify_managed_pipeshub.py) | PDF 入库、块发布、检索授权和恢复 | 启用块发布的专用 PipesHub 实例及测试账号。会写入测试记录，按模式检查恢复 |
| [verify_pipeshub_knowledge.py](verify_pipeshub_knowledge.py) | 知识库上传、索引及读者权限 | 专用 PipesHub 实例、所有者和读者账号。创建测试知识库及资料 |
| [verify_pipeshub_blocks.py](verify_pipeshub_blocks.py) | 块发布及知识库列表契约 | 专用 PipesHub API、连接器和测试账号。会创建测试资源 |
| [verify_pipeshub_business.py](verify_pipeshub_business.py) | 实际检索、授权和可选 Agent 调用 | 独立服务、两个已授权的合成记录。`--agent` 需要模型并消耗约定额度 |
| [verify_pipeshub_annual_report.py](verify_pipeshub_annual_report.py) | 已索引年报的检索、页码和认证业务调用 | 已索引年报、已知页码及普通账号。会创建一个研究会话并消耗配置的模型额度 |
| [verify_vector_http.py](verify_vector_http.py) | 实际回环 HTTP 与向量检索 | 已有基准运行目录、隔离 Qdrant 集合及本地嵌入服务。启动并停止专用 API |
| [verify_vector_agent.py](verify_vector_agent.py) | 本地 Agent 自主调用向量检索 | 已有向量基准、Qdrant 和免费本地模型。使用已有配置和收录的基准资料 |

## 财务、模型与长程任务

| 脚本 | 验收内容 | 准备与影响 |
| --- | --- | --- |
| [verify_china_financial_data.py](verify_china_financial_data.py) | 实际 A 股三表数据和标准化 | 可用 AKTools 服务及约定测试股票。读取财务数据 |
| [verify_china_financial_business.py](verify_china_financial_business.py) | 实际 A 股数据经过认证业务接口 | AKTools。使用 `--agent` 时还需模型配置并消耗对应额度 |
| [verify_china_peer_comparison.py](verify_china_peer_comparison.py) | 指定同行的同口径比较 | AKTools 和约定同行数据。使用 `--agent` 时还需模型配置 |
| [verify_business_agent.py](verify_business_agent.py) | 模型、Fast Agent 及工具调用链 | 标准输入提供模型连接。实际发起模型请求 |
| [verify_financial_agent.py](verify_financial_agent.py) | 原生财务方法编排及证据 | 配置财务数据服务及模型，实际调用两者 |
| [verify_financial_context.py](verify_financial_context.py) | 基于历史检索命中对比表头及模型答案 | 已归档的检索回执和明确选择的本地模型。读取记录并进行生成 |
| [verify_earnings_agent.py](verify_earnings_agent.py) | EPS 回退、认证接口和 Agent | 财务数据和模型环境配置。实际调用两类服务 |
| [verify_finrobot_runtime.py](verify_finrobot_runtime.py) | 原生 FinRobot 组装和指定业务流程 | 模型连接及对应数据源。按所选流程发起真实调用 |
| [verify_long_horizon.py](verify_long_horizon.py) | 合成任务的检查点和长程执行 | 受控模型连接。脚本限制执行窗口和工具次数 |
| [verify_runtime_composition.py](verify_runtime_composition.py) | 检索与财务工具在同一认证 Agent 调用中组合 | 已配置的模型、PipesHub 用户绑定和财务数据源 |

## 维护及评测

| 入口 | 职责 |
| --- | --- |
| [check_project.ps1](check_project.ps1) | 核对当前候选指纹。`-RunChecks` 执行后端回归及前端测试和构建 |
| [export_api_inventory.py](export_api_inventory.py) | 解析源码并更新 API 清单。`--check` 只核对生成结果 |
| [export_data_outbox_audit.py](export_data_outbox_audit.py) | 按操作员凭据导出单租户投递和血缘记录 |
| [archive_data_outbox.py](archive_data_outbox.py) | 预览或归档超期的旧投递尝试。归档操作会修改验收目标的数据 |
| [bootstrap_data_access.py](bootstrap_data_access.py) | 预览或为明确指定的历史资源补写权限政策。启用写入前先核对所有者及资源 |
| [benchmark_business_retrieval.py](benchmark_business_retrieval.py)、[benchmark_business_vectors.py](benchmark_business_vectors.py) | 按[冻结业务评测规程](../evals/business/README.md)验证 BM25 和本地向量对照 |
| [pilot_business_generation.py](pilot_business_generation.py) | 使用已有预算预留执行一次真实模型生成，依赖冻结输入和费用台账 |

`acceptance_blocks_reply.py`、`acceptance_network.py`、`acceptance_process_memory.py`、
`financial_checks.py` 和 `remote_original_faults.py` 是上述脚本的辅助模块。
测试或脚本会直接导入其中部分模块。移动入口时应同时核对导入、维护命令和带版本的证据链接。
