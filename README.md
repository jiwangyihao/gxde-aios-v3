# GXDE AIOS

**桌面做产品，DSH 做内核；不复刻 Gemini CLI。** GXDE 提供原生聊天、传送门和待办窗口；模型、账号、会话、审批及工具执行沿用官方 DSH。`main` 是唯一公开主线。[运行与安装](#官方-dsh-发行入口) · [源码导航](#文件导航) · [实机照片与缺陷](docs/real-device-qa/PROGRESS.md)。

## 实机与视觉验收进度

[逐功能点实拍（含首次通过）、三端进度与缺陷修复对照](docs/real-device-qa/PROGRESS.md)。桌面编译成功与界面目视通过分开记录。

## 总体进度

### 架构归属：哪些事还需要 GXDE 做

| 归属 | 工作边界 |
| --- | --- |
| 官方 DSH 直接承载 | 沿用模型与供应商、凭据、会话、审批、搜索和抓取、远程连接、工作区工具等生态入口。不为每个供应商重写路由，也不再为对齐 Gemini CLI 补做等价测试。 |
| DSH 加桌面接入 | 业务由官方服务执行；Qt 负责必要的设置、投递、显示和错误反馈。显示一笔费用不能另发一次推理；收到请求不等于服务已确认。 |
| GXDE 桌面自研 | 原生窗口、桌面集成和 Qt 插件界面；Portal、用户待办分别由对应插件服务唯一写入，Qt 不做业务后备；轻量余额扩展只查询并显示。电脑控制只补 Linux/GXDE 后端和本机急停，浏览器使用官方后端。 |
| 已取消 | F111 专门浏览器子代理不再开发、不计通过。取消它不等于删除官方浏览器工具。 |

原审计对 145 个历史条目的**路线建议**：直接使用 DSH **14**，DSH 加薄壳 **96**，保留自研 **35**。F111 在原审计属于薄壳；保留该历史行，取消后剩 **144 个有效范围条目**，不是 144 个待开发项。[逐项矩阵](workspace/contracts/COVERAGE_MATRIX.json) 的 `architecture.historical_route` 保留原分类，`architecture.disposition` 表示最终分工；两者都不代表已经安装、迁移或实测通过。

目前产品工作集中在三个地方：聊天、Portal、待办和原版小埃的同机对照；窗口、设置和 Qt 插件的真实交互；Linux、Windows、macOS 的构建与实机验证。用户待办与 DSH 的代理任务、项目指令是不同数据。详见[公开实机进度](docs/real-device-qa/PROGRESS.md)。

### 历史验证记录（不是架构完成率）

历史证据：**94/145（64.8%）通过**，另有 8 项新增能力单列。未验证不等于需要另写 DSH 内核；已取消也不算通过。
架构视图更新：`2026-12-04T05:09:55Z`；下表证据截至：`2026-12-04T02:30:16Z`。更新架构不刷新测试时间。

| 产品模块 | 历史条目 | 已通过 | 部分证据 | 未验证（含规划） | 已取消 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [桌面交互](workspace/gxde-aios-desktop/) | 57 | 45 | 7 | 5 | 0 |
| [功能插件](workspace/gxde-aios-plugins/) | 78 | 44 | 10 | 23 | 1 |
| [平台适配](workspace/gxde-aios-platform/) | 10 | 5 | 4 | 1 | 0 |
| **合计** | **145** | **94** | **21** | **29** | **1** |

四栏互不重叠。未验证包括 `unverified` 和 `planned-unverified`；F111 单列为已取消，保留在历史分母中，不算待验证。只有 `passed` 计入通过数。

## 新增能力（独立的 8 项）

| 编号 | 能力 | 当前状态 |
| --- | --- | --- |
| N01 | 纯 Qt 6/QML，不依赖 WebEngine 的轻量主窗 | 部分实现，尚未通过 |
| N02 | 多会话并发与断线恢复 | 部分实现，尚未通过 |
| N03 | 无损多模态与本地/模型能力标识 | 已通过 |
| N04 | 内置远端配对、会话接续、双端审批 | 部分实现，尚未通过 |
| N05 | 声明式 UI、六位置和可选隔离扩展 | 部分实现，尚未通过 |
| N06 | Computer Use 本地确认、有限租约、撤销和物理急停 | 部分实现，尚未通过 |
| N07 | 独立平台层与三端一致性 | 部分实现，尚未通过 |
| N08 | 可插拔静态形象、逐作品署名、关闭和缺包 | 部分实现，尚未通过 |

## 文件导航

- [最小覆盖矩阵](workspace/contracts/COVERAGE_MATRIX.json)：145 项逐行状态、源行编号、模块统计及独立的 8 项能力；不附原始回执。
- [共享契约](workspace/contracts/)：接口、协议及开发夹具。
- [桌面交互](workspace/gxde-aios-desktop/)：Qt/QML 窗口和桌面交互源码。
- [功能插件](workspace/gxde-aios-plugins/)：插件、类型配置和锁定的依赖。
- [平台适配](workspace/gxde-aios-platform/)：平台接口及原生适配源码。

## 官方 DSH 发行入口

发行入口使用固定的 `@deepseek-ai/dsh-base@0.2.2-rc.1` 官方 `web` profile，装载现有 Portal、Todo、工作区适配和声明式 UI 桥；不装载旧的自建供应商／费用路由、搜索、远程或整机控制组合。模型、凭据、会话和授权继续由 DSH 管理。

```sh
cd workspace/gxde-aios-plugins
bun install --frozen-lockfile
export PATH="$PWD/node_modules/node/bin:$PATH"
node scripts/prepare-contracts.mjs
node node_modules/typescript/bin/tsc -b packages/plugin-kit packages/workspace packages/portal packages/todo
node scripts/start-host.mjs web --no-open --host 127.0.0.1 --port 0
```

启动链接使用原生 DSH 认证，须按凭据保管。Qt 可连接该链接；开发构建还可配置受信任的绝对路径 `GXDE_DSH_NODE` 与 `GXDE_DSH_CLI`。下面的受管安装固定使用本安装件，不会因缺依赖而改用这些变量或 PATH 中另一份引擎。插件需要在 Qt 扩展设置中启用，打开面板后才是界面渲染，不以发现插件代替。

浏览器控制默认未启用。显式使用 `node scripts/start-host.mjs web --browser-use` 时装载固定的官方 `@deepseek-ai/dsh-browser-use` 和 `@deepseek-ai/dsh-experimental-browser-use-playwright-mcp`，均为 `0.2.2-rc.1`；MCP 服务固定为 `0.0.80`。仅配置隔离、无头 Chromium 启动，不自动连接已有浏览器。浏览器可执行文件等设置通过原生 `--patch <文件>` 覆盖；缺依赖时启用会报错，不回退到其他后端。

当前固定后端的浏览器导航和快照不会逐次弹出审批；本入口保留官方宿主认证与工具执行权限，不自行代答或授予审批。只在接受这一权限边界后显式启用，不把“已启用”当作某一次操作已经获批。

### 安装受管运行时（Linux）

先完成上面的锁定依赖安装和四个运行时插件编译。准备器只接受新建或空的输出目录；不会覆盖已有资料。浏览器缓存由固定官方 Playwright 安装器生成，不使用个人浏览器目录。

```sh
repo=$(git rev-parse --show-toplevel)
work=$(mktemp -d)
cd "$repo/workspace/gxde-aios-plugins"
export PATH="$PWD/node_modules/node/bin:$PATH"
PLAYWRIGHT_BROWSERS_PATH="$work/browsers" node node_modules/@playwright/mcp/cli.js install-browser chromium
node scripts/package-host.mjs --output "$work/host" --browser-cache "$work/browsers"
cmake -S "$repo/workspace/gxde-aios-desktop" -B "$work/build" \
  -DGXDE_DSH_RUNTIME_DIR="$work/host" -DBUILD_TESTING=OFF -DGXDE_BUILD_COMPUTER_USE=OFF
cmake --build "$work/build" --target gxde-aios-desktop -j2
DESTDIR="$work/stage" cmake --install "$work/build" --prefix /opt/gxde-aios --component Desktop
"$work/stage/opt/gxde-aios/bin/gxde-aios-desktop" --chat
```

安装组件尊重 `PREFIX`／`DESTDIR`，运行时位于相对的 `libexec/gxde-aios/host`，可与整个前缀一起搬移。省略 `--browser-cache` 可以准备不含 Chromium 的宿主；默认仍关闭浏览器，显式启用时会明确拒绝缺失的浏览器依赖。安装件仍需要本平台的 Qt 系统运行库，不代表跨平台自包含包。

在“桌面管理的本机引擎”中，先明确勾选“本次启用隔离浏览器工具”，再点“启动本机引擎”。运行期间不能改选；主动重启沿用本次选择。点“停止本机引擎”沿用官方宿主的资源释放链，只作用于本桌面创建的进程；关闭浏览器选择后再启动不再装载浏览器后端。每次重新启动桌面时该选择默认为关闭；它不是逐工具审批，也不会撤销已完成的动作。

聊天中的“停止”只取消当前任务，不会停止本机引擎。等待取消确认时保留草稿并暂缓再次发送；确认后可在同一会话中明确发送下一条任务。取消不会撤销已经完成的工具动作或删除已有结果，下一轮按自己的工具调用接收结果。

## 如何开发、验收和合入

从 `main` 开本地工位分支。每项能独立解释的实现、修复或测试完成后就提交，标题写明工位、功能编号和改动，例如 `W4 F048: 写入失败时保留暂存图片`。不要等整批做完才打一次快照。
验收针对具体提交。通过后用保留工位提交的方式合入并推送 `main`；不 squash，也不改写已公开的历史。在[历史整合提交](https://github.com/jiwangyihao/gxde-aios-v3/commit/4df009201fdbe155363b25d81b4c6d409adc038d)中可以找到原桌面、插件和平台提交的原始 SHA。

功能覆盖与实机复验分开更新。提交源码不表示功能已通过；公开仓只收经审阅的进度和脱敏实拍，不收凭据、私有日志、运行产物或未获再发行许可的素材。
