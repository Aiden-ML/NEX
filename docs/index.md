# NEX 文档

先完成本地安装和基础使用，再按需要接入模型、检索与业务服务。
当前项目用于开发、演示和功能验证；已知限制及未完成验收见开源准备清单。

## 使用 NEX

- [安装与运行](reproducibility.md#从公开源码安装)：环境、固定依赖与部署边界。
- [用户指南](user-guide.md)：账号、资料、对话、授权和协作的基本流程。
- [最小知识库示例](../examples/README.md)：不调用模型的注册、入库、检索与预览。
- [前端说明](../frontend/README.md)：连接后端、预览模式、本地目录和浏览器能力。
- [业务能力](business-capabilities.md)、[中国金融数据](china-finance.md)：配置与能力边界。

## 开发与维护

- [开发维护指南](development.md)：目录、检查、提交、数据和异常排查。
- [HTTP API 与授权边界](api.md)、[逐接口清单](api-endpoints.csv)：接入方式、错误与源码审查入口。
- [后端测试](../tests/README.md)、[前端测试](../frontend/tests/README.md)：测试发现与验证范围。
- [维护与原生验收脚本](../scripts/README.md)：各脚本的输入、依赖和写入范围。
- [数据中台](data-platform.md)、[采集连接](source-collection.md)、[Office 处理](office-cleaning.md)。
- [受管 PipesHub](managed-pipeshub.md)、[发布映射](pipeshub-publication.md)、[发布台账](publication-ledger.md)。
- [生产编排](../deploy/compose/README.md)、[生产验收](production-acceptance.md)。
- [贡献约定](../CONTRIBUTING.md)、[安全报告](../SECURITY.md)、[第三方许可](../THIRD_PARTY_NOTICES.md)。

## 评审与证据

- [开源准备清单](open-source-readiness.md)：当前专项状态和公开前要求。
- [功能验收](full-functional-acceptance.md)：真实浏览器操作的已测范围。
- [财报使用闭环](interview-closure-2026-12-03.md)、[面试补强](interview-readiness.md)。
- [面试演示步骤](interview-demo-runbook.md)、[源码答辩依据](interview-source-defense.md)。
- [长程任务验证](long-horizon-validation.md)、[向量质量记录](vector-quality-2026-12-02.md)。

带日期的记录描述当时的候选和证据，不能自动证明当前提交通过。
当前技术说明引用这些记录时，应保留候选版本、实际命令和未验证范围。
