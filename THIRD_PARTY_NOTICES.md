# 第三方来源与许可

NEX 原创代码使用 [Apache-2.0](LICENSE)，项目通知见 [NOTICE](NOTICE)。
第三方代码、字体和其他素材保留各自的许可及版权。本清单区分仓库内的派生代码、
安装依赖和独立服务；它不改变上游许可，也不授予上游商标权。

## 仓库内保留的第三方代码

| 来源                                                                                                                                   | 本仓库范围                                                 | 许可与修改说明                                                                                                                                                         |
| -------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [Mantine Next.js 模板](https://github.com/mantinedev/next-app-template/tree/c730882deb8192cc441a61218a5485f7eaa3d6b4)                  | `frontend/` 工程起点                                       | MIT；保留 [原许可](frontend/LICENCE) 和原版权。后续界面已替换为 shadcn/ui 等组件，不再使用 Mantine 运行时                                                              |
| [Mantine UI](https://github.com/mantinedev/mantine)                                                                                    | 前端历史模板来源通知                                       | 保留 [MIT 文本](frontend/docs/licenses/mantine-ui.LICENCE)；该通知不表示当前仍依赖 Mantine UI 运行时                                                                   |
| [shadcn/ui](https://github.com/shadcn-ui/ui)                                                                                           | `frontend/components/ui/` 中生成并修改的组件，以及对应样式 | MIT，Copyright (c) 2023 shadcn；保留 [官方许可全文](frontend/docs/licenses/shadcn.LICENSE)。组件经过本项目的样式与交互调整                                             |
| [FinRobot Equity 登录模板](https://github.com/AI4Finance-Foundation/FinRobot/blob/master/finrobot_equity/web_app/templates/login.html) | `frontend/lib/cursor-trail.ts`                             | Apache-2.0；文件头说明 TypeScript、挂载范围与空闲渲染修改。保留 [LICENSE](frontend/docs/licenses/finrobot.LICENSE) 和 [NOTICE](frontend/docs/licenses/finrobot.NOTICE) |

### 登录机器人

NEX 登录页使用 aximoris 创作的 **NEXBOT - robot character concept**。场景发布页标注 CC BY 4.0。
桌面登录页在沙箱内加载 FinRobot 模板引用的原场景，保留场景内容和 Spline 标识。
2026-12-05 获取的外部场景文件和历史版本中的副本字节一致，
SHA-256 为 `4e31d7ef0b54fd02e2dd373f18f89c32003ce6d9220a996e09c94efa4c7c31f9`。
[场景和作者](https://community.spline.design/file/615b9422-9985-43f6-8593-d7d7bc3b0be1) ·
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) ·
[FinRobot 模板引用的场景文件](https://prod.spline.design/kZDDjO5HuC9GJUM2/scene.splinecode)

[本地静态图](frontend/public/brand/sign-in-robot-poster.png) 是 NEX 从上述原场景用 Chrome 渲染的
1008 × 900 像素截图。该图把动态场景转换为单帧，保留原作署名和 CC BY 4.0。
PNG 的 SHA-256 为 `62196eb6d8eb0bdf8c4b24fbd3bf64db12fb3a6e79fc2fcc11bf8d1ab48a3b50`。
Spline 标识保留来源归属。

浏览器从 CDN 加载固定版本的 `@splinetool/viewer@1.9.54`，并检查入口脚本的 SHA-384 完整性。
当前源码树和源码包不包含新版或旧版 Spline 运行时，也不包含原场景文件副本。
历史 Git 提交仍含旧运行时和旧海报，首次公开分发应从已核对的提交导出干净快照。
[Spline 官方嵌入说明](https://docs.spline.design/exporting-your-scene/web/exporting-as-spline-viewer)

NEX 标识使用项目提供的图形，不授予对 FinRobot、AI4Finance 或其他上游商标的权利。

## 后端依赖与独立服务

| 上游                                                                                                        | 当前连接方式                                                                                                                     | 许可与分发边界                                                                                                                             |
| ----------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| [Fast Agent](https://github.com/evalstate/fast-agent)                                                       | 从公开包索引安装 `fast-agent-mcp==0.10.66`，直接调用 Python 工具循环和模型接口                                                   | Apache-2.0。分发包含上游包的镜像时，保留适用 LICENSE 和 NOTICE；上游源码的 NOTICE 含 OpenAI `apply_patch` 来源说明                         |
| [FinRobot](https://github.com/AI4Finance-Foundation/FinRobot/tree/6950e9a712ec76f382b7bc34c017077a742b6fad) | 从官方提交 `6950e9a712ec76f382b7bc34c017077a742b6fad` 的 `finrobot_desktop` 子目录安装 Python 包，调用原生流水线、数据和计算模块 | Apache-2.0。保留适用 LICENSE、NOTICE，并遵守 [商标政策](https://github.com/AI4Finance-Foundation/FinRobot/blob/master/TRADEMARK_POLICY.md) |
| [PipesHub](https://github.com/pipeshub-ai/pipeshub-ai)                                                      | 通过本项目 HTTP 适配器访问独立服务                                                                                               | 上游 Apache-2.0；本仓库不包含 PipesHub 服务实现。分发独立服务时按其实际发行包保留通知                                                      |
| [Data-Juicer](https://github.com/modelscope/data-juicer)                                                    | 独立网关导入外部固定 checkout 的两个清洗算子，后端通过 HTTP 调用网关                                                             | 上游 Apache-2.0；算子实现未复制进本仓库。分发网关依赖环境时保留相应包的许可                                                                |
| [TruLens](https://github.com/truera/trulens)                                                                | 评测接口与看板设计参考                                                                                                           | 上游 MIT；当前后端没有导入 TruLens，也未在本仓库包含其服务实现                                                                             |

当前公开依赖来源由 `pyproject.toml` 声明，完整解析结果由 `uv.lock` 固定。
`Dockerfile` 以本仓库为构建上下文，使用 `uv sync --locked` 安装上述公开依赖，
不再复制外层 workspace 的上游 checkout。发布包含这些包的构建或镜像时，
仍需保留相应许可及通知；安装依赖与发布镜像的验证分别记录。

[可复现运行说明](docs/reproducibility.md) 中较早的本机快照与离线安装记录属于历史证据。
其中的本地 Git SHA 标识当时的本地快照，不替代当前公开依赖的固定来源。

## 前端包、字体与分发产物

组件清单与可再生成命令见 [组件与许可](frontend/docs/components-and-licenses.md)。
[依赖许可元数据](frontend/docs/dependency-licenses.json) 按许可分组，保留包名、版本和来源，
不包含安装机器的绝对路径。该文件不替代锁定版本包内的 LICENSE、NOTICE、COPYING 或字体许可。

除 MIT、Apache-2.0、BSD 和 ISC 外，当前清单还包含以下许可：

- `@fontsource-variable/noto-sans-sc@5.3.1`：OFL-1.1，Google Inc.。
  用于系统字体缺字时的回退，允许按 OFL 条件商用和随软件分发。
  [原始许可全文](frontend/public/licenses/noto-sans-sc-OFL-1.1.txt) 随前端 `public` 目录分发，
  运行后地址为 `/licenses/noto-sans-sc-OFL-1.1.txt`。保留版权与许可，不将字体改授 Apache-2.0。
  条件见 [OFL 官方说明](https://openfontlicense.org/how-to-use-ofl-fonts/)。
- `lightningcss` 及其平台包：MPL-2.0。分发时保留适用许可；修改其文件时按原许可处理。
- `caniuse-lite`：CC-BY-4.0。分发相关数据时保留其来源和归属信息。
- `@img/sharp-win32-x64`：元数据标注 `Apache-2.0 AND LGPL-3.0-or-later`。
  分发含原生图像组件的构建或镜像前，按实际平台包检查 LGPL 文本、通知和对应源码要求。

源码仓库、前端构建、Python 包和容器镜像包含的第三方文件不同。
发布者应以实际分发内容及锁定版本包内的许可为准。模型、市场数据、搜索供应商和其他服务的
调用费用及使用条款不属于项目源码许可授权。
