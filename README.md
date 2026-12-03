# GXDE AIOS

**`main` 是唯一公开主线。** 桌面、插件和平台后端的源码都在本仓，入口见[文件导航](#文件导航)。[主线提交记录](https://github.com/jiwangyihao/gxde-aios-v3/commits/main/)包含三个模块的开发历史；当前进度不等于完成版发布。

## 实机与视觉验收进度

[逐功能点实拍（含首次通过）、三端进度与缺陷修复对照](docs/real-device-qa/PROGRESS.md)。桌面编译成功与界面目视通过分开记录。

## 总体进度

**已通过：91/145（62.8%）**。分母固定为 145 个原有功能；另外 8 项新增能力单独列出，不计入分子或分母。
进度记录时间：`2026-12-03T23:16:13Z`。这里的“已通过”来自已审阅台账中的既有验证记录，不代表发布时重新测试。

| 产品模块 | 功能总数 | 已通过 | 部分证据 | 尚未通过（不含部分证据） |
| --- | ---: | ---: | ---: | ---: |
| [桌面交互](workspace/gxde-aios-desktop/) | 57 | 43 | 6 | 8 |
| [功能插件](workspace/gxde-aios-plugins/) | 78 | 43 | 10 | 25 |
| [平台适配](workspace/gxde-aios-platform/) | 10 | 5 | 4 | 1 |
| **合计** | **145** | **91** | **20** | **34** |

以上三类互不重叠：`passed` 为已通过，`partial-evidence` 为部分证据，`unverified` 与 `planned-unverified` 合并为其余尚未通过项。部分证据不能计作通过。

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
