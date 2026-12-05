# 参与贡献

先阅读 [README](README.md)、[可复现运行说明](docs/reproducibility.md) 和
[开源准备清单](docs/open-source-readiness.md)。项目目前面向本地开发和功能验证。
提交缺陷时说明复现步骤、预期结果、实际结果及脱敏日志。

## 开发与检查

后端使用 Python 3.12+ 和 `uv.lock`。前端使用 `frontend/.nvmrc` 与
`frontend/package.json` 固定的 Node.js 和 pnpm 版本。Git 用于获取固定的公共 FinRobot 依赖。

```powershell
uv sync --locked
uv run --no-sync python -m unittest discover -s tests -v
uv tool run --from ruff==0.17.6 ruff check src tests scripts examples
uv tool run --from ruff==0.17.6 ruff format --check src tests scripts examples
```

在 `frontend` 目录执行：

```powershell
pnpm install --frozen-lockfile
pnpm test
pnpm build
```

外部服务测试可能按其前置配置跳过。报告实际通过数和跳过范围；
代码检查通过不代表真实模型答案或所有外部服务通过验收。
修改锁文件时使用对应包管理器，生成文件从源文件重新生成。
后端测试放在 `tests`，前端测试放在 `frontend/tests`；可运行示例放在 `examples`。
目录职责、排查和维护步骤见[开发维护指南](docs/development.md)。

## 提交与评审

日常任务从 `dev` 建立 `<type>/-<kebab-case>` 分支，通过 PR 合入 `dev`。
`main` 用于发布、hotfix 和生产回滚。一个提交表达一个意图，使用
`<type>(<scope>): <subject>`，subject 不超过 50 字符。

PR 说明问题、改动后的行为、验证结果和未验证范围，使用 `Refs #123` 引用相关 Issue。
开发中保持 Draft，自查 diff、同步目标分支并通过相关检查后再请求评审。
日常 PR 尽量少于 400 行。功能改动与无关格式化分开。
遵守仓库约定，先读调用方和测试，复用已有实现，保持范围外的接口行为。

## 数据与许可

不要提交密钥、真实密码、会话、运行数据库、客户数据或个人机器路径。
测试使用合成数据或有权再分发的公开资料，并注明来源。
新增依赖或复制代码时，记录来源、版本、许可和修改说明，保留上游通知。

NEX 原创代码采用 [Apache-2.0](LICENSE)。提交贡献表示你有权按该许可提供这些改动。
第三方内容保留其原许可，参见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
安全问题按 [SECURITY.md](SECURITY.md) 处理。
