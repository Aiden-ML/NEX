# 开源准备清单

NEX 已公开，默认分支提供源码预览。使用本文核对独立安装、公开候选、许可证和发布条件。[公开仓库](https://github.com/Aiden-ML/NEX)

## 已验证的源码预览版

2026-12-06 已验证公开候选 `8f4b39acc5e7ae4aabe44eb5ca8d174ca0cbfbd5`。该候选在待评审的集成分支上。[验收 PR](https://github.com/Aiden-ML/NEX/pull/4)

| 验证项目 | 实测结果 |
| --- | --- |
| 远端检查 | `8f4b39a` 的 7 项检查通过，覆盖前后端、独立源码安装、字体和表格回归 |
| Windows 源码安装 | `8f4b39a` 从干净归档锁定离线安装，依赖检查、wheel 和源码发行包构建通过，企业权限模块 10 项测试通过 |
| 知识库演示 | `8f4b39a` 的独立安装完成真实 HTTP 注册、登录、入库、发布、检索和预览，模型调用数为 0 |
| 浏览器品牌 | `8f4b39a` 的 Windows Chrome 通过登录机器人静态回退与 22 个常用工作台入口的首屏品牌检查 |
| Windows Chrome | `c1d94d7` 的连接模式通过注册、密码登录、刷新后会话保持和大事报双标签页切换组织 |
| Git 源码 tar 的 SHA-256 | `48d3b41765b38cb31bc9190f6a8204c068c4c1c287019dbd7260bda675d90964`，对应 `8f4b39a` |

### 正式发布待验

- 收集适用的生产入口、代理响应头、账号停用、资源限制和外部服务证据。
- 按贡献约定完成独立评审，在实际分发的提交上复核构建与源码包校验值。

## 验收要求

| 要求                 | 状态与证据                                                                                                                              |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| 原创代码明确许可     | 用户已选择 Apache-2.0；根目录 `LICENSE`、`NOTICE` 和包元数据已补齐                                                                      |
| 复制代码保留上游许可 | Mantine、FinRobot、shadcn 许可与通知已保留；Python wheel 已核对包含上游通知                                                             |
| 默认页面素材来源     | 原 Spline 场景在沙箱内加载，静态图由同一 CC BY 4.0 场景重新渲染并保留署名。当前树移除旧运行时和旧静态图。历史 Git 对象仍包含旧文件，首次分发使用干净源码快照。[第三方来源记录](../THIRD_PARTY_NOTICES.md#登录机器人) |
| 无本机路径依赖       | Fast Agent 公共 PyPI 版本、FinRobot 公共 Git SHA；独立环境非 editable 安装 200 包及基础 HTTP 使用通过                                   |
| 依赖可重放           | Windows 使用新的依赖缓存从公开来源安装后端和前端，使用仓库锁文件。[空缓存安装记录](evidence/cache-free-install-2026-12-05.json) |
| 无运行数据和凭据     | 候选源码包保留环境样例并排除运行目录、数据库、私钥及旧 Git 历史。发布前检查本次快照内容 |
| 基础安装后可启动     | 无共享 venv、无 `PYTHONPATH`，实际 TCP 就绪、匿名拒绝、组织注册、密码登录及管理员回读通过                                               |
| 自动回归             | 用上方同一提交的 CI、Windows 测试和独立安装记录验收。环境跳过项需要相应服务才可执行 |
| 贡献与安全说明       | 提供 `CONTRIBUTING.md`、`SECURITY.md`、运行说明和本清单                                                                                 |
| 对外描述真实         | 功能验收与模型质量分开；已有财报期间选择、引用支持度等失败记录保留，见下文                                                              |
| 公开范围             | 公开仓库使用独立源码快照。登录机器人及第三方素材的授权范围见第三方来源记录 |

完整工程化验收须覆盖清单中的所有适用项目。
独立安装证据见 [公开安装摘要](evidence/public-install-2026-12-03.json)，
历史财报业务记录见[闭环记录](interview-closure-2026-12-03.md)。

## 工程化专项核查

以下项目仍有独立审阅或环境验收要求。历史实测记录保留各自的候选和日期。

| 项目                 | 当前证据与剩余工作                                                                                                                            |
| -------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| 产品标识             | 当前界面、通知、页面标题与主动维护的说明统一为 NEX；第三方版权与实际依赖名称保留原文                                                          |
| 注释、命名和代码规范 | 已复核受控代码、测试、脚本与样式的行数。注释质量和命名仍按模块复核 |
| 逻辑、边界、异常     | 已有真实权限、检索、引用、写入和异常回归；尚未完成全模块风险矩阵                                                                              |
| 安全                 | 冻结源码已完成独立审阅、候选复核和最终覆盖复核。整体审计仍需补充部署、运行和产品规则证据 |
| 接口暴露             | [接口授权指南](api.md)登记主 API 205 个及独立清洗服务 2 个方法/路径绑定。CI 比对源码、指南与实际路由，并检查主 API 的身份依赖。CLI 默认回环监听。接口必要性和逐接口资源授权验证仍待完成 |
| 字体                 | Noto Sans SC Variable 为 OFL-1.1。`pnpm test:build` 核对许可、分片内容和 Unicode 范围，当前 101 个分片共 4,500,544 字节。`pnpm test:fonts:browser` 在 `aa3ac08` 的 Windows、Ubuntu 24.04 和 macOS 15 Chrome 上均通过。Windows 和 macOS 登录页默认下载 0 个字体，Ubuntu 下载 8 个分片。三个系统均通过 10 个中文字的打包字体回退验证。[验证记录](engineering-review-2026-12-03.md#字体使用与分发核查) |
| 测试与示例           | 后端自动检查集中于 `tests`，前端集中于 `frontend/tests`。合成知识库 HTTP 示例通过。关键边界继续按专项清单复核 |
| 仓库清理             | 前端测试及共享工具目录已整理；移除重复 Subagent 设置和 22 个无调用样式类。运行目录、构建和凭据已忽略。32 个原生验收入口已登记依赖和写入范围；61 份证据无相同 JSON 且均有文档引用，历史报告内容复核待完成 |
| 文档体系             | 新增 docs/index 导航、用户指南、开发维护指南、前后端测试说明和示例说明；安装/生产路径已纠正，技术说明整体一致性仍待复核                          |

字体的商业使用和再分发按 [OFL 官方说明](https://openfontlicense.org/how-to-use-ofl-fonts/) 保留许可及版权。
上述源码静态盘点没有运行漏洞利用验证，也未证明每个已鉴权接口都满足资源和角色授权。
本次修复、失败修正与审计边界见[工程化进展](engineering-review-2026-12-03.md)。

## 功能和质量边界

[功能验收记录](full-functional-acceptance.md) 描述已做的实际操作及限制。
[面试补强记录](interview-readiness.md) 保留真实业务问题和失败样本。
本项目仍是早期开发版本，不声称财务答案稳定正确或具备生产可用性。

基础启动不需要付费模型密钥。真实推理、搜索、MCP、独立大事报、PipesHub、
向量库、OCR 和金融数据供应商按功能单独配置；安装通过不代表这些外部服务均已验证。
未设置前端后端地址时是本机预览，预览身份不能作为后端鉴权证据。

## 生成独立源码快照

在 Git 工作区根目录执行。先确认 `HEAD` 是准备分发的提交。

### PowerShell

```powershell
$revision = git rev-parse --verify HEAD
if ($LASTEXITCODE -ne 0) { throw 'Could not resolve the source revision' }
$archiveDir = Join-Path ([System.IO.Path]::GetTempPath()) "nex-release-$([guid]::NewGuid())"
New-Item -ItemType Directory -Path $archiveDir -ErrorAction Stop | Out-Null
$archive = Join-Path $archiveDir "nex-$($revision.Substring(0, 12)).tar"
git archive --format=tar --output=$archive $revision
if ($LASTEXITCODE -ne 0) { throw 'Git archive failed' }
$files = tar -tf $archive
if ($LASTEXITCODE -ne 0) { throw 'Could not read the archive' }
foreach ($required in 'LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md', 'frontend/public/brand/sign-in-robot-poster.png') {
    if ($files -notcontains $required) { throw "Archive missing $required" }
}
$excluded = '(^|/)(\.git|\.venv|\.next|node_modules|\.runtime)(/|$)|^data/|^frontend/public/brand/spline(/|$)|\.(db|sqlite3?|key|pfx|splinecode)$|(^|/)\.env(\.|$)'
if ($files | Where-Object { $_ -match $excluded -and $_ -notmatch '(^|/)\.env\.example$' }) {
    throw 'Archive contains local data, configuration, build output or old assets'
}
Get-FileHash -Algorithm SHA256 -LiteralPath $archive
```

### macOS 或 Linux shell

```sh
revision=$(git rev-parse --verify HEAD) || exit 1
archive_dir=$(mktemp -d) || exit 1
archive="$archive_dir/nex-$(printf '%.12s' "$revision").tar"
manifest="$archive_dir/files.txt"
git archive --format=tar --output="$archive" "$revision" || exit 1
tar -tf "$archive" > "$manifest" || exit 1
for required in LICENSE NOTICE THIRD_PARTY_NOTICES.md frontend/public/brand/sign-in-robot-poster.png; do
  grep -Fxq "$required" "$manifest" || { printf 'Archive missing %s\n' "$required" >&2; exit 1; }
done
excluded='(^|/)(\.git|\.venv|\.next|node_modules|\.runtime)(/|$)|^data/|^frontend/public/brand/spline(/|$)|\.(db|sqlite3?|key|pfx|splinecode)$|(^|/)\.env(\.|$)'
if grep -Ev '(^|/)\.env\.example$' "$manifest" | grep -Ei "$excluded" >/dev/null; then
  printf '%s\n' 'Archive contains local data, configuration, build output or old assets' >&2
  exit 1
fi
uv run --no-project --no-python-downloads --python 3.12 python -c 'from hashlib import file_digest; from sys import argv; print(file_digest(open(argv[1], "rb"), "sha256").hexdigest(), argv[1])' "$archive"
```

检查待公开内容中的运行数据和凭据。解包到空目录，按
[安装与运行](reproducibility.md#从公开源码安装)及[最小知识库示例](../examples/README.md)验证启动。
随快照记录提交 SHA、包 SHA-256、同一提交的 CI 结果和仍待验证的范围。
如需公开 Git 仓库，从该快照建新历史，保留第三方许可与署名。旧仓库历史仍含授权未确立的素材。
