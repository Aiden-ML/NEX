# 前端测试

自动测试集中在本目录。`unit/components` 按组件目录组织，`unit/lib` 按模块组织，
`production` 核对生产构建产物，`helpers` 提供 React 渲染与 Web Locks 测试工具。生产代码不导入测试工具。

从 `frontend` 目录执行：

```powershell
pnpm test
pnpm build
pnpm test:build
pnpm test:fonts:browser
pnpm test:robot:browser
```

`pnpm test` 使用已安装的 Next.js 生成路由类型，然后检查格式、lint、类型、
未使用代码和全部 Jest 用例。它不会在找不到测试时按成功退出。
首次使用先运行 `pnpm install --frozen-lockfile`。
`pnpm test:build` 核对自托管字体的上游许可、分片内容与 Unicode 范围，并报告构建中的分片数和字节数。

`pnpm test:fonts:browser` 使用本机 Chrome 打开生产登录页，检查中文标题实际使用的字体，
以及自托管 Noto 字体渲染的字形和下载数量。字体相关 PR 在 Ubuntu 24.04 和 macOS 15 运行此检查。
`pnpm test:robot:browser` 屏蔽所有外部请求，检查静态图、登录表单以及直接访问机器人页面时的沙箱。
网络可达时，用 `pnpm exec playwright test sign-in-robot --grep @live` 验证原场景和鼠标联动。

只执行一个已有套件：

```powershell
pnpm exec jest --runInBand --runTestsByPath tests/unit/lib/backend-contract.test.ts
```

测试使用 `@/` 引用应用模块，使用 `@/tests/helpers` 引用渲染工具。
共享 mock 放在 `helpers`，测试文件使用 `.test.ts` 或 `.test.tsx` 后缀。
移动测试时同步修改 mock 的模块路径，不改变断言来规避失败。

Jest 模拟的网络、浏览器通知和文件句柄只能验证代码契约。
真实浏览器、操作系统通知、模型服务和数据库的验收需单独记录，不能由 mock 结果代替。
