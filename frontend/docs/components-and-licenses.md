# 组件与许可

项目原创代码使用 [Apache-2.0](../../LICENSE)。第三方来源见
[统一通知](../../THIRD_PARTY_NOTICES.md)，各组件保留自身许可。
前端使用下列开源组件，不依赖付费 UI 套件、商业日历插件或托管身份订阅。

| 界面职责                       | 实际使用                                                | 许可证                                            |
| ------------------------------ | ------------------------------------------------------- | ------------------------------------------------- |
| 工程脚手架                     | Mantine 官方 Next.js 模板                               | MIT，见 [frontend/LICENCE](../LICENCE)            |
| 导航、表单、弹窗、卡片、滚动区 | shadcn/ui、Radix UI                                     | MIT；shadcn 许可见[全文](licenses/shadcn.LICENSE) |
| 提示通知、主题                 | Sonner、next-themes                                     | MIT                                               |
| 本机文件选择与拖入             | 原生 File API 与项目组件                                | 项目组件为 Apache-2.0                             |
| 分析图表                       | shadcn Chart、Recharts                                  | MIT                                               |
| 用量热力图                     | 项目组件、shadcn Tooltip                                | Apache-2.0；shadcn/ui 为 MIT                      |
| 日历与日程                     | shadcn Calendar、React DayPicker、FullCalendar 免费插件 | MIT                                               |
| 对话拖拽整理                   | dnd-kit Core                                            | MIT                                               |
| 管理表格                       | shadcn Table、TanStack React Table                      | MIT                                               |
| 行为文件、技能、工具定义编辑   | CodeMirror 与 @uiw/react-codemirror                     | MIT                                               |
| 图标                           | lucide-react                                            | ISC                                               |
| 日期和数据校验                 | dayjs、zod                                              | MIT                                               |
| 系统中文字体回退               | Noto Sans SC Variable，Fontsource 包 5.3.1              | OFL-1.1，见[版权与许可全文](../public/licenses/noto-sans-sc-OFL-1.1.txt) |
| Web 运行时                     | React、Next.js                                          | MIT                                               |

本次没有复制 Open WebUI 的 Svelte 组件。只参考其布局，并使用用户现有 NEX 标识。大事报通过 iframe 内嵌原服务，未复制其源码或数据。

以上是 UI 组件授权，不包含模型调用、服务器、存储及外部服务的运行费用。
连接模式会访问真实后端和已配置的服务；未连接后端的独立预览边界见[前端说明](../README.md)。

`docs/dependency-licenses.json` 由 pnpm 生成并去除每个包的 `paths` 字段，记录当前安装的
生产依赖许可元数据。包名、版本、许可、作者和来源等其余字段保持原样。
传递依赖包含 OFL-1.1、MPL-2.0、CC-BY-4.0 和 LGPL 等许可，具体分发边界见统一通知。
许可文本以锁定版本包中的 LICENSE、NOTICE、COPYING 和字体许可为准。

在 `frontend/` 中按锁文件安装依赖后，用以下 PowerShell 命令重新生成：

```powershell
$normalizeLicenses = @'
const fs = require('node:fs');
const licenses = JSON.parse(fs.readFileSync(0, 'utf8'));
for (const packages of Object.values(licenses)) {
  for (const entry of packages) {
    delete entry.paths;
  }
}
fs.writeFileSync('docs/dependency-licenses.json', JSON.stringify(licenses, null, 2) + '\n');
'@
pnpm licenses list --prod --json | node -e $normalizeLicenses
pnpm exec oxfmt --config oxfmt.config.mjs docs/dependency-licenses.json
```

该处理只删除机器相关路径，不改变许可或其他生成元数据。
平台不同可能使原生可选包清单不同；发布构建应使用其实际安装环境重新生成并检查结果。

字体由根布局导入，并按 `unicode-range` 加载所需分片。主应用优先使用系统字体，
保留 Noto 的完整中文覆盖，支持用户上传的文档、账号名称及其他动态内容。
构建中的 101 个字体分片不代表每个页面都会下载全部分片。
主应用不从 Google Fonts 或第三方字体 CDN 下载这些字体。

部署或打包前端时同时携带 `.next` 和 `public`，保留
`public/licenses/noto-sans-sc-OFL-1.1.txt`。升级 Fontsource 包时，
从该版本包的 `LICENSE` 同步原文，并重新核对版权、分片和显示结果。
系统字体仅由设备提供，本项目不再分发其文件。

登录页的光标尾迹移植自 FinRobot Equity 登录模板，遵循 Apache-2.0。[许可证](licenses/finrobot.LICENSE) · [FinRobot NOTICE](licenses/finrobot.NOTICE)

登录页保留原 Spline 机器人。场景由 aximoris 创作，原发布页标注 CC BY 4.0。
捆绑运行时和本地海报的再分发授权仍待核实。[来源和许可记录](../../THIRD_PARTY_NOTICES.md#登录机器人)

依赖版本由 `pnpm-lock.yaml` 锁定。项目安装和 CI 均使用 pnpm，不包含模板的旧 Yarn 锁文件和配置。
