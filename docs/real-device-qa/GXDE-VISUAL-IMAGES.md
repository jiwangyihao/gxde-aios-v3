# GXDE AIOS 界面图库

## macOS 聊天：首发、删除与冷启恢复（S11563 · F005 / F025）

Apple M5 实机，隔离运行 `fcb452cfde` 完整包，未替换安装版。原窗 956×676（含阴影），内容区 900×620。使用随包 DSH Host、合成会话和本地模型服务。

| 空首页 | 选择 Stone / High 后首次发送 |
|---|---|
| ![初始列表为空，默认模型 Paper](images/S11563-macfull-home.png) | ![首条消息收到本地模型回复](images/S11563-macfull-sent.png) |

| 第二个会话的操作菜单 | 确认仅删除一个会话 |
|---|---|
| ![选中待删除 M5，保留首发会话](images/S11563-macfull-menu.png) | ![删除会话确认框，默认焦点在取消](images/S11563-macfull-confirm.png) |

![桌面与宿主冷启后仅保留首发会话，原消息、回复和选型仍在](images/S11563-macfull-cold.png)

模型端只收到一次首发请求，删除请求一次且返回 HTTP 200。桌面与宿主都退出后，使用相同资料冷启，列表只含原首发会话 ID。包内删除和恢复回归 6 项通过，包括 SQLite 清理失败后强制退出、重启完成恢复。

## 聊天：空首页选择模型和推理强度（S11563 · F025）

**Linux 隔离原生验证，不计实机验收。** 组合构建 `b9f1529b60`，Qt 6.10.2 / GXTK7，私有 Xvfb + Openbox。下图均为 900×620 原窗，首页输入框左边界为 x256。已连接真实 DSH Host，模型服务为本地合成端。

![尚未创建会话时，输入栏依次显示权限、模型、推理强度](images/S11563-composer-01-home.png)

| 查看权限 | 选择模型 | 切换到 Stone |
|---|---|---|
| ![工作区内修改](images/S11563-composer-02-permission.png) | ![Paper 和 Stone](images/S11563-composer-03-model.png) | ![切换后仍在空首页](images/S11563-composer-04-model-selected.png) |

| 查看可用推理强度 | 选择 High | 输入首条消息 |
|---|---|---|
| ![默认、Off、Low、High](images/S11563-composer-05-reasoning.png) | ![Stone 和 High](images/S11563-composer-06-selected.png) | ![发送前的草稿](images/S11563-composer-07-draft.png) |

![首条回复完成，会话保留 Stone 和 High](images/S11563-composer-08-first-send.png)

Host 依次创建会话、确认选型、提交消息，各一次。本地模型端只收到一次请求，`model=stone`、`reasoning_effort=high`。完整聊天页 X11 回归 129 项通过，无失败、无跳过。

## 聊天：连续打开删除确认框时的键盘焦点（S11563 · F005）

**Linux 隔离原生快验，不计实机验收。** 开发构建 `cc83d18207`，Qt 6.10.2 / GXTK7，私有 Xvfb + Openbox。下图为使用合成会话的确认框原窗（580×162），蓝框标出当前键盘焦点。

![删除两个会话时，初始焦点在取消而非确认删除](images/S11563-chat-delete-cancel.png)

连续三次打开确认框，每次窗口激活后焦点都在「取消」。第一次按空格关闭，未发出删除请求。第二次连接代次变化后，「确认删除」禁用，按 Esc 退出，仍未发出请求。第三次按 Tab 移到「确认删除」再按空格，只提交开窗时选定的 A、C，不包含随后改选的 B。

`tst_chat.qml` 整份回归：X11 与 offscreen 各 125 项通过，均无失败、无跳过。测试验证确认框的键盘行为及请求目标，不代表真实主机已执行删除。

## macOS 传送门：完整候选包回焦自动刷新（R372 · F051）

Apple M5 上解压并隔离启动 `f7396d6d` 完整候选包（arm64，ad-hoc 签名，未公证）。下图不是现装 r9；测试未替换 r9，也未更改系统权限。

| 单窗：显示授权引导和 JumpTarget 卡片 | 双窗：回到传送门后自动移除 JumpTarget 卡片 |
| --- | --- |
| ![单窗时显示 JumpTarget、请求辅助功能授权和打开系统设置](images/R372-macos-full-guide.png) | ![同一应用打开第二个窗口后回焦，仅保留系统设置卡片](images/R372-macos-full-double.png) |

测试应用的窗口数从 1 → 2 → 1。关闭第二窗后，再次回到同一传送门，JumpTarget 卡片自动恢复，首尾截图逐字节一致。全程未点击刷新。**仅验证未授权时的引导和回焦刷新，未验证辅助功能（AX）授权成功或授权后的同应用双窗切换。**

## macOS 传送门：授权引导与旧卡片拒绝（R372）

| 候选件 `641ab7d14d`：辅助功能授权入口 | 已安装 r9：拒绝不再唯一的目标 |
| --- | --- |
| ![未授权时的传送门及打开系统设置入口](images/R372-macos-ax-guide.png) | ![测试应用新增第二窗后，原单窗卡片被拒绝](images/R372-macos-r9-stale.png) |

两图来自同一台 Apple M5。正式 r9 的辅助功能预检未获授权；点击旧卡片后焦点留在传送门。左图不是 r9 安装件，也不证明授权后的同进程双窗切换。

## macOS 传送门：r8 安装版的窗口选择（R358）

Apple M5 从 r6 升级到 [r8 完整版](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-macos-arm64-v0.1.0-r8)。从 `/Applications/GXDE AIOS.app` 启动，使用隔离数据目录。下图为传送门原窗，按窗口边界裁取，未缩放。

![r8 传送门提示仅可激活单窗应用，列表中仅有系统设置](images/R358-macos-jump-permission.png)

测试应用同时打开 Jump A 和 Jump B。未授予辅助功能权限时，传送门没有把它列为单窗目标。要选择具体窗口，请在系统设置的「隐私与安全性 → 辅助功能」中允许 GXDE AIOS，然后回到传送门刷新。

## macOS 传送门：单窗应用激活与多窗拒绝（R357）

**Apple M5 实拍，桌面开发构建 `e4e028216f`，无 Host，不是 r7 发行包。** 未授予辅助功能权限时，传送门只能激活可确认只有一个窗口的应用，不能指定同一应用中的某个窗口。下图仅裁取传送门的选择区域和自建测试窗口，未缩放。

| 单窗时可选 | 点击后目标窗口获得焦点 | 多窗时拒绝，刷新后移除卡片 |
| --- | --- | --- |
| [![传送门显示 JumpTarget 卡片和辅助功能授权说明](images/R357-macos-jump-single.png)](images/R357-macos-jump-single.png) | [![JumpTarget 的测试窗口成为活动窗口](images/R357-macos-jump-active.png)](images/R357-macos-jump-active.png) | [![拒绝旧卡片后，刷新列表不再显示 JumpTarget](images/R357-macos-jump-multiple.png)](images/R357-macos-jump-multiple.png) |

点击 JumpTarget 后，前台进程从传送门切换到测试应用，原窗口成为键盘输入目标。再次打开传送门后，让测试应用新增一个窗口，再点击原卡片，传送门提示目标不再唯一，焦点留在传送门。

## macOS 传送门收件与重开（R356）

Apple M5 从 r5 升级到 [r6 完整版](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-macos-arm64-v0.1.0-r6)。从 `/Applications/GXDE AIOS.app` 启动，使用隔离数据目录。下图按窗口边界裁取，未缩放。

| 拖入文件后 · 420×260 | 重开后，指针在窗外 · 320×116 |
| --- | --- |
| [![展开的暂存区与内容工厂](images/R356-macos-portal-expanded.png)](images/R356-macos-portal-expanded.png) | [![精简列表保留文件与拖柄](images/R356-macos-portal-compact.png)](images/R356-macos-portal-compact.png) |

两次独立拖入同一个测试文件 `R356.txt`。暂存区保存的是原文件引用，重开后仍列出 1 项。左侧刷新按钮可点，点击后仍提示「暂时无法切换窗口」，未验证窗口切换成功。

## Linux 小埃侧栏与设置（S11563）

开发构建 `e7cfca4a2b`，Qt 6.10.2 / GXTK7，隔离 X11 原窗，未连接主机。宽窗直接点击侧栏；窄窗先点左上角的会话列表。鼠标移入侧栏或键盘聚焦时可见「更多操作」，左下角齿轮打开工作台设置。

| 首页 900×620 | 宽窗点击记忆 1180×780 |
| --- | --- |
| ![小埃首页与设置齿轮](images/S11563-linux-nav-home.png) | ![记忆页显示未连接状态](images/S11563-linux-nav-wide-memory.png) |
| **窄窗更多操作 740×520** | **窄窗打开设置 700×480** |
| ![展开会话列表后打开更多操作](images/S11563-linux-nav-narrow-more.png) | ![工作台设置的引擎连接页](images/S11563-linux-nav-narrow-settings.png) |

## macOS 小埃首页（R357）

Apple M5 从 [r7 完整版](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-macos-arm64-v0.1.0-r7) ZIP 解压启动，未连接 DSH。两图是同一窗口调整大小前后的实拍，按系统窗口边界裁取，保留阴影，未缩放。

| 默认窗口 · 1180×780 | 调整后 · 900×620 |
| --- | --- |
| [![小埃首页默认宽窗](images/R357-macos-chat-wide.png)](images/R357-macos-chat-wide.png) | [![小埃首页输入框与聊天画布](images/R357-macos-chat-home.png)](images/R357-macos-chat-home.png) |

900×620 图中，窗口左侧留边占 28 像素。聊天画布从 x=268 开始，输入框左沿在 x=284，间距 16 像素；以应用内容区为原点，输入框左沿是 x=256。

## 三端浅色首页对照（R355）

三张原图均为中文、浅色、未连接 DSH 的聊天首页，尺寸为 1180×780。点击图片可按原尺寸查看。Linux 使用独立 X11 显示器（Xvfb，96 DPI）的本机构建；Windows 使用留存的 [r4 完整版](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-windows-x64-v0.1.0-r4)；Apple M5 使用已安装的 [r5 完整版](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-macos-arm64-v0.1.0-r5)，**不是 r6 实拍**。

| Linux | Windows x64 · r4 | macOS arm64 · M5 r5 |
| --- | --- | --- |
| [![Linux 浅色首页](images/R355-linux-chat-light.png)](images/R355-linux-chat-light.png) | [![Windows r4 浅色首页](images/R355-windows-chat-light.png)](images/R355-windows-chat-light.png) | [![macOS r5 浅色首页](images/R355-macos-chat-light.png)](images/R355-macos-chat-light.png) |

三端的侧栏、欢迎语和输入框布局相近。Windows 的侧栏文字和输入提示字号较大；Windows 和 macOS 窗口四周有留边，macOS 还可见阴影，Linux 窗口贴近图像边缘。相同画幅不代表内容区等大或逐像素一致。

## 传送门精简态拖柄（R228）

**仅 Linux 服务端隔离，非实机或发行包。** [桌面 `55243f31`](https://github.com/jiwangyihao/gxde-aios-v3/commit/55243f31f0e02cab0ced750add3ab7707a90c591) 包含 [精简态拖柄 `4b742b25`](https://github.com/jiwangyihao/gxde-aios-v3/commit/4b742b2513491cd5b251c1834ae6ca3f4af14a05)。原生 GXTK7、Qt 6.10.2，私有 X11（Xvfb、Openbox，96 DPI）。窗口四周保留 48 像素的[大棱镜泉桌面壁纸](https://commons.wikimedia.org/wiki/File:Grand_prismatic_spring.jpg)（Jim Peaco / National Park Service，PD-USGov-NPS）。

拖入 `portal-reference.png` 后移出指针，窗口收紧到 320×116；勾选后为 320×152。两种状态都能看到右侧六点拖柄。指向拖柄的画面取自提示弹出前；拖出后按 Esc 取消，未向其他应用投递。

| 状态 | 浅色 | 深色 |
| --- | --- | --- |
| 拖入 PNG，尚未勾选 | [![拖入 PNG，尚未勾选 · 浅色](images/R228-linux-portal-grip-entered-light.png)](images/R228-linux-portal-grip-entered-light.png) | [![拖入 PNG，尚未勾选 · 深色](images/R228-linux-portal-grip-entered-dark.png)](images/R228-linux-portal-grip-entered-dark.png) |
| 移出窗口，精简行保留六点拖柄 | [![移出窗口，精简行保留六点拖柄 · 浅色](images/R228-linux-portal-grip-idle-light.png)](images/R228-linux-portal-grip-idle-light.png) | [![移出窗口，精简行保留六点拖柄 · 深色](images/R228-linux-portal-grip-idle-dark.png)](images/R228-linux-portal-grip-idle-dark.png) |
| 指向拖柄，行内高亮 | [![指向拖柄，行内高亮 · 浅色](images/R228-linux-portal-grip-hover-light.png)](images/R228-linux-portal-grip-hover-light.png) | [![指向拖柄，行内高亮 · 深色](images/R228-linux-portal-grip-hover-dark.png)](images/R228-linux-portal-grip-hover-dark.png) |
| 按住拖柄向外拖动 | [![按住拖柄向外拖动 · 浅色](images/R228-linux-portal-grip-drag-light.png)](images/R228-linux-portal-grip-drag-light.png) | [![按住拖柄向外拖动 · 深色](images/R228-linux-portal-grip-drag-dark.png)](images/R228-linux-portal-grip-drag-dark.png) |
| 取消拖动，返回展开窗 | [![取消拖动，返回展开窗 · 浅色](images/R228-linux-portal-grip-return-light.png)](images/R228-linux-portal-grip-return-light.png) | [![取消拖动，返回展开窗 · 深色](images/R228-linux-portal-grip-return-dark.png)](images/R228-linux-portal-grip-return-dark.png) |
| 勾选后移出，保留操作行 | [![勾选后移出，保留操作行 · 浅色](images/R228-linux-portal-grip-selected-light.png)](images/R228-linux-portal-grip-selected-light.png) | [![勾选后移出，保留操作行 · 深色](images/R228-linux-portal-grip-selected-dark.png)](images/R228-linux-portal-grip-selected-dark.png) |
| 已勾选，指向拖柄 | [![已勾选，指向拖柄 · 浅色](images/R228-linux-portal-grip-selected-hover-light.png)](images/R228-linux-portal-grip-selected-hover-light.png) | [![已勾选，指向拖柄 · 深色](images/R228-linux-portal-grip-selected-hover-dark.png)](images/R228-linux-portal-grip-selected-hover-dark.png) |

## Linux r6 原窗

[Linux amd64 r6 完整版](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-linux-amd64-v0.1.0-r6)（`0.1.0+r173.full3`）解包运行，使用随包本机引擎。以下是 Ubuntu 26.04 私有 X11 显示上的应用窗口（Xvfb、Openbox、Qt 6.10.2），不是 GXDE OS 实机验收。点击任一原图查看实际尺寸。

### 首页与外观

中文首页为 1180×780。上半组使用纯色背景，下半组由应用加载同一张合成山景。菜单均在未连接时打开。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 已连接 · 暂无会话 | [![已连接 · 暂无会话 · 浅色](images/R177-linux-r6-home-light.png)](images/R177-linux-r6-home-light.png) | [![已连接 · 暂无会话 · 深色](images/R177-linux-r6-home-dark.png)](images/R177-linux-r6-home-dark.png) |
| 未连接 · 首页 | [![未连接 · 首页 · 浅色](images/R177-linux-r6-chat-light.png)](images/R177-linux-r6-chat-light.png) | [![未连接 · 首页 · 深色](images/R177-linux-r6-chat-dark.png)](images/R177-linux-r6-chat-dark.png) |
| 标题菜单 | [![标题菜单 · 浅色](images/R177-linux-r6-menu-light.png)](images/R177-linux-r6-menu-light.png) | [![标题菜单 · 深色](images/R177-linux-r6-menu-dark.png)](images/R177-linux-r6-menu-dark.png) |
| 外观子菜单 | [![外观子菜单 · 浅色](images/R177-linux-r6-appearance-light.png)](images/R177-linux-r6-appearance-light.png) | [![外观子菜单 · 深色](images/R177-linux-r6-appearance-dark.png)](images/R177-linux-r6-appearance-dark.png) |
| 山景 · 已连接 · 暂无会话 | [![山景 · 已连接 · 暂无会话 · 浅色](images/R177-linux-r6-landscape-home-light.png)](images/R177-linux-r6-landscape-home-light.png) | [![山景 · 已连接 · 暂无会话 · 深色](images/R177-linux-r6-landscape-home-dark.png)](images/R177-linux-r6-landscape-home-dark.png) |
| 山景 · 未连接 · 首页 | [![山景 · 未连接 · 首页 · 浅色](images/R177-linux-r6-landscape-chat-light.png)](images/R177-linux-r6-landscape-chat-light.png) | [![山景 · 未连接 · 首页 · 深色](images/R177-linux-r6-landscape-chat-dark.png)](images/R177-linux-r6-landscape-chat-dark.png) |
| 山景 · 标题菜单 | [![山景 · 标题菜单 · 浅色](images/R177-linux-r6-landscape-menu-light.png)](images/R177-linux-r6-landscape-menu-light.png) | [![山景 · 标题菜单 · 深色](images/R177-linux-r6-landscape-menu-dark.png)](images/R177-linux-r6-landscape-menu-dark.png) |
| 山景 · 外观子菜单 | [![山景 · 外观子菜单 · 浅色](images/R177-linux-r6-landscape-appearance-light.png)](images/R177-linux-r6-landscape-appearance-light.png) | [![山景 · 外观子菜单 · 深色](images/R177-linux-r6-landscape-appearance-dark.png)](images/R177-linux-r6-landscape-appearance-dark.png) |

### 设置与账号

前八行未连接。数据目录、连接代理和 MCP stdio 共用滚动区域，左侧高亮标出当前项。连接后可重启或停止本机引擎，模型账号列表已读取但为空。2× 放大整个窗口，不是单独调大字号。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 引擎连接 | [![引擎连接 · 浅色](images/R177-linux-r6-settings-engine-light.png)](images/R177-linux-r6-settings-engine-light.png) | [![引擎连接 · 深色](images/R177-linux-r6-settings-engine-dark.png)](images/R177-linux-r6-settings-engine-dark.png) |
| 桌面集成 | [![桌面集成 · 浅色](images/R177-linux-r6-settings-desktop-light.png)](images/R177-linux-r6-settings-desktop-light.png) | [![桌面集成 · 深色](images/R177-linux-r6-settings-desktop-dark.png)](images/R177-linux-r6-settings-desktop-dark.png) |
| 远程设备 | [![远程设备 · 浅色](images/R177-linux-r6-settings-remote-light.png)](images/R177-linux-r6-settings-remote-light.png) | [![远程设备 · 深色](images/R177-linux-r6-settings-remote-dark.png)](images/R177-linux-r6-settings-remote-dark.png) |
| 社区扩展 | [![社区扩展 · 浅色](images/R177-linux-r6-settings-extensions-light.png)](images/R177-linux-r6-settings-extensions-light.png) | [![社区扩展 · 深色](images/R177-linux-r6-settings-extensions-dark.png)](images/R177-linux-r6-settings-extensions-dark.png) |
| 模型请求 | [![模型请求 · 浅色](images/R177-linux-r6-settings-model-light.png)](images/R177-linux-r6-settings-model-light.png) | [![模型请求 · 深色](images/R177-linux-r6-settings-model-dark.png)](images/R177-linux-r6-settings-model-dark.png) |
| 数据目录 | [![数据目录 · 浅色](images/R177-linux-r6-settings-data-light.png)](images/R177-linux-r6-settings-data-light.png) | [![数据目录 · 深色](images/R177-linux-r6-settings-data-dark.png)](images/R177-linux-r6-settings-data-dark.png) |
| 连接代理 | [![连接代理 · 浅色](images/R177-linux-r6-settings-proxy-light.png)](images/R177-linux-r6-settings-proxy-light.png) | [![连接代理 · 深色](images/R177-linux-r6-settings-proxy-dark.png)](images/R177-linux-r6-settings-proxy-dark.png) |
| MCP stdio | [![MCP stdio · 浅色](images/R177-linux-r6-settings-mcp-light.png)](images/R177-linux-r6-settings-mcp-light.png) | [![MCP stdio · 深色](images/R177-linux-r6-settings-mcp-dark.png)](images/R177-linux-r6-settings-mcp-dark.png) |
| 本机引擎已连接 | [![本机引擎已连接 · 浅色](images/R177-linux-r6-running-controls-light.png)](images/R177-linux-r6-running-controls-light.png) | [![本机引擎已连接 · 深色](images/R177-linux-r6-running-controls-dark.png)](images/R177-linux-r6-running-controls-dark.png) |
| 模型账号 · 1× | [![模型账号 · 1× · 浅色](images/R177-linux-r6-account-light.png)](images/R177-linux-r6-account-light.png) | [![模型账号 · 1× · 深色](images/R177-linux-r6-account-dark.png)](images/R177-linux-r6-account-dark.png) |
| 模型账号 · 2× | [![模型账号 · 2× · 浅色](images/R177-linux-r6-account-2x-light.png)](images/R177-linux-r6-account-2x-light.png) | [![模型账号 · 2× · 深色](images/R177-linux-r6-account-2x-dark.png)](images/R177-linux-r6-account-2x-dark.png) |

### 英文首页与缩放

未连接，无壁纸。100% 和 125% 首次打开分别为 1180×780 和 1475×975，随后均调整为 1083×711。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 100% · 打开首页 | [![100% · 打开首页 · 浅色](images/R177-linux-r6-en-100-first-light.png)](images/R177-linux-r6-en-100-first-light.png) | [![100% · 打开首页 · 深色](images/R177-linux-r6-en-100-first-dark.png)](images/R177-linux-r6-en-100-first-dark.png) |
| 100% · 调窗后 | [![100% · 调窗后 · 浅色](images/R177-linux-r6-en-100-resized-light.png)](images/R177-linux-r6-en-100-resized-light.png) | [![100% · 调窗后 · 深色](images/R177-linux-r6-en-100-resized-dark.png)](images/R177-linux-r6-en-100-resized-dark.png) |
| 125% · 打开首页 | [![125% · 打开首页 · 浅色](images/R177-linux-r6-en-125-first-light.png)](images/R177-linux-r6-en-125-first-light.png) | [![125% · 打开首页 · 深色](images/R177-linux-r6-en-125-first-dark.png)](images/R177-linux-r6-en-125-first-dark.png) |
| 125% · 调窗后 | [![125% · 调窗后 · 浅色](images/R177-linux-r6-en-125-resized-light.png)](images/R177-linux-r6-en-125-resized-light.png) | [![125% · 调窗后 · 深色](images/R177-linux-r6-en-125-resized-dark.png)](images/R177-linux-r6-en-125-resized-dark.png) |

### 待办与重开

第二项从 `Review meeting notes` 改为 `Share meeting notes`。将虚拟桌面从 2880×900 缩至 1440×900 后，重开的待办回到可见范围；这不是拔除外接显示器的实测。停止引擎后只显示连接提示，重新连接后[浅色](images/R177-linux-r6-todo-cold-light.png)和[深色](images/R177-linux-r6-todo-cold-dark.png)均与重启读回画面相同。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 未连接 | [![未连接 · 浅色](images/R177-linux-r6-todo-disconnected-light.png)](images/R177-linux-r6-todo-disconnected-light.png) | [![未连接 · 深色](images/R177-linux-r6-todo-disconnected-dark.png)](images/R177-linux-r6-todo-disconnected-dark.png) |
| 已连接，列表为空 | [![已连接，列表为空 · 浅色](images/R177-linux-r6-todo-empty-light.png)](images/R177-linux-r6-todo-empty-light.png) | [![已连接，列表为空 · 深色](images/R177-linux-r6-todo-empty-dark.png)](images/R177-linux-r6-todo-empty-dark.png) |
| 新建事项 | [![新建事项 · 浅色](images/R177-linux-r6-todo-add-light.png)](images/R177-linux-r6-todo-add-light.png) | [![新建事项 · 深色](images/R177-linux-r6-todo-add-dark.png)](images/R177-linux-r6-todo-add-dark.png) |
| 第一项已添加 | [![第一项已添加 · 浅色](images/R177-linux-r6-todo-row-light.png)](images/R177-linux-r6-todo-row-light.png) | [![第一项已添加 · 深色](images/R177-linux-r6-todo-row-dark.png)](images/R177-linux-r6-todo-row-dark.png) |
| 标记完成 | [![标记完成 · 浅色](images/R177-linux-r6-todo-checked-light.png)](images/R177-linux-r6-todo-checked-light.png) | [![标记完成 · 深色](images/R177-linux-r6-todo-checked-dark.png)](images/R177-linux-r6-todo-checked-dark.png) |
| 重开列表 | [![重开列表 · 浅色](images/R177-linux-r6-todo-reopen-light.png)](images/R177-linux-r6-todo-reopen-light.png) | [![重开列表 · 深色](images/R177-linux-r6-todo-reopen-dark.png)](images/R177-linux-r6-todo-reopen-dark.png) |
| 添加第二项 | [![添加第二项 · 浅色](images/R177-linux-r6-todo-list-light.png)](images/R177-linux-r6-todo-list-light.png) | [![添加第二项 · 深色](images/R177-linux-r6-todo-list-dark.png)](images/R177-linux-r6-todo-list-dark.png) |
| 只勾选第一项 | [![只勾选第一项 · 浅色](images/R177-linux-r6-todo-first-complete-light.png)](images/R177-linux-r6-todo-first-complete-light.png) | [![只勾选第一项 · 深色](images/R177-linux-r6-todo-first-complete-dark.png)](images/R177-linux-r6-todo-first-complete-dark.png) |
| 缩窄桌面后重开 | [![缩窄桌面后重开 · 浅色](images/R177-linux-r6-todo-recovered-light.png)](images/R177-linux-r6-todo-recovered-light.png) | [![缩窄桌面后重开 · 深色](images/R177-linux-r6-todo-recovered-dark.png)](images/R177-linux-r6-todo-recovered-dark.png) |
| 编辑中，尚未保存 | [![编辑中，尚未保存 · 浅色](images/R177-linux-r6-todo-edit-unsaved-light.png)](images/R177-linux-r6-todo-edit-unsaved-light.png) | [![编辑中，尚未保存 · 深色](images/R177-linux-r6-todo-edit-unsaved-dark.png)](images/R177-linux-r6-todo-edit-unsaved-dark.png) |
| 保存修改 | [![保存修改 · 浅色](images/R177-linux-r6-todo-saved-light.png)](images/R177-linux-r6-todo-saved-light.png) | [![保存修改 · 深色](images/R177-linux-r6-todo-saved-dark.png)](images/R177-linux-r6-todo-saved-dark.png) |
| 重启桌面后读回 | [![重启桌面后读回 · 浅色](images/R177-linux-r6-todo-cold-light.png)](images/R177-linux-r6-todo-cold-light.png) | [![重启桌面后读回 · 深色](images/R177-linux-r6-todo-cold-dark.png)](images/R177-linux-r6-todo-cold-dark.png) |
| 停止引擎后重开 | [![停止引擎后重开 · 浅色](images/R177-linux-r6-todo-offline-light.png)](images/R177-linux-r6-todo-offline-light.png) | [![停止引擎后重开 · 深色](images/R177-linux-r6-todo-offline-dark.png)](images/R177-linux-r6-todo-offline-dark.png) |

### 传送门与图片预览

未连 DSH 时本地暂存仍可用，空列表与连接后均显示「0 项」，仅凭画面无法判断连接状态。选中 `sample.png` 后，用键盘打开预览再按 Esc，缩略图上保留蓝色焦点框；鼠标打开再返回与初次选中时相同。

以下为 1× 原窗。`en` 和 `zh-cn` 指字体回退设置，不改变界面语言。指针移出后窗口收紧为 320×152，返回后恢复选中时的画面（中文 420×377、英文 420×407）。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 本地暂存 · 0 项 | [![本地暂存 · 0 项 · 浅色](images/R177-linux-r6-portal-offline-light.png)](images/R177-linux-r6-portal-offline-light.png) | [![本地暂存 · 0 项 · 深色](images/R177-linux-r6-portal-offline-dark.png)](images/R177-linux-r6-portal-offline-dark.png) |
| 键盘打开预览后返回 | [![键盘打开预览后返回 · 浅色](images/R177-linux-r6-portal-focus-keyboard-return-light.png)](images/R177-linux-r6-portal-focus-keyboard-return-light.png) | [![键盘打开预览后返回 · 深色](images/R177-linux-r6-portal-focus-keyboard-return-dark.png)](images/R177-linux-r6-portal-focus-keyboard-return-dark.png) |
| 紧凑态 · 键盘焦点 | [![紧凑态 · 键盘焦点 · 浅色](images/R177-linux-r6-portal-focus-compact-keyboard-light.png)](images/R177-linux-r6-portal-focus-compact-keyboard-light.png) | [![紧凑态 · 键盘焦点 · 深色](images/R177-linux-r6-portal-focus-compact-keyboard-dark.png)](images/R177-linux-r6-portal-focus-compact-keyboard-dark.png) |
| 中文 · en · 选中与返回 | [![中文 · en · 选中与返回 · 浅色](images/R177-linux-r6-portal-zh_CN-en-selected-light.png)](images/R177-linux-r6-portal-zh_CN-en-selected-light.png) | [![中文 · en · 选中与返回 · 深色](images/R177-linux-r6-portal-zh_CN-en-selected-dark.png)](images/R177-linux-r6-portal-zh_CN-en-selected-dark.png) |
| 中文 · en · 紧凑 | [![中文 · en · 紧凑 · 浅色](images/R177-linux-r6-portal-zh_CN-en-compact-light.png)](images/R177-linux-r6-portal-zh_CN-en-compact-light.png) | [![中文 · en · 紧凑 · 深色](images/R177-linux-r6-portal-zh_CN-en-compact-dark.png)](images/R177-linux-r6-portal-zh_CN-en-compact-dark.png) |
| 中文 · zh-cn · 选中与返回 | [![中文 · zh-cn · 选中与返回 · 浅色](images/R177-linux-r6-portal-zh_CN-zh-cn-selected-light.png)](images/R177-linux-r6-portal-zh_CN-zh-cn-selected-light.png) | [![中文 · zh-cn · 选中与返回 · 深色](images/R177-linux-r6-portal-zh_CN-zh-cn-selected-dark.png)](images/R177-linux-r6-portal-zh_CN-zh-cn-selected-dark.png) |
| 中文 · zh-cn · 紧凑 | [![中文 · zh-cn · 紧凑 · 浅色](images/R177-linux-r6-portal-zh_CN-zh-cn-compact-light.png)](images/R177-linux-r6-portal-zh_CN-zh-cn-compact-light.png) | [![中文 · zh-cn · 紧凑 · 深色](images/R177-linux-r6-portal-zh_CN-zh-cn-compact-dark.png)](images/R177-linux-r6-portal-zh_CN-zh-cn-compact-dark.png) |
| 英文 · en · 选中与返回 | [![英文 · en · 选中与返回 · 浅色](images/R177-linux-r6-portal-en_US-en-selected-light.png)](images/R177-linux-r6-portal-en_US-en-selected-light.png) | [![英文 · en · 选中与返回 · 深色](images/R177-linux-r6-portal-en_US-en-selected-dark.png)](images/R177-linux-r6-portal-en_US-en-selected-dark.png) |
| 英文 · en · 紧凑 | [![英文 · en · 紧凑 · 浅色](images/R177-linux-r6-portal-en_US-en-compact-light.png)](images/R177-linux-r6-portal-en_US-en-compact-light.png) | [![英文 · en · 紧凑 · 深色](images/R177-linux-r6-portal-en_US-en-compact-dark.png)](images/R177-linux-r6-portal-en_US-en-compact-dark.png) |
| 英文 · zh-cn · 选中与返回 | [![英文 · zh-cn · 选中与返回 · 浅色](images/R177-linux-r6-portal-en_US-zh-cn-selected-light.png)](images/R177-linux-r6-portal-en_US-zh-cn-selected-light.png) | [![英文 · zh-cn · 选中与返回 · 深色](images/R177-linux-r6-portal-en_US-zh-cn-selected-dark.png)](images/R177-linux-r6-portal-en_US-zh-cn-selected-dark.png) |
| 英文 · zh-cn · 紧凑 | [![英文 · zh-cn · 紧凑 · 浅色](images/R177-linux-r6-portal-en_US-zh-cn-compact-light.png)](images/R177-linux-r6-portal-en_US-zh-cn-compact-light.png) | [![英文 · zh-cn · 紧凑 · 深色](images/R177-linux-r6-portal-en_US-zh-cn-compact-dark.png)](images/R177-linux-r6-portal-en_US-zh-cn-compact-dark.png) |

### 窗口跃迁与投递

在隔离单屏中向自有收件窗拖动 `Blue37.txt`。连续拖动并松手后，收件文件与原件逐字节一致。直接跳到目标再松手，收件窗仍为空。高亮只表示选中目标。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 连续拖动 · 窗口网格 | [![连续拖动 · 窗口网格 · 浅色](images/R177-linux-r6-grid-continuous-grid-light.png)](images/R177-linux-r6-grid-continuous-grid-light.png) | [![连续拖动 · 窗口网格 · 深色](images/R177-linux-r6-grid-continuous-grid-dark.png)](images/R177-linux-r6-grid-continuous-grid-dark.png) |
| 松手前 · 收件窗高亮 | [![松手前 · 收件窗高亮 · 浅色](images/R177-linux-r6-grid-continuous-selection-light.png)](images/R177-linux-r6-grid-continuous-selection-light.png) | [![松手前 · 收件窗高亮 · 深色](images/R177-linux-r6-grid-continuous-selection-dark.png)](images/R177-linux-r6-grid-continuous-selection-dark.png) |
| 松手后 · 收到文件 | [![松手后 · 收到文件 · 浅色](images/R177-linux-r6-grid-continuous-final-light.png)](images/R177-linux-r6-grid-continuous-final-light.png) | [![松手后 · 收到文件 · 深色](images/R177-linux-r6-grid-continuous-final-dark.png)](images/R177-linux-r6-grid-continuous-final-dark.png) |
| 单跳松手 · 收件窗为空 | [![单跳松手 · 收件窗为空 · 浅色](images/R177-linux-r6-grid-jump-final-light.png)](images/R177-linux-r6-grid-jump-final-light.png) | [![单跳松手 · 收件窗为空 · 深色](images/R177-linux-r6-grid-jump-final-dark.png)](images/R177-linux-r6-grid-jump-final-dark.png) |

### 内容工厂与预览

两种主题都预览 `scene.png`。音频操作和确认分别使用浅色 `tone.wav`、深色 `speech.wav`；纯音没有转写文本，最后一行均为 `speech.wav` 的识别结果。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 选中图片 | [![选中图片 · 浅色](images/R177-linux-r6-factory-selected-light.png)](images/R177-linux-r6-factory-selected-light.png) | [![选中图片 · 深色](images/R177-linux-r6-factory-selected-dark.png)](images/R177-linux-r6-factory-selected-dark.png) |
| 展开图片操作 | [![展开图片操作 · 浅色](images/R177-linux-r6-factory-image-settled-light.png)](images/R177-linux-r6-factory-image-settled-light.png) | [![展开图片操作 · 深色](images/R177-linux-r6-factory-image-settled-dark.png)](images/R177-linux-r6-factory-image-settled-dark.png) |
| 预览图片 | [![预览图片 · 浅色](images/R177-linux-r6-factory-preview-light.png)](images/R177-linux-r6-factory-preview-light.png) | [![预览图片 · 深色](images/R177-linux-r6-factory-preview-dark.png)](images/R177-linux-r6-factory-preview-dark.png) |
| 取消勾选 | [![取消勾选 · 浅色](images/R177-linux-r6-factory-cleared-light.png)](images/R177-linux-r6-factory-cleared-light.png) | [![取消勾选 · 深色](images/R177-linux-r6-factory-cleared-dark.png)](images/R177-linux-r6-factory-cleared-dark.png) |
| 展开音频操作 | [![展开音频操作 · 浅色](images/R177-linux-r6-factory-media-light.png)](images/R177-linux-r6-factory-media-light.png) | [![展开音频操作 · 深色](images/R177-linux-r6-factory-media-dark.png)](images/R177-linux-r6-factory-media-dark.png) |
| 确认本地转写 | [![确认本地转写 · 浅色](images/R177-linux-r6-factory-confirm-light.png)](images/R177-linux-r6-factory-confirm-light.png) | [![确认本地转写 · 深色](images/R177-linux-r6-transcript-confirm-dark.png)](images/R177-linux-r6-transcript-confirm-dark.png) |
| 语音转写结果 | [![语音转写结果 · 浅色](images/R177-linux-r6-factory-result-light.png)](images/R177-linux-r6-factory-result-light.png) | [![语音转写结果 · 深色](images/R177-linux-r6-factory-result-dark.png)](images/R177-linux-r6-factory-result-dark.png) |

### 离线媒体处理与重开

使用随包模型、合成音频和图片，在隔离环境中使用 Python 3.13.18 与 ONNX Runtime 1.21.0。转写内容保存后重开，去背景结果以透明 PNG 预览。人声结果起初提示原件未验证；重启后重新导入分离出的 WAV 查看音频详情，不表示原条目已自动恢复。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 语音转写 · 逐文件确认 | [![语音转写 · 逐文件确认 · 浅色](images/R177-linux-r6-transcript-confirm-light.png)](images/R177-linux-r6-transcript-confirm-light.png) | [![语音转写 · 逐文件确认 · 深色](images/R177-linux-r6-transcript-confirm-dark.png)](images/R177-linux-r6-transcript-confirm-dark.png) |
| 语音转写 · 处理结果 | [![语音转写 · 处理结果 · 浅色](images/R177-linux-r6-transcript-transcript-light.png)](images/R177-linux-r6-transcript-transcript-light.png) | [![语音转写 · 处理结果 · 深色](images/R177-linux-r6-transcript-transcript-dark.png)](images/R177-linux-r6-transcript-transcript-dark.png) |
| 语音转写 · 重开 | [![语音转写 · 重开 · 浅色](images/R177-linux-r6-transcript-reopened-light.png)](images/R177-linux-r6-transcript-reopened-light.png) | [![语音转写 · 重开 · 深色](images/R177-linux-r6-transcript-reopened-dark.png)](images/R177-linux-r6-transcript-reopened-dark.png) |
| 去背景 · 逐文件确认 | [![去背景 · 逐文件确认 · 浅色](images/R177-linux-r6-background-confirm-light.png)](images/R177-linux-r6-background-confirm-light.png) | [![去背景 · 逐文件确认 · 深色](images/R177-linux-r6-background-confirm-dark.png)](images/R177-linux-r6-background-confirm-dark.png) |
| 去背景 · 处理结果 | [![去背景 · 处理结果 · 浅色](images/R177-linux-r6-background-processed-light.png)](images/R177-linux-r6-background-processed-light.png) | [![去背景 · 处理结果 · 深色](images/R177-linux-r6-background-processed-dark.png)](images/R177-linux-r6-background-processed-dark.png) |
| 去背景 · 重开 | [![去背景 · 重开 · 浅色](images/R177-linux-r6-background-reopened-light.png)](images/R177-linux-r6-background-reopened-light.png) | [![去背景 · 重开 · 深色](images/R177-linux-r6-background-reopened-dark.png)](images/R177-linux-r6-background-reopened-dark.png) |
| 提取人声 · 逐文件确认 | [![提取人声 · 逐文件确认 · 浅色](images/R177-linux-r6-vocals-confirm-light.png)](images/R177-linux-r6-vocals-confirm-light.png) | [![提取人声 · 逐文件确认 · 深色](images/R177-linux-r6-vocals-confirm-dark.png)](images/R177-linux-r6-vocals-confirm-dark.png) |
| 提取人声 · 处理结果 | [![提取人声 · 处理结果 · 浅色](images/R177-linux-r6-vocals-result-light.png)](images/R177-linux-r6-vocals-result-light.png) | [![提取人声 · 处理结果 · 深色](images/R177-linux-r6-vocals-result-dark.png)](images/R177-linux-r6-vocals-result-dark.png) |
| 提取人声 · 重开 | [![提取人声 · 重开 · 浅色](images/R177-linux-r6-vocals-reopened-light.png)](images/R177-linux-r6-vocals-reopened-light.png) | [![提取人声 · 重开 · 深色](images/R177-linux-r6-vocals-reopened-dark.png)](images/R177-linux-r6-vocals-reopened-dark.png) |

### 网页语音输入

随包 Chromium 使用默认 V8 参数，在 DSH 网页中用合成音源录音。取消录音后保留原草稿；选择「停止并转写」后，本地 SenseVoice 将识别文字追加到 `Keep this draft:` 后，仍需手动发送。

普通点击可完成这两条路径。此前的页面崩溃发生在自动化检查额外通过 Chrome DevTools Protocol（CDP）枚举堆中的录音对象时，不是普通录音的结果。以下为不枚举堆对象的网页原图。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 录音中 · 波形 | [![录音中 · 波形 · 浅色](images/R177-linux-r6-voice-recording-light.png)](images/R177-linux-r6-voice-recording-light.png) | [![录音中 · 波形 · 深色](images/R177-linux-r6-voice-recording-dark.png)](images/R177-linux-r6-voice-recording-dark.png) |
| 取消后 · 原草稿保留 | [![取消后 · 原草稿保留 · 浅色](images/R177-linux-r6-voice-cancelled-light.png)](images/R177-linux-r6-voice-cancelled-light.png) | [![取消后 · 原草稿保留 · 深色](images/R177-linux-r6-voice-cancelled-dark.png)](images/R177-linux-r6-voice-cancelled-dark.png) |
| 停止录音后 · 尚未发送 | [![停止录音后 · 尚未发送 · 浅色](images/R177-linux-r6-voice-light.png)](images/R177-linux-r6-voice-light.png) | [![停止录音后 · 尚未发送 · 深色](images/R177-linux-r6-voice-dark.png)](images/R177-linux-r6-voice-dark.png) |

### 会话与自动化任务

Qt 聊天窗中，两项均未选择时不能提交。断开宿主连接并自动重连后，切换会话可以看到两份不同的草稿。最后两行是随包 Chromium 中的 DSH 网页：删除在途任务后显示「已停止」，普通消息和相邻任务的回复仍在。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 提问卡 · 两项均未选 | [![提问卡 · 两项均未选 · 浅色](images/R177-linux-r6-question-unselected-light.png)](images/R177-linux-r6-question-unselected-light.png) | [![提问卡 · 两项均未选 · 深色](images/R177-linux-r6-question-unselected-dark.png)](images/R177-linux-r6-question-unselected-dark.png) |
| 重连 · 会话 A 草稿 | [![重连 · 会话 A 草稿 · 浅色](images/R177-linux-r6-reconnect-alpha-light.png)](images/R177-linux-r6-reconnect-alpha-light.png) | [![重连 · 会话 A 草稿 · 深色](images/R177-linux-r6-reconnect-alpha-dark.png)](images/R177-linux-r6-reconnect-alpha-dark.png) |
| 重连 · 会话 B 草稿 | [![重连 · 会话 B 草稿 · 浅色](images/R177-linux-r6-reconnect-bravo-light.png)](images/R177-linux-r6-reconnect-bravo-light.png) | [![重连 · 会话 B 草稿 · 深色](images/R177-linux-r6-reconnect-bravo-dark.png)](images/R177-linux-r6-reconnect-bravo-dark.png) |
| 删除在途任务前确认 | [![删除在途任务前确认 · 浅色](images/R177-linux-r6-schedule-delete-light.png)](images/R177-linux-r6-schedule-delete-light.png) | [![删除在途任务前确认 · 深色](images/R177-linux-r6-schedule-delete-dark.png)](images/R177-linux-r6-schedule-delete-dark.png) |
| 已停止任务与保留的回复 | [![已停止任务与保留的回复 · 浅色](images/R177-linux-r6-schedule-retained-light.png)](images/R177-linux-r6-schedule-retained-light.png) | [![已停止任务与保留的回复 · 深色](images/R177-linux-r6-schedule-retained-dark.png)](images/R177-linux-r6-schedule-retained-dark.png) |

### 暂存区与窗口恢复

置顶提示分别在无窗口管理器和 Openbox 下采集。固定面板在全屏时隐藏，退出全屏后回到原位。文本拖出时，两种主题的[两行预览](images/R177-linux-r6-portal-text-drag-preview-light.png)均为白底，原图相同。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 无窗口管理器 · 置顶警告 | [![无窗口管理器 · 置顶警告 · 浅色](images/R177-linux-r6-portal-above-warning-light.png)](images/R177-linux-r6-portal-above-warning-light.png) | [![无窗口管理器 · 置顶警告 · 深色](images/R177-linux-r6-portal-above-warning-dark.png)](images/R177-linux-r6-portal-above-warning-dark.png) |
| Openbox · 无置顶警告 | [![Openbox · 无置顶警告 · 浅色](images/R177-linux-r6-portal-above-openbox-light.png)](images/R177-linux-r6-portal-above-openbox-light.png) | [![Openbox · 无置顶警告 · 深色](images/R177-linux-r6-portal-above-openbox-dark.png)](images/R177-linux-r6-portal-above-openbox-dark.png) |
| 退出全屏 · 固定面板恢复 | [![退出全屏 · 固定面板恢复 · 浅色](images/R177-linux-r6-portal-fullscreen-restored-light.png)](images/R177-linux-r6-portal-fullscreen-restored-light.png) | [![退出全屏 · 固定面板恢复 · 深色](images/R177-linux-r6-portal-fullscreen-restored-dark.png)](images/R177-linux-r6-portal-fullscreen-restored-dark.png) |
| 批量菜单 | [![批量菜单 · 浅色](images/R177-linux-r6-portal-batch-light.png)](images/R177-linux-r6-portal-batch-light.png) | [![批量菜单 · 深色](images/R177-linux-r6-portal-batch-dark.png)](images/R177-linux-r6-portal-batch-dark.png) |
| 文本拖柄 | [![文本拖柄 · 浅色](images/R177-linux-r6-portal-text-drag-source-light.png)](images/R177-linux-r6-portal-text-drag-source-light.png) | [![文本拖柄 · 深色](images/R177-linux-r6-portal-text-drag-source-dark.png)](images/R177-linux-r6-portal-text-drag-source-dark.png) |
| 固定 Bravo 到首行 | [![固定 Bravo 到首行 · 浅色](images/R177-linux-r6-portal-order-pinned-to-head-light.png)](images/R177-linux-r6-portal-order-pinned-to-head-light.png) | [![固定 Bravo 到首行 · 深色](images/R177-linux-r6-portal-order-pinned-to-head-dark.png)](images/R177-linux-r6-portal-order-pinned-to-head-dark.png) |
| 重开后 Bravo 仍固定在末行 | [![重开后 Bravo 仍固定在末行 · 浅色](images/R177-linux-r6-portal-order-reopened-light.png)](images/R177-linux-r6-portal-order-reopened-light.png) | [![重开后 Bravo 仍固定在末行 · 深色](images/R177-linux-r6-portal-order-reopened-dark.png)](images/R177-linux-r6-portal-order-reopened-dark.png) |
| 链接操作 | [![链接操作 · 浅色](images/R177-linux-r6-portal-link-actions-light.png)](images/R177-linux-r6-portal-link-actions-light.png) | [![链接操作 · 深色](images/R177-linux-r6-portal-link-actions-dark.png)](images/R177-linux-r6-portal-link-actions-dark.png) |
| 链接名称与原网址 | [![链接名称与原网址 · 浅色](images/R177-linux-r6-portal-link-name-light.png)](images/R177-linux-r6-portal-link-name-light.png) | [![链接名称与原网址 · 深色](images/R177-linux-r6-portal-link-name-dark.png)](images/R177-linux-r6-portal-link-name-dark.png) |
| 仅选中图片原件 | [![仅选中图片原件 · 浅色](images/R177-linux-r6-portal-image-original-light.png)](images/R177-linux-r6-portal-image-original-light.png) | [![仅选中图片原件 · 深色](images/R177-linux-r6-portal-image-original-dark.png)](images/R177-linux-r6-portal-image-original-dark.png) |

## macOS M5 完整版原窗

`b676b2f6` · Apple M5 · 2×。主窗口和设置面板保留完整父窗口（2360×1560）。首页、菜单、设置与首次打开的待办均未连接 DSH。设置页使用隔离的测试目录。启动随包引擎后，模型请求页面显示宿主已读取，尚未添加账号；待办从「待办需核对」变为「0 项」。传送门在未连接和连接后均显示空暂存区，不能用它判断连接状态。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 首页 · 未连接 | [![首页 · 未连接 · 浅色](images/R177-macos-chat-light.png)](images/R177-macos-chat-light.png) | [![首页 · 未连接 · 深色](images/R177-macos-chat-dark.png)](images/R177-macos-chat-dark.png) |
| 标题菜单 | [![标题菜单 · 浅色](images/R177-macos-menu-light.png)](images/R177-macos-menu-light.png) | [![标题菜单 · 深色](images/R177-macos-menu-dark.png)](images/R177-macos-menu-dark.png) |
| 外观子菜单 | [![外观子菜单 · 浅色](images/R177-macos-appearance-light.png)](images/R177-macos-appearance-light.png) | [![外观子菜单 · 深色](images/R177-macos-appearance-dark.png)](images/R177-macos-appearance-dark.png) |
| 引擎连接 | [![引擎连接 · 浅色](images/R177-macos-settings-engine-light.png)](images/R177-macos-settings-engine-light.png) | [![引擎连接 · 深色](images/R177-macos-settings-engine-dark.png)](images/R177-macos-settings-engine-dark.png) |
| 桌面集成 | [![桌面集成 · 浅色](images/R177-macos-settings-desktop-light.png)](images/R177-macos-settings-desktop-light.png) | [![桌面集成 · 深色](images/R177-macos-settings-desktop-dark.png)](images/R177-macos-settings-desktop-dark.png) |
| 远程设备 | [![远程设备 · 浅色](images/R177-macos-settings-remote-light.png)](images/R177-macos-settings-remote-light.png) | [![远程设备 · 深色](images/R177-macos-settings-remote-dark.png)](images/R177-macos-settings-remote-dark.png) |
| 社区扩展 | [![社区扩展 · 浅色](images/R177-macos-settings-extensions-light.png)](images/R177-macos-settings-extensions-light.png) | [![社区扩展 · 深色](images/R177-macos-settings-extensions-dark.png)](images/R177-macos-settings-extensions-dark.png) |
| 模型请求 | [![模型请求 · 浅色](images/R177-macos-settings-model-light.png)](images/R177-macos-settings-model-light.png) | [![模型请求 · 深色](images/R177-macos-settings-model-dark.png)](images/R177-macos-settings-model-dark.png) |
| 数据目录 | [![数据目录 · 浅色](images/R177-macos-settings-data-light.png)](images/R177-macos-settings-data-light.png) | [![数据目录 · 深色](images/R177-macos-settings-data-dark.png)](images/R177-macos-settings-data-dark.png) |
| 连接代理 | [![连接代理 · 浅色](images/R177-macos-settings-proxy-light.png)](images/R177-macos-settings-proxy-light.png) | [![连接代理 · 深色](images/R177-macos-settings-proxy-dark.png)](images/R177-macos-settings-proxy-dark.png) |
| MCP stdio | [![MCP stdio · 浅色](images/R177-macos-settings-mcp-light.png)](images/R177-macos-settings-mcp-light.png) | [![MCP stdio · 深色](images/R177-macos-settings-mcp-dark.png)](images/R177-macos-settings-mcp-dark.png) |
| 待办 · 未连接 | [![待办 · 未连接 · 浅色](images/R177-macos-todo-light.png)](images/R177-macos-todo-light.png) | [![待办 · 未连接 · 深色](images/R177-macos-todo-dark.png)](images/R177-macos-todo-dark.png) |
| 已连接 · 暂无会话 | [![已连接 · 暂无会话 · 浅色](images/R177-macos-home-light.png)](images/R177-macos-home-light.png) | [![已连接 · 暂无会话 · 深色](images/R177-macos-home-dark.png)](images/R177-macos-home-dark.png) |
| 已连接 · 尚无已管理账号 | [![已连接 · 尚无已管理账号 · 浅色](images/R177-macos-account-light.png)](images/R177-macos-account-light.png) | [![已连接 · 尚无已管理账号 · 深色](images/R177-macos-account-dark.png)](images/R177-macos-account-dark.png) |
| 已连接 · 待办 0 项 | [![已连接 · 待办 0 项 · 浅色](images/R177-macos-online-todo-light.png)](images/R177-macos-online-todo-light.png) | [![已连接 · 待办 0 项 · 深色](images/R177-macos-online-todo-dark.png)](images/R177-macos-online-todo-dark.png) |
| 传送门 · 暂存区 0 项 | [![传送门 · 暂存区 0 项 · 浅色](images/R177-macos-online-portal-light.png)](images/R177-macos-online-portal-light.png) | [![传送门 · 暂存区 0 项 · 深色](images/R177-macos-online-portal-dark.png)](images/R177-macos-online-portal-dark.png) |

### 模型请求 · 默认字号滚动对照

同一完整 ZIP 的「应用外观」和工作台设置均未提供独立字号选项。以下使用默认字号，未调整整体缩放，**未验证 24 px 大字号**。打开「添加账号」后未填写或保存任何内容。向下滚动后，左侧仍高亮「模型请求」，右侧可见「保存输出上限」、数据目录和连接代理。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 添加账号 · 空表单 | [![空表单 · 浅色](images/R178-macos-form-light.png)](images/R178-macos-form-light.png) | [![空表单 · 深色](images/R178-macos-form-dark.png)](images/R178-macos-form-dark.png) |
| 向下滚动后 | [![模型请求滚动后 · 浅色](images/R178-macos-account-scroll-light.png)](images/R178-macos-account-scroll-light.png) | [![模型请求滚动后 · 深色](images/R178-macos-account-scroll-dark.png)](images/R178-macos-account-scroll-dark.png) |

## Windows 聊天：首页选型与首发（S11563）

Windows x64 真机，r5 完整版与 `b9f1529b` 桌面开发构建连接同一版 r5 随包 Host，使用相同的本地合成模型目录、独立数据目录。非活动私有桌面，系统 168 DPI，Qt 有效 96 DPI。以下均为未经裁剪、缩放的 956×676 原窗；内容区 900×620，首页输入框左沿距内容区左界 256 像素。

| r5 空首页：只有权限 | r5 已有会话：模型与推理可见 |
| --- | --- |
| ![r5 连接后空首页](images/S11563-win-r5-home.png) | ![r5 已有会话 Stone 与 High](images/S11563-win-r5-session.png) |
| **合入版空首页：Paper、默认** | **首发前改选 Stone、High** |
| ![空首页读取模型目录](images/S11563-win-home.png) | ![首页选择模型与推理强度](images/S11563-win-selected.png) |
| **首发与回环回复** | **已有会话与侧栏菜单** |
| ![首发后显示 Ack win11563](images/S11563-win-reply.png) | ![已有会话的删除项禁用](images/S11563-win-session.png) |

本地回环服务只收到一次 `win11563`，请求携带 `model=stone`、`reasoning_effort=high`，流式回复显示在新会话中。已有会话独立读回 Stone、High。Windows r5 Host 报告不支持永久删除，点击灰色「删除…」未打开确认框；不计为实机删除通过。

## Windows x64 完整版原窗

### 小埃首页 · Windows x64 r5（R358）

从 [r5 完整版](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-windows-x64-v0.1.0-r5)（`11493337`）解压、搬移并验包后启动。两张原图均来自 Windows 非活动私有桌面，使用独立数据目录和软件渲染，未连接 DSH。系统为 168 DPI，Qt 有效 96 DPI，客户区 900×620，未裁剪或缩放。

| 浅色 | 深色 |
| --- | --- |
| [![Windows r5 浅色聊天首页](images/R358-windows-chat-light.png)](images/R358-windows-chat-light.png) | [![Windows r5 深色聊天首页](images/R358-windows-chat-dark.png)](images/R358-windows-chat-dark.png) |

两张图在 y=358 处的可见窗口左界均为 x=28，侧栏右界为 x=268，输入框左沿为 x=284。扣除窗口留边，输入框左沿位于 x=256，距侧栏 16 像素。

### 已连接本机宿主的完整包 · `6396896f`

`6396896f` · Windows x64 完整包。使用隔离的合成资料，在非输入私有桌面连接随包启动的本机宿主。以下是应用原窗，不是前台毛玻璃实拍。引擎和远程设备页滚动到不显示连接地址或设备标识的位置。

系统为 168 DPI（175%）。标注 120% 的账号页在此基础上将应用整体放大到 1.2 倍（合计 210%），不是单独放大字体。两种主题均已读回宿主，尚无已管理账号。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 首页 | [![首页 · 浅色](images/R178-windows-chat-light.png)](images/R178-windows-chat-light.png) | [![首页 · 深色](images/R178-windows-chat-dark.png)](images/R178-windows-chat-dark.png) |
| 标题菜单 | [![标题菜单 · 浅色](images/R178-windows-menu-light.png)](images/R178-windows-menu-light.png) | [![标题菜单 · 深色](images/R178-windows-menu-dark.png)](images/R178-windows-menu-dark.png) |
| 外观子菜单 | [![外观子菜单 · 浅色](images/R178-windows-appearance-light.png)](images/R178-windows-appearance-light.png) | [![外观子菜单 · 深色](images/R178-windows-appearance-dark.png)](images/R178-windows-appearance-dark.png) |
| 应用外观 | [![应用外观 · 浅色](images/R178-windows-appearance-dialog-light.png)](images/R178-windows-appearance-dialog-light.png) | [![应用外观 · 深色](images/R178-windows-appearance-dialog-dark.png)](images/R178-windows-appearance-dialog-dark.png) |
| 本机引擎已连接 · 桌面集成 | [![本机引擎已连接 · 桌面集成 · 浅色](images/R178-windows-settings-engine-desktop-light.png)](images/R178-windows-settings-engine-desktop-light.png) | [![本机引擎已连接 · 桌面集成 · 深色](images/R178-windows-settings-engine-desktop-dark.png)](images/R178-windows-settings-engine-desktop-dark.png) |
| 远程设备 · 在线设备列表 | [![远程设备 · 在线设备列表 · 浅色](images/R178-windows-settings-remote-light.png)](images/R178-windows-settings-remote-light.png) | [![远程设备 · 在线设备列表 · 深色](images/R178-windows-settings-remote-dark.png)](images/R178-windows-settings-remote-dark.png) |
| 社区扩展 | [![社区扩展 · 浅色](images/R178-windows-settings-extensions-light.png)](images/R178-windows-settings-extensions-light.png) | [![社区扩展 · 深色](images/R178-windows-settings-extensions-dark.png)](images/R178-windows-settings-extensions-dark.png) |
| 模型请求 · 尚无已管理账号 · 1470×1120 | [![模型请求 · 尚无已管理账号 · 1470×1120 · 浅色](images/R178-windows-account-light.png)](images/R178-windows-account-light.png) | [![模型请求 · 尚无已管理账号 · 1470×1120 · 深色](images/R178-windows-account-dark.png)](images/R178-windows-account-dark.png) |
| 模型账号 · 120% · 1764×1344 | [![模型账号 · 120% · 1764×1344 · 浅色](images/R178-windows-account-zoom120-light.png)](images/R178-windows-account-zoom120-light.png) | [![模型账号 · 120% · 1764×1344 · 深色](images/R178-windows-account-zoom120-dark.png)](images/R178-windows-account-zoom120-dark.png) |
| 模型账号 · 120% · 滚动后 | [![模型账号 · 120% · 滚动后 · 浅色](images/R178-windows-account-zoom120-scroll-light.png)](images/R178-windows-account-zoom120-scroll-light.png) | [![模型账号 · 120% · 滚动后 · 深色](images/R178-windows-account-zoom120-scroll-dark.png)](images/R178-windows-account-zoom120-scroll-dark.png) |
| 数据目录 | [![数据目录 · 浅色](images/R178-windows-settings-data-light.png)](images/R178-windows-settings-data-light.png) | [![数据目录 · 深色](images/R178-windows-settings-data-dark.png)](images/R178-windows-settings-data-dark.png) |
| 连接代理 | [![连接代理 · 浅色](images/R178-windows-settings-proxy-light.png)](images/R178-windows-settings-proxy-light.png) | [![连接代理 · 深色](images/R178-windows-settings-proxy-dark.png)](images/R178-windows-settings-proxy-dark.png) |
| MCP stdio | [![MCP stdio · 浅色](images/R178-windows-settings-mcp-light.png)](images/R178-windows-settings-mcp-light.png) | [![MCP stdio · 深色](images/R178-windows-settings-mcp-dark.png)](images/R178-windows-settings-mcp-dark.png) |
| 待办 · 0 项 | [![待办 · 0 项 · 浅色](images/R178-windows-todo-light.png)](images/R178-windows-todo-light.png) | [![待办 · 0 项 · 深色](images/R178-windows-todo-dark.png)](images/R178-windows-todo-dark.png) |
| 传送门 · 暂存区 0 项 | [![传送门 · 暂存区 0 项 · 浅色](images/R178-windows-portal-light.png)](images/R178-windows-portal-light.png) | [![传送门 · 暂存区 0 项 · 深色](images/R178-windows-portal-dark.png)](images/R178-windows-portal-dark.png) |

## Linux r7 候选传送门

`0.1.0+r177.full1` 完整包，Ubuntu 26.04、Qt 6.10.2、私有 Xvfb 和 Openbox。以下均为 1.75× 应用原窗，不是 r6 原图或 GXDE OS 实机验收。

在 96 DPI 显示上分别使用 Qt Quick 软件绘制与 OpenGL（软件渲染）。两组都能打开 734×322 的传送门，并调整到 850×450；同环境下 r6 启动时崩溃。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 软件绘制 · 启动 | [![软件绘制 · 启动 · 浅色](images/R177-linux-r7-portal-software-first-light.png)](images/R177-linux-r7-portal-software-first-light.png) | [![软件绘制 · 启动 · 深色](images/R177-linux-r7-portal-software-first-dark.png)](images/R177-linux-r7-portal-software-first-dark.png) |
| 软件绘制 · 调整窗口后 | [![软件绘制 · 调整窗口后 · 浅色](images/R177-linux-r7-portal-software-resized-light.png)](images/R177-linux-r7-portal-software-resized-light.png) | [![软件绘制 · 调整窗口后 · 深色](images/R177-linux-r7-portal-software-resized-dark.png)](images/R177-linux-r7-portal-software-resized-dark.png) |
| OpenGL · 启动 | [![OpenGL · 启动 · 浅色](images/R177-linux-r7-portal-opengl-first-light.png)](images/R177-linux-r7-portal-opengl-first-light.png) | [![OpenGL · 启动 · 深色](images/R177-linux-r7-portal-opengl-first-dark.png)](images/R177-linux-r7-portal-opengl-first-dark.png) |
| OpenGL · 调整窗口后 | [![OpenGL · 调整窗口后 · 浅色](images/R177-linux-r7-portal-opengl-resized-light.png)](images/R177-linux-r7-portal-opengl-resized-light.png) | [![OpenGL · 调整窗口后 · 深色](images/R177-linux-r7-portal-opengl-resized-dark.png)](images/R177-linux-r7-portal-opengl-resized-dark.png) |

在 168 DPI 显示上使用软件绘制。空暂存区在连接前后都显示「0 项」。选中 `sample.png` 后，中文展开为 734×660，英文为 734×712；移出窗口后均收紧到 560×266，返回后恢复原高度。`en` 和 `zh-cn` 为字体回退设置。键盘预览返回时保留蓝色焦点框，鼠标返回与初次选中相同。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 本地暂存 · 0 项 | [![本地暂存 · 0 项 · 浅色](images/R177-linux-r7-portal-offline-light.png)](images/R177-linux-r7-portal-offline-light.png) | [![本地暂存 · 0 项 · 深色](images/R177-linux-r7-portal-offline-dark.png)](images/R177-linux-r7-portal-offline-dark.png) |
| 键盘打开预览后返回 | [![键盘打开预览后返回 · 浅色](images/R177-linux-r7-portal-focus-keyboard-return-light.png)](images/R177-linux-r7-portal-focus-keyboard-return-light.png) | [![键盘打开预览后返回 · 深色](images/R177-linux-r7-portal-focus-keyboard-return-dark.png)](images/R177-linux-r7-portal-focus-keyboard-return-dark.png) |
| 紧凑态 · 键盘焦点 | [![紧凑态 · 键盘焦点 · 浅色](images/R177-linux-r7-portal-focus-compact-keyboard-light.png)](images/R177-linux-r7-portal-focus-compact-keyboard-light.png) | [![紧凑态 · 键盘焦点 · 深色](images/R177-linux-r7-portal-focus-compact-keyboard-dark.png)](images/R177-linux-r7-portal-focus-compact-keyboard-dark.png) |
| 中文 · en · 选中与返回 | [![中文 · en · 选中与返回 · 浅色](images/R177-linux-r7-portal-zh_CN-en-selected-light.png)](images/R177-linux-r7-portal-zh_CN-en-selected-light.png) | [![中文 · en · 选中与返回 · 深色](images/R177-linux-r7-portal-zh_CN-en-selected-dark.png)](images/R177-linux-r7-portal-zh_CN-en-selected-dark.png) |
| 中文 · en · 紧凑 | [![中文 · en · 紧凑 · 浅色](images/R177-linux-r7-portal-zh_CN-en-compact-light.png)](images/R177-linux-r7-portal-zh_CN-en-compact-light.png) | [![中文 · en · 紧凑 · 深色](images/R177-linux-r7-portal-zh_CN-en-compact-dark.png)](images/R177-linux-r7-portal-zh_CN-en-compact-dark.png) |
| 中文 · zh-cn · 选中与返回 | [![中文 · zh-cn · 选中与返回 · 浅色](images/R177-linux-r7-portal-zh_CN-zh-cn-selected-light.png)](images/R177-linux-r7-portal-zh_CN-zh-cn-selected-light.png) | [![中文 · zh-cn · 选中与返回 · 深色](images/R177-linux-r7-portal-zh_CN-zh-cn-selected-dark.png)](images/R177-linux-r7-portal-zh_CN-zh-cn-selected-dark.png) |
| 中文 · zh-cn · 紧凑 | [![中文 · zh-cn · 紧凑 · 浅色](images/R177-linux-r7-portal-zh_CN-zh-cn-compact-light.png)](images/R177-linux-r7-portal-zh_CN-zh-cn-compact-light.png) | [![中文 · zh-cn · 紧凑 · 深色](images/R177-linux-r7-portal-zh_CN-zh-cn-compact-dark.png)](images/R177-linux-r7-portal-zh_CN-zh-cn-compact-dark.png) |
| 英文 · en · 选中与返回 | [![英文 · en · 选中与返回 · 浅色](images/R177-linux-r7-portal-en_US-en-selected-light.png)](images/R177-linux-r7-portal-en_US-en-selected-light.png) | [![英文 · en · 选中与返回 · 深色](images/R177-linux-r7-portal-en_US-en-selected-dark.png)](images/R177-linux-r7-portal-en_US-en-selected-dark.png) |
| 英文 · en · 紧凑 | [![英文 · en · 紧凑 · 浅色](images/R177-linux-r7-portal-en_US-en-compact-light.png)](images/R177-linux-r7-portal-en_US-en-compact-light.png) | [![英文 · en · 紧凑 · 深色](images/R177-linux-r7-portal-en_US-en-compact-dark.png)](images/R177-linux-r7-portal-en_US-en-compact-dark.png) |
| 英文 · zh-cn · 选中与返回 | [![英文 · zh-cn · 选中与返回 · 浅色](images/R177-linux-r7-portal-en_US-zh-cn-selected-light.png)](images/R177-linux-r7-portal-en_US-zh-cn-selected-light.png) | [![英文 · zh-cn · 选中与返回 · 深色](images/R177-linux-r7-portal-en_US-zh-cn-selected-dark.png)](images/R177-linux-r7-portal-en_US-zh-cn-selected-dark.png) |
| 英文 · zh-cn · 紧凑 | [![英文 · zh-cn · 紧凑 · 浅色](images/R177-linux-r7-portal-en_US-zh-cn-compact-light.png)](images/R177-linux-r7-portal-en_US-zh-cn-compact-light.png) | [![英文 · zh-cn · 紧凑 · 深色](images/R177-linux-r7-portal-en_US-zh-cn-compact-dark.png)](images/R177-linux-r7-portal-en_US-zh-cn-compact-dark.png) |

## 历次版本与平台对照

以下各组保留采集时的版本和环境，包括旧版修复前后对照、候选包和独立外观窗口，不代表当前发行包。

## 新版原窗

**GXDE OS 25.5 · 桌面 0.1.0 · [受测源码 `0585f680`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0585f680e9d943fe6fc68be8bd729cc75745cb53)**。以下 32 张为 R156 在同一台 GXDE OS 设备上采集的正式应用原窗。使用独立配置和私有 X11 显示（Xvfb、Qt 6.8.2、GXTK7、软件绘制、1×），不是发行包验收。点击图片查看原尺寸 PNG。

首页和菜单的窗口背景由应用加载：[Grand Prismatic Spring](https://commons.wikimedia.org/wiki/File:Grand_prismatic_spring.jpg)，Jim Peaco / National Park Service，PD-USGov-NPS。未在截图上叠加壁纸或拼接窗口。

[已连接本机引擎](#已连接本机引擎) · [未连接与标题菜单](#未连接与标题菜单) · [Linux 聊天黑屏修复](#linux-聊天首页xcb-黑屏修复服务端隔离) · [工作台设置](#工作台设置) · [三端模型账号与传送门](#三端模型账号与传送门) · [传送门行高](#linux-传送门行高服务端隔离) · [待办主题](#待办主题服务端隔离) · [历史截图](#历史截图)

### 已连接本机引擎

在设置中启动[GXDE AIOS 宿主 `cc79eff1`](https://github.com/jiwangyihao/gxde-aios-v3/commit/cc79eff1615e2a65e88324562565a2304df2951d)（DSH 0.2.2-rc.1、Node 24.12.0）。「已登录 DSH」指桌面已连到本机引擎，不代表已配置模型账号或完成对话。新配置没有会话，待办和暂存区均已读取，结果为 0 项。

| 窗口与状态 | 浅色 | 深色 |
| --- | --- | --- |
| 首页 · 暂无会话 · 1000×700 | [![首页 · 暂无会话 · 1000×700 · 浅色](images/R156-home-light.png)](images/R156-home-light.png) | [![首页 · 暂无会话 · 1000×700 · 深色](images/R156-home-dark.png)](images/R156-home-dark.png) |
| 设置 · 已登录 DSH · 840×640 | [![设置 · 已登录 DSH · 840×640 · 浅色](images/R156-running-light.png)](images/R156-running-light.png) | [![设置 · 已登录 DSH · 840×640 · 深色](images/R156-running-dark.png)](images/R156-running-dark.png) |
| 待办 · 0 项 · 320×136 | [![待办 · 0 项 · 320×136 · 浅色](images/R156-online-todo-light.png)](images/R156-online-todo-light.png) | [![待办 · 0 项 · 320×136 · 深色](images/R156-online-todo-dark.png)](images/R156-online-todo-dark.png) |
| 传送门 · 0 项 · 420×184 | [![传送门 · 0 项 · 420×184 · 浅色](images/R156-online-portal-light.png)](images/R156-online-portal-light.png) | [![传送门 · 0 项 · 420×184 · 深色](images/R156-online-portal-dark.png)](images/R156-online-portal-dark.png) |

私有显示没有提供窗口切换和置顶保证。传送门中的相关提示与暂存区连接状态无关。

### 未连接与标题菜单

未启动本机引擎，也未连接外部 DSH。首页提示连接主机，待办需要核对，暂存区只读。「未读取」不是「0 项」。

| 窗口与状态 | 浅色 | 深色 |
| --- | --- | --- |
| 首页 · 连接 DSH · 1000×700 | [![首页 · 连接 DSH · 1000×700 · 浅色](images/R156-chat-light.png)](images/R156-chat-light.png) | [![首页 · 连接 DSH · 1000×700 · 深色](images/R156-chat-dark.png)](images/R156-chat-dark.png) |
| 标题菜单 · 1000×700 | [![标题菜单 · 1000×700 · 浅色](images/R156-menu-light.png)](images/R156-menu-light.png) | [![标题菜单 · 1000×700 · 深色](images/R156-menu-dark.png)](images/R156-menu-dark.png) |
| 外观子菜单 · 1000×700 | [![外观子菜单 · 1000×700 · 浅色](images/R156-appearance-light.png)](images/R156-appearance-light.png) | [![外观子菜单 · 1000×700 · 深色](images/R156-appearance-dark.png)](images/R156-appearance-dark.png) |
| 待办 · 未连接 · 320×154 | [![待办 · 未连接 · 320×154 · 浅色](images/R156-todo-light.png)](images/R156-todo-light.png) | [![待办 · 未连接 · 320×154 · 深色](images/R156-todo-dark.png)](images/R156-todo-dark.png) |
| 传送门 · 未读取 · 420×220 | [![传送门 · 未读取 · 420×220 · 浅色](images/R156-portal-light.png)](images/R156-portal-light.png) | [![传送门 · 未读取 · 420×220 · 深色](images/R156-portal-dark.png)](images/R156-portal-dark.png) |

### 工作台设置

以下均为未连接 DSH 的设置窗口（840×640）。展示八个导航项中的七项，不含模型请求表单。数据目录、连接代理和 MCP stdio 共用滚动区域，当前项以左侧高亮为准。

| 窗口与状态 | 浅色 | 深色 |
| --- | --- | --- |
| 引擎连接 | [![引擎连接 · 浅色](images/R156-settings-engine-light.png)](images/R156-settings-engine-light.png) | [![引擎连接 · 深色](images/R156-settings-engine-dark.png)](images/R156-settings-engine-dark.png) |
| 桌面集成 | [![桌面集成 · 浅色](images/R156-settings-desktop-light.png)](images/R156-settings-desktop-light.png) | [![桌面集成 · 深色](images/R156-settings-desktop-dark.png)](images/R156-settings-desktop-dark.png) |
| 远程设备 | [![远程设备 · 浅色](images/R156-settings-remote-light.png)](images/R156-settings-remote-light.png) | [![远程设备 · 深色](images/R156-settings-remote-dark.png)](images/R156-settings-remote-dark.png) |
| 社区扩展 | [![社区扩展 · 浅色](images/R156-settings-extensions-light.png)](images/R156-settings-extensions-light.png) | [![社区扩展 · 深色](images/R156-settings-extensions-dark.png)](images/R156-settings-extensions-dark.png) |
| 数据目录 | [![数据目录 · 浅色](images/R156-settings-data-light.png)](images/R156-settings-data-light.png) | [![数据目录 · 深色](images/R156-settings-data-dark.png)](images/R156-settings-data-dark.png) |
| 连接代理 | [![连接代理 · 浅色](images/R156-settings-proxy-light.png)](images/R156-settings-proxy-light.png) | [![连接代理 · 深色](images/R156-settings-proxy-dark.png)](images/R156-settings-proxy-dark.png) |
| MCP stdio | [![MCP stdio · 浅色](images/R156-settings-mcp-light.png)](images/R156-settings-mcp-light.png) | [![MCP stdio · 深色](images/R156-settings-mcp-dark.png)](images/R156-settings-mcp-dark.png) |

## Linux 与 macOS M5 双主题对照

每张图左侧为 Linux，右侧为 macOS M5（[R160 `70d9271ac0`](https://github.com/jiwangyihao/gxde-aios-v3/commit/70d9271ac06071d7b030a01419fbf4fec8982c8c)）。前八组左侧取自 [R156 的 GXDE OS 隔离显示](#新版原窗)，仅模型账号取自 [R160 的 Linux 隔离桌面](#三端模型账号与传送门)。点击对照图放大，或打开对应的 M5 原图。画面使用合成资料，不代表同版逐像素验收。

Linux 首页和菜单带壁纸，M5 为纯色背景。R156 为 1×，M5 为 2×，拼图按栏宽缩放，不能直接比较字号和窗口大小。M5 设置和账号页保留了变暗的父窗口，深色弹窗外沿有明显白边；深色待办圆角外也可见白角。Linux 传送门底部有无法保证置顶的提示，M5 图中没有。

| 状态 · M5 原图尺寸 | 浅色 | 深色 |
| --- | --- | --- |
| 首页 · 暂无会话 · 2360×1560 | [![首页 · 暂无会话 · 浅色对照](images/R173-m5-pair-home-light.png)](images/R173-m5-pair-home-light.png) [M5 原图](images/R173-m5-home-light.png) | [![首页 · 暂无会话 · 深色对照](images/R173-m5-pair-home-dark.png)](images/R173-m5-pair-home-dark.png) [M5 原图](images/R173-m5-home-dark.png) |
| 首页 · 未连接 · 2360×1560 | [![首页 · 未连接 · 浅色对照](images/R173-m5-pair-chat-light.png)](images/R173-m5-pair-chat-light.png) [M5 原图](images/R173-m5-chat-light.png) | [![首页 · 未连接 · 深色对照](images/R173-m5-pair-chat-dark.png)](images/R173-m5-pair-chat-dark.png) [M5 原图](images/R173-m5-chat-dark.png) |
| 标题菜单 · 2360×1560 | [![标题菜单 · 浅色对照](images/R173-m5-pair-menu-light.png)](images/R173-m5-pair-menu-light.png) [M5 原图](images/R173-m5-menu-light.png) | [![标题菜单 · 深色对照](images/R173-m5-pair-menu-dark.png)](images/R173-m5-pair-menu-dark.png) [M5 原图](images/R173-m5-menu-dark.png) |
| 外观子菜单 · 2360×1560 | [![外观子菜单 · 浅色对照](images/R173-m5-pair-appearance-light.png)](images/R173-m5-pair-appearance-light.png) [M5 原图](images/R173-m5-appearance-light.png) | [![外观子菜单 · 深色对照](images/R173-m5-pair-appearance-dark.png)](images/R173-m5-pair-appearance-dark.png) [M5 原图](images/R173-m5-appearance-dark.png) |
| 引擎连接 · 已登录 DSH · 2360×1560 | [![引擎连接 · 已登录 DSH · 浅色对照](images/R173-m5-pair-running-light.png)](images/R173-m5-pair-running-light.png) [M5 原图](images/R173-m5-running-light.png) | [![引擎连接 · 已登录 DSH · 深色对照](images/R173-m5-pair-running-dark.png)](images/R173-m5-pair-running-dark.png) [M5 原图](images/R173-m5-running-dark.png) |
| 引擎连接 · 未连接 · 2360×1560 | [![引擎连接 · 未连接 · 浅色对照](images/R173-m5-pair-settings-engine-light.png)](images/R173-m5-pair-settings-engine-light.png) [M5 原图](images/R173-m5-settings-engine-light.png) | [![引擎连接 · 未连接 · 深色对照](images/R173-m5-pair-settings-engine-dark.png)](images/R173-m5-pair-settings-engine-dark.png) [M5 原图](images/R173-m5-settings-engine-dark.png) |
| 传送门 · 0 项 · 840×368 | [![传送门 · 0 项 · 浅色对照](images/R173-m5-pair-online-portal-light.png)](images/R173-m5-pair-online-portal-light.png) [M5 原图](images/R173-m5-online-portal-light.png) | [![传送门 · 0 项 · 深色对照](images/R173-m5-pair-online-portal-dark.png)](images/R173-m5-pair-online-portal-dark.png) [M5 原图](images/R173-m5-online-portal-dark.png) |
| 待办 · 0 项 · 640×272 | [![待办 · 0 项 · 浅色对照](images/R173-m5-pair-online-todo-light.png)](images/R173-m5-pair-online-todo-light.png) [M5 原图](images/R173-m5-online-todo-light.png) | [![待办 · 0 项 · 深色对照](images/R173-m5-pair-online-todo-dark.png)](images/R173-m5-pair-online-todo-dark.png) [M5 原图](images/R173-m5-online-todo-dark.png) |
| 模型账号 · 尚无已管理账号 · 2360×1560 | [![模型账号 · 尚无已管理账号 · 浅色对照](images/R173-m5-pair-account-light.png)](images/R173-m5-pair-account-light.png) [M5 原图](images/R173-m5-account-light.png) | [![模型账号 · 尚无已管理账号 · 深色对照](images/R173-m5-pair-account-dark.png)](images/R173-m5-pair-account-dark.png) [M5 原图](images/R173-m5-account-dark.png) |
### macOS · 工作台设置与模型账号

**R173 · Apple M5 前台实拍**。桌面应用未连接 DSH。引擎连接和模型账号位于同一张设置面板，切换页面时外框不变。原图保留背后的聊天窗口（2360×1560 像素）。

| 设置页 | 浅色 | 深色 |
| --- | --- | --- |
| 引擎连接 | [![M5 引擎连接 · 浅色](images/R173-macos-settings-engine-light.png)](images/R173-macos-settings-engine-light.png) | [![M5 引擎连接 · 深色](images/R173-macos-settings-engine-dark.png)](images/R173-macos-settings-engine-dark.png) |
| 模型请求 · 模型账号 | [![M5 模型账号 · 浅色](images/R173-macos-account-light.png)](images/R173-macos-account-light.png) | [![M5 模型账号 · 深色](images/R173-macos-account-dark.png)](images/R173-macos-account-dark.png) |

## Windows x64 · 深色工作台设置与模型账号

**R175 · `60872436` 完整包**。两张原图均在 Windows 私有桌面（168 DPI）采集，尺寸为 1470×1120。这不是前台实拍，受测包也不是公开发行版。

「引擎连接」显示已登录 DSH，本机引擎已连接。切换到「模型请求」后，桌面宿主的账号列表已读取，尚无已管理账号。新会话沿用宿主原有默认配置。

| 引擎连接 · 本机引擎已连接 | 模型请求 · 模型账号列表为空 |
| --- | --- |
| [![Windows 深色设置 · 本机引擎已连接](images/R175-windows-settings-engine-dark.png)](images/R175-windows-settings-engine-dark.png) | [![Windows 深色模型账号 · 尚无已管理账号](images/R175-windows-account-dark.png)](images/R175-windows-account-dark.png) |

<a id="windows-模型账号与传送门"></a>

## 三端模型账号与传送门

### 模型请求 · 尚无已管理账号

**R160 · 候选 `70d9271a`**。Linux 在隔离桌面采集，macOS 和 Windows 为非前台采集。原图只展示窗口状态，不代表前台交互或三端验收通过。

三端均已读取桌面宿主的账号列表，尚无已管理账号，新会话沿用宿主原有默认配置。账号列表为空不等于引擎断开，可对照旧版 `490ef5dd` 的 [Windows 引擎连接深色原图（1470×1120）](images/R160-windows-engine-dark.png)。

| 平台 · 原图尺寸 | 浅色 | 深色 |
| --- | --- | --- |
| Linux · 1470×1120 | [![Linux 模型账号 · 尚无已管理账号 · 浅色](images/R160-linux-account-light.png)](images/R160-linux-account-light.png) | [![Linux 模型账号 · 尚无已管理账号 · 深色](images/R160-linux-account-dark.png)](images/R160-linux-account-dark.png) |
| macOS · 1760×1360 | [![macOS 模型账号 · 尚无已管理账号 · 浅色](images/R160-macos-account-light.png)](images/R160-macos-account-light.png) | [![macOS 模型账号 · 尚无已管理账号 · 深色](images/R160-macos-account-dark.png)](images/R160-macos-account-dark.png) |
| Windows · 1470×1120 | [![Windows 模型账号 · 尚无已管理账号 · 浅色](images/R160-windows-account-light.png)](images/R160-windows-account-light.png) | [![Windows 模型账号 · 尚无已管理账号 · 深色](images/R160-windows-account-dark.png)](images/R160-windows-account-dark.png) |

#### 字号与缩放对照

macOS 的 24 px 原图中，账号操作按钮分成两行；向下滚动可见「提供者 / 模型」和「输出上限」。Linux 2× 和 Windows 120% 均为整体缩放，不能据此判断单独放大文字的效果。以下均非系统大字号验收。

| 采集条件 · 原图尺寸 | 浅色 | 深色 |
| --- | --- | --- |
| Linux 隔离 · 2× · 1680×1280 | [![Linux 隔离 · 2× · 浅色](images/R160-linux-account-2x-light.png)](images/R160-linux-account-2x-light.png) | [![Linux 隔离 · 2× · 深色](images/R160-linux-account-2x-dark.png)](images/R160-linux-account-2x-dark.png) |
| macOS · 24 px · 1760×1360 | [![macOS · 24 px · 浅色](images/R160-macos-account-24px-light.png)](images/R160-macos-account-24px-light.png) | [![macOS · 24 px · 深色](images/R160-macos-account-24px-dark.png)](images/R160-macos-account-24px-dark.png) |
| macOS · 24 px 滚动后 · 1760×1360 | [![macOS · 24 px 滚动后 · 浅色](images/R160-macos-account-24px-scroll-light.png)](images/R160-macos-account-24px-scroll-light.png) | [![macOS · 24 px 滚动后 · 深色](images/R160-macos-account-24px-scroll-dark.png)](images/R160-macos-account-24px-scroll-dark.png) |
| Windows · 整体缩放 120% · 1764×1344 | [![Windows · 整体缩放 120% · 浅色](images/R160-windows-account-zoom120-light.png)](images/R160-windows-account-zoom120-light.png) | [![Windows · 整体缩放 120% · 深色](images/R160-windows-account-zoom120-dark.png)](images/R160-windows-account-zoom120-dark.png) |
| Windows · 整体缩放 120% 滚动后 · 1764×1344 | [![Windows · 整体缩放 120% 滚动后 · 浅色](images/R160-windows-account-zoom120-scroll-light.png)](images/R160-windows-account-zoom120-scroll-light.png) | [![Windows · 整体缩放 120% 滚动后 · 深色](images/R160-windows-account-zoom120-scroll-dark.png)](images/R160-windows-account-zoom120-scroll-dark.png) |

### 传送门（Portal）· 图片已选中，内容工厂已展开

[R228 精简态拖柄 · Linux 隔离截图](#传送门精简态拖柄r228)。下方各版本原图保留拍摄时的界面。

#### Linux 传送门行高（服务端隔离）

**R165 · [受测源码 `a9a7ff16ad`](https://github.com/jiwangyihao/gxde-aios-v3/commit/a9a7ff16ad22e4412303b9a504710b60882f70c4)**。以下 24 张原窗来自 Linux 服务端隔离环境，不是 GXDE OS 实机验收。下方各平台实拍保留各自的受测版本。

横向比较同一界面语言下的两种字体回退：`en` 和 `zh-cn` 不改变界面语言。两列的暂存信息和操作行对齐。选中 `sample.png` 后，指针移出窗口，传送门收紧为 560×266，只显示暂存区和操作行；指针返回时重新展开，恢复选中时的高度。

切换界面语言后，展开窗口从中文的 734×660 增至英文的 734×712。英文操作标题需要更多行，例如「用默认应用打开」占两行，`Open in default app` 占三行。这 52 像素的高度差来自译文换行，不是字体回退造成的。

| 界面语言 · 主题 · 状态 | 字体回退 `en` | 字体回退 `zh-cn` |
| --- | --- | --- |
| 中文 · 浅色 · 已选中 | [![Linux 隔离 · 中文 · 浅色 · 已选中 · en 回退](images/R165-linux-portal-zh_CN-en-light-selected.png)](images/R165-linux-portal-zh_CN-en-light-selected.png) | [![Linux 隔离 · 中文 · 浅色 · 已选中 · zh-cn 回退](images/R165-linux-portal-zh_CN-zh-cn-light-selected.png)](images/R165-linux-portal-zh_CN-zh-cn-light-selected.png) |
| 中文 · 浅色 · 指针移出后收紧 | [![Linux 隔离 · 中文 · 浅色 · 指针移出后收紧 · en 回退](images/R165-linux-portal-zh_CN-en-light-compact.png)](images/R165-linux-portal-zh_CN-en-light-compact.png) | [![Linux 隔离 · 中文 · 浅色 · 指针移出后收紧 · zh-cn 回退](images/R165-linux-portal-zh_CN-zh-cn-light-compact.png)](images/R165-linux-portal-zh_CN-zh-cn-light-compact.png) |
| 中文 · 浅色 · 指针返回后展开 | [![Linux 隔离 · 中文 · 浅色 · 指针返回后展开 · en 回退](images/R165-linux-portal-zh_CN-en-light-return.png)](images/R165-linux-portal-zh_CN-en-light-return.png) | [![Linux 隔离 · 中文 · 浅色 · 指针返回后展开 · zh-cn 回退](images/R165-linux-portal-zh_CN-zh-cn-light-return.png)](images/R165-linux-portal-zh_CN-zh-cn-light-return.png) |
| 中文 · 深色 · 已选中 | [![Linux 隔离 · 中文 · 深色 · 已选中 · en 回退](images/R165-linux-portal-zh_CN-en-dark-selected.png)](images/R165-linux-portal-zh_CN-en-dark-selected.png) | [![Linux 隔离 · 中文 · 深色 · 已选中 · zh-cn 回退](images/R165-linux-portal-zh_CN-zh-cn-dark-selected.png)](images/R165-linux-portal-zh_CN-zh-cn-dark-selected.png) |
| 中文 · 深色 · 指针移出后收紧 | [![Linux 隔离 · 中文 · 深色 · 指针移出后收紧 · en 回退](images/R165-linux-portal-zh_CN-en-dark-compact.png)](images/R165-linux-portal-zh_CN-en-dark-compact.png) | [![Linux 隔离 · 中文 · 深色 · 指针移出后收紧 · zh-cn 回退](images/R165-linux-portal-zh_CN-zh-cn-dark-compact.png)](images/R165-linux-portal-zh_CN-zh-cn-dark-compact.png) |
| 中文 · 深色 · 指针返回后展开 | [![Linux 隔离 · 中文 · 深色 · 指针返回后展开 · en 回退](images/R165-linux-portal-zh_CN-en-dark-return.png)](images/R165-linux-portal-zh_CN-en-dark-return.png) | [![Linux 隔离 · 中文 · 深色 · 指针返回后展开 · zh-cn 回退](images/R165-linux-portal-zh_CN-zh-cn-dark-return.png)](images/R165-linux-portal-zh_CN-zh-cn-dark-return.png) |
| 英文 · 浅色 · 已选中 | [![Linux 隔离 · 英文 · 浅色 · 已选中 · en 回退](images/R165-linux-portal-en_US-en-light-selected.png)](images/R165-linux-portal-en_US-en-light-selected.png) | [![Linux 隔离 · 英文 · 浅色 · 已选中 · zh-cn 回退](images/R165-linux-portal-en_US-zh-cn-light-selected.png)](images/R165-linux-portal-en_US-zh-cn-light-selected.png) |
| 英文 · 浅色 · 指针移出后收紧 | [![Linux 隔离 · 英文 · 浅色 · 指针移出后收紧 · en 回退](images/R165-linux-portal-en_US-en-light-compact.png)](images/R165-linux-portal-en_US-en-light-compact.png) | [![Linux 隔离 · 英文 · 浅色 · 指针移出后收紧 · zh-cn 回退](images/R165-linux-portal-en_US-zh-cn-light-compact.png)](images/R165-linux-portal-en_US-zh-cn-light-compact.png) |
| 英文 · 浅色 · 指针返回后展开 | [![Linux 隔离 · 英文 · 浅色 · 指针返回后展开 · en 回退](images/R165-linux-portal-en_US-en-light-return.png)](images/R165-linux-portal-en_US-en-light-return.png) | [![Linux 隔离 · 英文 · 浅色 · 指针返回后展开 · zh-cn 回退](images/R165-linux-portal-en_US-zh-cn-light-return.png)](images/R165-linux-portal-en_US-zh-cn-light-return.png) |
| 英文 · 深色 · 已选中 | [![Linux 隔离 · 英文 · 深色 · 已选中 · en 回退](images/R165-linux-portal-en_US-en-dark-selected.png)](images/R165-linux-portal-en_US-en-dark-selected.png) | [![Linux 隔离 · 英文 · 深色 · 已选中 · zh-cn 回退](images/R165-linux-portal-en_US-zh-cn-dark-selected.png)](images/R165-linux-portal-en_US-zh-cn-dark-selected.png) |
| 英文 · 深色 · 指针移出后收紧 | [![Linux 隔离 · 英文 · 深色 · 指针移出后收紧 · en 回退](images/R165-linux-portal-en_US-en-dark-compact.png)](images/R165-linux-portal-en_US-en-dark-compact.png) | [![Linux 隔离 · 英文 · 深色 · 指针移出后收紧 · zh-cn 回退](images/R165-linux-portal-en_US-zh-cn-dark-compact.png)](images/R165-linux-portal-en_US-zh-cn-dark-compact.png) |
| 英文 · 深色 · 指针返回后展开 | [![Linux 隔离 · 英文 · 深色 · 指针返回后展开 · en 回退](images/R165-linux-portal-en_US-en-dark-return.png)](images/R165-linux-portal-en_US-en-dark-return.png) | [![Linux 隔离 · 英文 · 深色 · 指针返回后展开 · zh-cn 回退](images/R165-linux-portal-en_US-zh-cn-dark-return.png)](images/R165-linux-portal-en_US-zh-cn-dark-return.png) |

#### Linux 与 Windows · 选中与预览回焦

**R164 · [受测源码 `8d5d2072`](https://github.com/jiwangyihao/gxde-aios-v3/commit/8d5d207200d9fe08e02eaa5971152e1f18ee866c)**。Linux 取自 GXDE OS rina 的私有 Xvfb/KWin 桌面，Windows 取自非输入私有桌面。以下只对照窗口内的可见状态，不代表前台交互或三端验收通过。

两端都勾选了 `sample.png`，下方显示「已选 1 项」。从预览返回时，键盘打开的预览在缩略图上恢复蓝色焦点框，鼠标打开的预览返回后不显示蓝框。Windows 鼠标打开后按 Esc 返回。紧凑态也用蓝框表示键盘焦点，勾选不变。

Linux 展开时左侧有「拖到这里 / 打开窗口选择」切窗区；Windows 同一状态下暂存区占满整行。紧凑态只显示暂存区和操作行。切窗区是否显示不代表窗口切换已经验证。

| 平台 · 状态 · 原图尺寸 | 浅色 | 深色 |
| --- | --- | --- |
| Linux · 已选中 · 734×660 | [![Linux 传送门 · 已选中 · 浅色](images/R164-linux-portal-selected-light.png)](images/R164-linux-portal-selected-light.png) | [![Linux 传送门 · 已选中 · 深色](images/R164-linux-portal-selected-dark.png)](images/R164-linux-portal-selected-dark.png) |
| Linux · 键盘打开预览后返回 · 734×660 | [![Linux 传送门 · 键盘打开预览后返回 · 浅色](images/R164-linux-portal-keyboard-return-light.png)](images/R164-linux-portal-keyboard-return-light.png) | [![Linux 传送门 · 键盘打开预览后返回 · 深色](images/R164-linux-portal-keyboard-return-dark.png)](images/R164-linux-portal-keyboard-return-dark.png) |
| Linux · 鼠标打开预览后返回 · 734×660 | [![Linux 传送门 · 鼠标打开预览后返回 · 浅色](images/R164-linux-portal-mouse-return-light.png)](images/R164-linux-portal-mouse-return-light.png) | [![Linux 传送门 · 鼠标打开预览后返回 · 深色](images/R164-linux-portal-mouse-return-dark.png)](images/R164-linux-portal-mouse-return-dark.png) |
| Linux · 紧凑态 · 已选中 · 560×266 | [![Linux 传送门 · 紧凑态 · 已选中 · 浅色](images/R164-linux-portal-compact-light.png)](images/R164-linux-portal-compact-light.png) | [![Linux 传送门 · 紧凑态 · 已选中 · 深色](images/R164-linux-portal-compact-dark.png)](images/R164-linux-portal-compact-dark.png) |
| Linux · 紧凑态 · 键盘焦点 · 560×266 | [![Linux 传送门 · 紧凑态 · 键盘焦点 · 浅色](images/R164-linux-portal-compact-keyboard-light.png)](images/R164-linux-portal-compact-keyboard-light.png) | [![Linux 传送门 · 紧凑态 · 键盘焦点 · 深色](images/R164-linux-portal-compact-keyboard-dark.png)](images/R164-linux-portal-compact-keyboard-dark.png) |
| Windows · 已选中 · 735×585 | [![Windows 传送门 · 已选中 · 浅色](images/R164-windows-portal-selected-light.png)](images/R164-windows-portal-selected-light.png) | [![Windows 传送门 · 已选中 · 深色](images/R164-windows-portal-selected-dark.png)](images/R164-windows-portal-selected-dark.png) |
| Windows · 键盘打开预览后返回 · 735×585 | [![Windows 传送门 · 键盘打开预览后返回 · 浅色](images/R164-windows-portal-keyboard-return-light.png)](images/R164-windows-portal-keyboard-return-light.png) | [![Windows 传送门 · 键盘打开预览后返回 · 深色](images/R164-windows-portal-keyboard-return-dark.png)](images/R164-windows-portal-keyboard-return-dark.png) |
| Windows · 鼠标打开预览，Esc 返回 · 735×585 | [![Windows 传送门 · 鼠标打开预览，Esc 返回 · 浅色](images/R164-windows-portal-mouse-return-light.png)](images/R164-windows-portal-mouse-return-light.png) | [![Windows 传送门 · 鼠标打开预览，Esc 返回 · 深色](images/R164-windows-portal-mouse-return-dark.png)](images/R164-windows-portal-mouse-return-dark.png) |
| Windows · 紧凑态 · 已选中 · 560×266 | [![Windows 传送门 · 紧凑态 · 已选中 · 浅色](images/R164-windows-portal-compact-light.png)](images/R164-windows-portal-compact-light.png) | [![Windows 传送门 · 紧凑态 · 已选中 · 深色](images/R164-windows-portal-compact-dark.png)](images/R164-windows-portal-compact-dark.png) |
| Windows · 紧凑态 · 键盘焦点 · 560×266 | [![Windows 传送门 · 紧凑态 · 键盘焦点 · 浅色](images/R164-windows-portal-compact-keyboard-light.png)](images/R164-windows-portal-compact-keyboard-light.png) | [![Windows 传送门 · 紧凑态 · 键盘焦点 · 深色](images/R164-windows-portal-compact-keyboard-dark.png)](images/R164-windows-portal-compact-keyboard-dark.png) |

#### macOS · 旧版对照

**R160 · [受测源码 `490ef5dd`](https://github.com/jiwangyihao/gxde-aios-v3/commit/490ef5ddb14ccf48401107d7a2e31615939b2134)**。非前台原窗中已勾选 `sample.png`，内容工厂已展开，左侧提示「暂时无法切换窗口」。这两张旧图不覆盖 R164 的键鼠回焦或紧凑态。

| 平台 · 原图尺寸 | 浅色 | 深色 |
| --- | --- | --- |
| macOS · 840×730 | [![macOS 传送门 · 已选中 sample.png，内容工厂已展开 · 浅色](images/R160-macos-portal-selected-image-light.png)](images/R160-macos-portal-selected-image-light.png) | [![macOS 传送门 · 已选中 sample.png，内容工厂已展开 · 深色](images/R160-macos-portal-selected-image-dark.png)](images/R160-macos-portal-selected-image-dark.png) |

## Linux 聊天首页：XCB 黑屏修复（服务端隔离）

**R173 · 在 `0.1.0+r173.full1` 安装环境中运行修复后重编的桌面可执行文件**，不是 full1 原包截图，也不是新安装包或 GXDE OS 实机验收。两组均从桌面入口启动，使用私有 X11、Openbox 和 Qt Quick 默认 OpenGL（Mesa llvmpipe 软件渲染）。可执行文件 SHA-256：`989af571a4ec4b39de744e750a6d18e4a2a6eb88910f0446970f527174c27ec6`。

| 显示缩放 | 打开聊天首页 | 调整窗口大小后 |
| --- | --- | --- |
| 100% | [![未连接 DSH，1180×780](images/R173-chat-gl-fixed-first.png)](images/R173-chat-gl-fixed-first.png) | [![100% 缩放，1083×711](images/R173-chat-gl-fixed-resized.png)](images/R173-chat-gl-fixed-resized.png) |
| 125% | [![未连接 DSH，1440×960](images/R173-chat-gl-scale-first.png)](images/R173-chat-gl-scale-first.png) | [![125% 缩放，1083×711](images/R173-chat-gl-scale-resized.png)](images/R173-chat-gl-scale-resized.png) |

修复前同尺寸的 1180×780 窗口全黑。修复后，两档缩放下的侧栏、连接提示和输入框在调窗前后均可见。这里是英文、浅色、无壁纸的未连接首页；[R156 中文壁纸首页与标题菜单](#未连接与标题菜单)保留原图。截图不涉及消息收发。

## Linux 完整桌面验收（R166 · 服务端隔离）

**`0.1.0+r166.fulllinux4` · amd64 · [受测源码 `b0ee3189`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b0ee3189d7e9121cbeeab80fa6f2d2cc3de932d9)**。桌面包 SHA-256：`0058a3b38bebf29f55ba5d65b9a9aac91a92cb9ed640157b8ccee2d24151ba43`。

以下是同版安装包在服务端隔离桌面上处理合成资料的原始截图。点击查看完整 PNG，黑色区域为桌面背景。**不计入 GXDE OS 实机通过数**，也不替换[实机原窗](#新版原窗)。

### 内容工厂：逐文件确认、处理与重开

| 功能与原图尺寸 | 确认 | 处理结果 | 重开后 |
| --- | --- | --- | --- |
| F127 本地转写 · 1280×900 | [![F127 本地转写 · 1280×900 确认](images/R166-linux-Transcript4-confirm.png)](images/R166-linux-Transcript4-confirm.png) | [![预览时仅有原音频](images/R166-linux-Transcript4-transcript.png)](images/R166-linux-Transcript4-transcript.png) | [![文本和原音频共两项](images/R166-linux-Transcript4-reopened.png)](images/R166-linux-Transcript4-reopened.png) |
| F128 去背景 · 1280×900 | [![F128 去背景 · 1280×900 确认](images/R166-linux-RemBg4-confirm.png)](images/R166-linux-RemBg4-confirm.png) | [![透明 PNG 与原图并存](images/R166-linux-RemBg4-processed.png)](images/R166-linux-RemBg4-processed.png) | [![熊脚下仍有残点](images/R166-linux-RemBg4-reopened.png)](images/R166-linux-RemBg4-reopened.png) |
| F129 提取人声 · 1440×960 | [![F129 提取人声 · 1440×960 确认](images/R166-linux-Vocals4-confirm.png)](images/R166-linux-Vocals4-confirm.png) | [![分离结果与原混音并存](images/R166-linux-Vocals4-result.png)](images/R166-linux-Vocals4-result.png) | [![重新导入的人声文件时长 10 秒](images/R166-linux-Vocals4-reopened.png)](images/R166-linux-Vocals4-reopened.png) |

- **F127**：`morning.wav` 的合成英语转写保存后可再次复制，回读与预览一致。原文两句被连成一句，未保留句间标点。
- **F128**：离线模型移除了熊形图案的大部分彩色背景。重开 `bear-transparent.png`，两脚之间下方仍有彩色残点；不能判为无残留抠图。
- **F129**：离线 Demucs 从合成混音中另存 `river-vocals.wav`。相对同一人声参考，FFmpeg 逐声道测得的 SI-SDR（混音 → 分离）为：左声道（ch0）9.76531 → 15.8275 dB，右声道（ch1）−4.17846 → 5.48315 dB。两声道在此样本上均有改善，不代表无失真。

### 传送门：连续拖动与单跳反例（1600×950）

| 拖动时展开窗口网格 | 连续拖动：收件窗出现文件 | 单跳反例：收件窗仍为空 |
| --- | --- | --- |
| [![网格列出发件窗和收件窗](images/R166-linux-Portal4-continuous-grid.png)](images/R166-linux-Portal4-continuous-grid.png) | [![连续拖动后收到 Blue37.txt](images/R166-linux-Portal4-continuous-uninterrupted.png)](images/R166-linux-Portal4-continuous-uninterrupted.png) | [![单跳后未收到文件](images/R166-linux-Portal4-jump-final.png)](images/R166-linux-Portal4-jump-final.png) |

两次都以 `Blue37.txt` 为投递对象。单跳直接移到目标再松手，未复现连续拖动的投递结果。网格展开不等于投递成功。

### 待办：退出与重新连接（1280×900）

| 初次打开，尚未连接 | 保存一项后打开退出菜单 | 重启后仍需连接 |
| --- | --- | --- |
| [![未连接时提示可写草稿](images/R166-linux-Todo4-01-disconnected.png)](images/R166-linux-Todo4-01-disconnected.png) | [![退出前显示一条合成待办](images/R166-linux-Todo4-04-exit-menu.png)](images/R166-linux-Todo4-04-exit-menu.png) | [![重启后提示连接待办宿主](images/R166-linux-Todo4-05-restarted-offline.png)](images/R166-linux-Todo4-05-restarted-offline.png) |

重新连接后读回同一条待办。离线提示不表示条目丢失，也不能据此认定离线可读。回读画面含连接地址，不公开。

### 双能力：浏览器操作与桌面控制拒绝

本组使用**合成模型回复**驱动工具调用，并非真实模型自主决策。原图含连接地址或环境标识，仅记录结果，不公开原图及回执。

- **浏览器**：打开合成表单，填写别名并提交。提交后的页面快照显示确认信息，与聊天返回一致；不涉及真实预订。
- **桌面控制**：列出窗口后，仅向合成测试窗申请一次控制。拒绝后申请失败，未取得控制权，目标窗文字未变。这里只验证拒绝路径，不代表授权后可操作。

## 内容工厂（Linux 完整桌面版）

**R164 · [受测源码 `7de07ccb`](https://github.com/jiwangyihao/gxde-aios-v3/commit/7de07ccb36a06ca17dfd75afde0cf189fe4bd140)**。以下原图来自服务端隔离桌面，不是 GXDE OS 实机验收。[实机对照：传送门、内容工厂与结果窗](#传送门内容工厂与结果窗)保留原版本记录。

两种主题都用 `scene.png` 预览图片。切换到音频后，浅色选中 `tone.wav`，深色选中 `speech.wav`，不是同一段录音的配色对照。点击查看原尺寸 PNG。

| 操作 · 原图尺寸 | 浅色 | 深色 |
| --- | --- | --- |
| 勾选图片，显示常用操作 · 420×385 | [![浅色 · 勾选图片，显示常用操作](images/R164-linux-factory-light-selected.png)](images/R164-linux-factory-light-selected.png) | [![深色 · 勾选图片，显示常用操作](images/R164-linux-factory-night-selected.png)](images/R164-linux-factory-night-selected.png) |
| 预览图片 · 1280×900 | [![浅色 · 预览图片](images/R164-linux-factory-light-preview.png)](images/R164-linux-factory-light-preview.png) | [![深色 · 预览图片](images/R164-linux-factory-night-preview.png)](images/R164-linux-factory-night-preview.png) |
| 选中音频，展开本地转写和读取音频属性等操作 · 420×496 | [![浅色 · 选中音频，展开本地转写和读取音频属性等操作](images/R164-linux-factory-light-media.png)](images/R164-linux-factory-light-media.png) | [![深色 · 选中音频，展开本地转写和读取音频属性等操作](images/R164-linux-factory-night-ready.png)](images/R164-linux-factory-night-ready.png) |
| 确认在本机转写所选音频 · 1280×900 | [![浅色 · 确认在本机转写所选音频](images/R164-linux-factory-light-confirm.png)](images/R164-linux-factory-light-confirm.png) | [![深色 · 确认在本机转写所选音频](images/R164-linux-factory-night-confirm.png)](images/R164-linux-factory-night-confirm.png) |
| 取消勾选，暂存区仍有图片 · 420×193 | [![浅色 · 取消勾选，暂存区仍有图片](images/R164-linux-factory-light-cleared.png)](images/R164-linux-factory-light-cleared.png) | [![深色 · 取消勾选，暂存区仍有图片](images/R164-linux-factory-night-cleared.png)](images/R164-linux-factory-night-cleared.png) |

| 浅色 · 改选 `scene.png` 后展开图片操作，本机 OCR、语音和翻译显示不可用（420×556） | 深色 · `speech.wav` 的本地转写预览，仅展示界面，不作转写准确率验收（1280×900） |
| --- | --- |
| [![浅色 · 图片操作与本机服务状态](images/R164-linux-factory-light-image-settled.png)](images/R164-linux-factory-light-image-settled.png) | [![深色 · 语音文件的转写预览](images/R164-linux-factory-night-result.png)](images/R164-linux-factory-night-result.png) |

## 待办圆角（macOS 实机）

R173 · MacBook Air M5，未连接待办主机。浅色和深色窗口的圆角外侧均透明。以下为 2× 窗口原图（640×302），不含桌面背景。

| 浅色 | 深色 |
| --- | --- |
| [![macOS 浅色待办 · 未连接](images/R173-macos-todo-light.png)](images/R173-macos-todo-light.png) | [![macOS 深色待办 · 未连接](images/R173-macos-todo-dark.png)](images/R173-macos-todo-dark.png) |

## 待办主题（服务端隔离）

R165 · [桌面完整版 `401891ba`](https://github.com/jiwangyihao/gxde-aios-v3/commit/401891baaca3d5736c5c193075401c8fd473b1c6) 的待办窗和独立新建表单统一使用 GXTK7 控件与主题。以下为**服务端隔离环境原帧，非实机拍摄**。两组使用不同的合成事项，仅对照外观，不作保存或重启验收。

| 窗口与状态 · 原图尺寸 | 浅色 · Read notes | 深色 · Review R165 |
| --- | --- | --- |
| 空列表 · 320×136 | [![浅色待办 · 0 项](images/R165-todo-light-empty.png)](images/R165-todo-light-empty.png) | [![深色待办 · 0 项](images/R165-todo-dark-empty.png)](images/R165-todo-dark-empty.png) |
| 新建 · 已输入，待确认 · 320×90 | [![浅色新建表单 · 输入框、确定与取消](images/R165-todo-light-add.png)](images/R165-todo-light-add.png) | [![深色新建表单 · 输入框、确定与取消](images/R165-todo-dark-add.png)](images/R165-todo-dark-add.png) |
| 未勾选 · 显示新建提示 · 320×136 | [![浅色待办 · 未勾选](images/R165-todo-light-row.png)](images/R165-todo-light-row.png) | [![深色待办 · 未勾选](images/R165-todo-dark-row.png)](images/R165-todo-dark-row.png) |
| 已勾选 · 文字带删除线 · 320×136 | [![浅色待办 · 已完成](images/R165-todo-light-checked.png)](images/R165-todo-light-checked.png) | [![深色待办 · 已完成](images/R165-todo-dark-checked.png)](images/R165-todo-dark-checked.png) |
| 重开 · 浅色未勾选，深色已勾选 · 320×136 | [![浅色重开 · Read notes 未勾选](images/R165-todo-light-reopen.png)](images/R165-todo-light-reopen.png) | [![深色重开 · Review R165 已勾选](images/R165-todo-dark-reopen.png)](images/R165-todo-dark-reopen.png) |

## 历史截图

以下保留 **256 张**截图（GXDE OS 137 张、Windows 39 张、macOS 11 张、Debian 13 隔离桌面 48 张、Ubuntu 26.04 私有 X11 13 张、Qt 离屏 8 张）。每张列出受测版本、原生尺寸和公开 PNG 的 SHA-256。[数据目录反馈（隔离）](#设置数据目录反馈隔离) · [聊天输入框（隔离）](#聊天输入框隔离) · [逐项实测记录](PROGRESS.md) · [四组视觉签收](GXDE-VISUAL-BASELINE.md) · r2 中文聊天思考展开（[浅色](#普通聊天浅色无壁纸思考展开) / [深色](#普通聊天深色无壁纸思考展开)） · [r2 Code 提问卡：已选待提交](#code-提问卡已选待提交) · [后台审批与窗口跃迁通知（隔离）](#后台审批与窗口跃迁通知) · [Windows 双版通知说明](#windows-x64-桌面集成通知说明) · [macOS 完整版通知说明](#macos-arm64-桌面集成通知说明) · [本机引擎两项工具（隔离）](#设置本机引擎的两项工具) · [r2 中文引擎连接](#设置引擎连接简体中文) · [r2 中文桌面集成](#设置桌面集成简体中文) · [r2 中文社区扩展](#设置社区扩展简体中文) · [r2 浅深色搜索授权（合成预置）](#设置搜索授权合成预置) · [Windows 本地限窗同意窗](#windows-本地限窗同意窗) · [逐图替换清单](#逐图替换清单)。

图片仅展示自有应用、合成资料及对应的系统提示。部分全帧截图保留私有显示区的窗外黑边。

首页和标题菜单中的摄影作品为 [Grand Prismatic Spring](https://commons.wikimedia.org/wiki/File:Grand_prismatic_spring.jpg)，Jim Peaco / National Park Service，PD-USGov-NPS。未再发布上游参考截图或第三方桌面画面。

## 聊天输入框（隔离）

**这 23 张是 [`e02b2e4d`][composer-build] 的 Debian 13.8 私有 X11 原窗，不是 GXDE OS 实机图或发行包截图。** 输入框在首页居中，在会话里贴近底部。逐张目审时，浅色框下沿可见柔和投影，深色框与底图可以分辨；四角未见断线，阴影没有盖住文字和按钮。[取景版本和对照范围](PROGRESS.md#聊天输入框的隔离对照)

| 浅色首页 · 摄影背景 | 深色外观菜单 · 同一张照片 |
| --- | --- |
| [![浅色首页 · 摄影背景](images/R135-composer-home-light-photo.png)](images/R135-composer-home-light-photo.png) | [![深色外观菜单 · 同一张照片](images/R135-composer-menu-dark-appearance.png)](images/R135-composer-menu-dark-appearance.png) |

| 普通聊天 · 思考收起 | Code · 两张子任务卡展开 |
| --- | --- |
| [![普通聊天 · 思考收起](images/R135-composer-chat-collapsed.png)](images/R135-composer-chat-collapsed.png) | [![Code · 两张子任务卡展开](images/R135-composer-chat-code-two-live-children.png)](images/R135-composer-chat-code-two-live-children.png) |

| Bravo 的未发送草稿 | 切回 Alpha 后的草稿 |
| --- | --- |
| [![Bravo 的未发送草稿](images/R135-composer-chat-draft-bravo.png)](images/R135-composer-chat-draft-bravo.png) | [![切回 Alpha 后的草稿](images/R135-composer-chat-draft-alpha.png)](images/R135-composer-chat-draft-alpha.png) |

| 橙色背景 · 跟随浅色 | 橙色背景 · 同窗转为深色 |
| --- | --- |
| [![橙色背景 · 跟随浅色](images/R135-composer-chat-theme-follow-light.png)](images/R135-composer-chat-theme-follow-light.png) | [![橙色背景 · 同窗转为深色](images/R135-composer-chat-theme-follow-dark.png)](images/R135-composer-chat-theme-follow-dark.png) |

- **首页和菜单。** 摄影图使用上方署名的同一原件。浅、深色分别拍摄；标题菜单的背景勾选与照片显示一致。侧栏「更多」位于开关上方，首项「搜索与筛选」高亮，未执行动作。
- **聊天和草稿。** 「整理本机样例」使用合成历史，思考展开后工具卡仍收起，表格两行可见。Alpha、Bravo 的合成回复已预置，分别输入草稿后切换会话，未发送；这不是[丢失回执后的重连复验](PROGRESS.md#回执丢失与跨会话重连)。
- **Code。** 三图均用「清单核对」「摘要整理」的合成场景，双开图不同于旧版的 Native Alpha / Beta。卡头均为「进行中」，展开的内部事件显示「状态未知」。停止键可见，不表示任务已完成。
- **配色。** 未连接引擎，草稿为 `Native theme sample HHH 888`。一组在同一窗口跟随私有会话的明暗变化，另一组在深色下从菜单重新启用已保存的橙色测试图。不是 [KWin 背景恢复实测](PROGRESS.md#聊天配色和背景恢复)。

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [首页 · 浅色摄影背景，白色输入框边缘可辨](images/R135-composer-home-light-photo.png) | [`e02b2e4d`][composer-build] | 900×620 | `11eded30fa1837d1d0074624e2eeb51af50ed4a3a2e4a1a85b69c479b1931081` |
| [首页 · 深色摄影背景，输入框与底图分开](images/R135-composer-home-dark-photo.png) | [`e02b2e4d`][composer-build] | 900×620 | `d1e3a7910908f578c9b51425a24d1bd918c96f93bf0ff31871f8242677452177` |
| [首页 · 浅色无背景，四角和下沿可见](images/R135-composer-home-light-plain.png) | [`e02b2e4d`][composer-build] | 900×620 | `21a75ca68014a79e4fe2de389a6199addae52551ab9fca00e318001400c0bccd` |
| [首页 · 深色无背景，空输入提示完整](images/R135-composer-home-dark-plain.png) | [`e02b2e4d`][composer-build] | 900×620 | `37b074c10d0362c0e5582a6c7e61488a67ffd43cf80aa0cc9bf0a637506a8a1b` |
| [浅色外观子菜单 · 勾选浅色和窗口背景](images/R135-composer-menu-light-appearance.png) | [`e02b2e4d`][composer-build] | 900×620 | `613343c7168646b8a9b5803cb2a4ef6f8935361b90c983119fa95f238f9df58d` |
| [深色外观子菜单 · 勾选深色和窗口背景](images/R135-composer-menu-dark-appearance.png) | [`e02b2e4d`][composer-build] | 900×620 | `bb1a9b56828af27e2dcf31bdae5d9d0cf8637045f7fe04a8639f244a50a1e329` |
| [浅色标题菜单 · 窗口背景已勾选](images/R135-composer-menu-light-background-on.png) | [`e02b2e4d`][composer-build] | 900×620 | `194b509dbd54eab8c69952474fc187e5dddb4e69709426497f71a26bc1e6e6f2` |
| [深色标题菜单 · 窗口背景已勾选](images/R135-composer-menu-dark-background-on.png) | [`e02b2e4d`][composer-build] | 900×620 | `0a21eb2917fd8b50d06a32345a828605cf914df0f280b48fb7fa143c14220a76` |
| [浅色标题菜单 · 窗口背景未勾选](images/R135-composer-menu-light-background-off.png) | [`e02b2e4d`][composer-build] | 900×620 | `4616ceff687d697da7534c42d1e4936f3d54df01504d5eaa64c0e427726a2951` |
| [深色标题菜单 · 窗口背景未勾选](images/R135-composer-menu-dark-background-off.png) | [`e02b2e4d`][composer-build] | 900×620 | `45eeadea6bc05a48ea6fcbe310a58075f459d1c2126c34e33efb94119339d619` |
| [侧栏「更多」 · 五项可见，首项高亮](images/R135-composer-menu-sidebar-more-left.png) | [`e02b2e4d`][composer-build] | 1180×780 | `7efdd183d57fba1671ae3abb6f57b3ff6192b12f8be28ee0a1088d8d3998199e` |
| [普通聊天 · 浅色，思考与工具卡均收起](images/R135-composer-chat-collapsed.png) | [`e02b2e4d`][composer-build] | 900×620 | `49cc102ef44b78e6a08967b10e51ee51e1549bc212cd6e7f99580c33514fc0ef` |
| [普通聊天 · 浅色，思考展开](images/R135-composer-chat-reasoning-plain-light.png) | [`e02b2e4d`][composer-build] | 956×756 | `afd0005860b339f4b1bdf9e412220c858df6147ee2606590937047e92b9a12b0` |
| [普通聊天 · 深色，思考展开](images/R135-composer-chat-reasoning-plain-dark.png) | [`e02b2e4d`][composer-build] | 956×756 | `b6b1e159adc3bf0010fbb4f6cab3c210dd1c360bcd3b759c6a887e17d4e40960` |
| [Code · 两个进行中的子任务均展开](images/R135-composer-chat-code-two-live-children.png) | [`e02b2e4d`][composer-build] | 900×620 | `c8cf548864336cb0c63d7bdbd73e4e3446b22f8f9c9ac84ac402ad6c46630bfa` |
| [Code · 两个子任务均收起](images/R135-composer-chat-code-both-collapsed.png) | [`e02b2e4d`][composer-build] | 1180×780 | `732eb6f9a62785341511586576e7a9f0e3ecfeda0c465690c88c260d8a0dc015` |
| [Code · 仅「清单核对」展开](images/R135-composer-chat-code-only-first-open.png) | [`e02b2e4d`][composer-build] | 1180×780 | `a93ee0eac5c46fb472aecf2608e566e219bc8cde17c5dd6070f78eddebdf9b7d` |
| [会话 B · Bravo 回复和未发送草稿](images/R135-composer-chat-draft-bravo.png) | [`e02b2e4d`][composer-build] | 1380×900 | `4320d899ecc758c77e715a5f756e0ec50de0acc04334d52ccace20d952a7dbd9` |
| [切回会话 A · Alpha 回复和未发送草稿](images/R135-composer-chat-draft-alpha.png) | [`e02b2e4d`][composer-build] | 1380×900 | `d59519d4368ca1820cf090a375b97b4af4690897f7240300fc3c16181d602aea` |
| [跟随配色 · 橙色背景、浅色窗口](images/R135-composer-chat-theme-follow-light.png) | [`e02b2e4d`][composer-build] | 1180×780 | `90a2a877be9ebf792cb191ba3b1da061eb892ddc3753db292399d42a56dbee7a` |
| [跟随配色 · 同一窗口切为深色](images/R135-composer-chat-theme-follow-dark.png) | [`e02b2e4d`][composer-build] | 1180×780 | `3560a667b386268085dff1c4b046baba7e39d26ab2e356b899e02d812004324b` |
| [深色窗口 · 已保存的背景关闭](images/R135-composer-chat-theme-background-off.png) | [`e02b2e4d`][composer-build] | 1180×780 | `e7fe3d4eee6b6e1fa6f63a81da114d58398eb993aae2f38b439668b67ee2e49f` |
| [深色窗口 · 重新启用橙色背景](images/R135-composer-chat-theme-background-on.png) | [`e02b2e4d`][composer-build] | 1180×780 | `e75aef1fe2a4ab85bfa94955580d593845a38eafc9e861df825d2224984fd1a1` |

[composer-build]: https://github.com/jiwangyihao/gxde-aios-v3/commit/e02b2e4d381cdcec9571ea51124de3965a380cb9

截图按应用窗口边界直接采集，保留标题栏、侧栏和输入区，不含窗外黑边。未缩放、拼接、遮盖或重编码。RGB 图不能验证原始透明度。旧版的[聊天和菜单](#首页主聊天与菜单)、[配色切换](#聊天配色与背景)、[冷启动](#聊天冷启动与设置窗口)及其他平台实测保留各自的版本和结论。

## 首页、主聊天与菜单

以下为各受测版本的历史原件。[新版输入框](#聊天输入框隔离)另列；两张提问卡显示的是答题区，不是聊天输入框。

| ACP 提问：两项未选、提交禁用 | r2 侧栏「更多」：五项动作贴左下开关上方 |
| --- | --- |
| [![ACP 提问：两项未选、提交禁用](images/current-chat-question-unselected.png)](images/current-chat-question-unselected.png) | [![r2 侧栏「更多」：五项动作贴左下开关上方](images/current-menu-sidebar-more-left-r2.png)](images/current-menu-sidebar-more-left-r2.png) |

| r2 Code：两个子任务均收起 | r2 Code：仅首卡展开，内部状态未知 |
| --- | --- |
| [![r2 Code：两个子任务均收起](images/current-chat-code-both-collapsed-r2.png)](images/current-chat-code-both-collapsed-r2.png) | [![r2 Code：仅首卡展开，内部状态未知](images/current-chat-code-only-first-open-r2.png)](images/current-chat-code-only-first-open-r2.png) |


| A 的回复晚到，B 仍保留自己的草稿 | 切回 A，原草稿与回复都在 |
| --- | --- |
| [![A 的回复晚到，B 仍保留自己的草稿](images/current-chat-reconnect-bravo.png)](images/current-chat-reconnect-bravo.png) | [![切回 A，原草稿与回复都在](images/current-chat-reconnect-alpha.png)](images/current-chat-reconnect-alpha.png) |

[丢失回执后的重连、草稿与冷开历史](PROGRESS.md#回执丢失与跨会话重连)。

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [浅色摄影首页](images/current-home-light-photo.png) | [`81409ecf`](https://github.com/jiwangyihao/gxde-aios-v3/commit/81409ecf0241bdbfb5d74772c7dadde0ed8ce245) | 900×620 | `490a40c26dddb4927c9100c860a10a5ea9bc712f57db8b2e81e0f2348c2a359d` |
| [深色摄影首页](images/current-home-dark-photo.png) | [`81409ecf`](https://github.com/jiwangyihao/gxde-aios-v3/commit/81409ecf0241bdbfb5d74772c7dadde0ed8ce245) | 900×620 | `e1b4d87adbc3c3d9b9f74b2e3cf579ec7cf2e0d97c1c64325d0bd235b4c6179c` |
| [浅色首页，未启用背景](images/current-home-light-plain.png) | [`81409ecf`](https://github.com/jiwangyihao/gxde-aios-v3/commit/81409ecf0241bdbfb5d74772c7dadde0ed8ce245) | 900×620 | `fb3571462c989e2caa3156c64d0cf92b3a3e1a8afcb16e0f71db9d18f71ff6a5` |
| [深色首页，未启用背景](images/current-home-dark-plain.png) | [`81409ecf`](https://github.com/jiwangyihao/gxde-aios-v3/commit/81409ecf0241bdbfb5d74772c7dadde0ed8ce245) | 900×620 | `12c474a9082ff358996f4610efd0516d22578dd9e04b011493e55bfb16a78023` |
| [普通聊天：浅色、无壁纸、思考收起](images/current-chat-collapsed.png) | `34881735` | 900×620 | `7ff9af86790820f3554b1a3d0b8a0eb6705edeac2e097738e6bd62b6b1350bcc` |
| [r2 中文普通聊天：浅色、无壁纸、思考展开（合成历史）](images/current-chat-reasoning-plain-light-r2.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 956×756 | `f8b0631928bea8d6fe5364dcb88aee57238ed464f9404f1b1be8ca804464177d` |
| [r2 中文普通聊天：深色、无壁纸、思考展开（合成历史）](images/current-chat-reasoning-plain-dark-r2.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 956×756 | `d8575cbe40b9375e4ccd815c73aa463a63bfb4e9a7937efa68927a9193638c8d` |
| [Code：两个进行中的子任务均展开](images/current-chat-code-two-live-children.png) | [`81409ecf`](https://github.com/jiwangyihao/gxde-aios-v3/commit/81409ecf0241bdbfb5d74772c7dadde0ed8ce245) | 900×620 | `904f8ba8dddde77d1dc6777e952031ca88a458afe56422380d5f27940fdfad2d` |
| [r2 Code：两个子任务均收起](images/current-chat-code-both-collapsed-r2.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 1280×900 | `0e9b731cc2f3e12c449568069edd85179cb1296ada7587d5c4e3b3a8fb84fe00` |
| [r2 Code：仅首卡展开，内部状态未知](images/current-chat-code-only-first-open-r2.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 1280×900 | `d1c4be52893ffc31a219fb4b1c844af2f995b730c0ae3948d0e801dd4580a763` |
| [ACP 提问：两项未选、提交禁用](images/current-chat-question-unselected.png) | [`81409ecf`](https://github.com/jiwangyihao/gxde-aios-v3/commit/81409ecf0241bdbfb5d74772c7dadde0ed8ce245) | 900×620 | `f6ef116624ac37e34ae938feed037d5e2d95a00de23e33898db725cdd85666ab` |
| [r2 Code 提问卡：「自然观察」已选，待提交](images/current-chat-code-question-selected-pending-r2.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 1280×900 | `5e437c833581deb21f9a27fcab84d0660c025a036f0605173cf1869e0856547a` |
| [A 的回复晚到，B 仍保留自己的草稿](images/current-chat-reconnect-bravo.png) | [`4f1b6ae9`](https://github.com/jiwangyihao/gxde-aios-v3/commit/4f1b6ae9fb96d6f6ef1900aad7d19b3feee5ad78) | 1380×900 | `3811aa14fa7f96a4a257ae8cf7b32ed83acf41a61526509e288905a0d1209cec` |
| [切回 A，原草稿与回复都在](images/current-chat-reconnect-alpha.png) | [`4f1b6ae9`](https://github.com/jiwangyihao/gxde-aios-v3/commit/4f1b6ae9fb96d6f6ef1900aad7d19b3feee5ad78) | 1380×900 | `cb8cf3a152b47e49c3392f46e2edb36b0a2692aa0306b02a13a46ae0bf89ebbc` |
| [浅色标题菜单：外观子菜单](images/current-menu-light-appearance.png) | [`81409ecf`](https://github.com/jiwangyihao/gxde-aios-v3/commit/81409ecf0241bdbfb5d74772c7dadde0ed8ce245) | 900×620 | `9e6312cbd0dbb3bf83820dca2aac1da3eb7a2c5bb0cf4c9068b6897740e025cf` |
| [深色标题菜单：外观子菜单](images/current-menu-dark-appearance.png) | [`81409ecf`](https://github.com/jiwangyihao/gxde-aios-v3/commit/81409ecf0241bdbfb5d74772c7dadde0ed8ce245) | 900×620 | `86b45d8fef228ac23d0ff189ebd99dd46de975adb7390425e02e28da2cff5d7b` |
| [浅色标题菜单：背景已勾选](images/current-menu-light-background-on.png) | [`81409ecf`](https://github.com/jiwangyihao/gxde-aios-v3/commit/81409ecf0241bdbfb5d74772c7dadde0ed8ce245) | 900×620 | `6e13b130f4add334a529415d0ae0015a19c9542a4578ce3d6d3500f0df900f5e` |
| [深色标题菜单：背景已勾选](images/current-menu-dark-background-on.png) | [`81409ecf`](https://github.com/jiwangyihao/gxde-aios-v3/commit/81409ecf0241bdbfb5d74772c7dadde0ed8ce245) | 900×620 | `ccb99bbe873157a4ab76aeed61ba1af97b72193b488ceb5ea86733987fc8f91e` |
| [浅色标题菜单：背景未勾选](images/current-menu-light-background-off.png) | [`81409ecf`](https://github.com/jiwangyihao/gxde-aios-v3/commit/81409ecf0241bdbfb5d74772c7dadde0ed8ce245) | 900×620 | `a172b5b5b578ff520174b7cb3b63a6c7aa28ebc568884d9c568e3f421c17b14c` |
| [深色标题菜单：背景未勾选](images/current-menu-dark-background-off.png) | [`81409ecf`](https://github.com/jiwangyihao/gxde-aios-v3/commit/81409ecf0241bdbfb5d74772c7dadde0ed8ce245) | 900×620 | `a4e35c227fb614f77fe5ece69506b8d30f3c85e1375e8e18f75d34498dd1d1aa` |
| [r2 侧栏「更多」：五项动作贴左下开关上方](images/current-menu-sidebar-more-left-r2.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 1280×900 | `e9cef38cc483d6c691398c4caf29c924366b1db4c4675b150879b3cd8ac26964` |

Code 双开仍为 `81409ecf` 的历史帧；r2 另列双收与仅首卡展开两张全帧图，两卡头均为进行中。仅首卡展开图的内部事件显示“状态未知”，不能写成子任务结算、业务完成或真实授权；合成回环不是用户操作的预授权。`81409ecf` 的提问卡两项未选、提交禁用，操作栏上方状态字有局部裁切；r2 的[已选待提交](#code-提问卡已选待提交)另列。批量删除的选择、确认和结果仍缺新图。

r2 侧栏「更多」原图独立展示菜单贴在左下开关上方，五项动作及窗口边界完整；首项蓝色是键盘候选高亮，未触发动作。[旧 `81409ecf` 原图](https://github.com/jiwangyihao/gxde-aios-v3/blob/c4e0d1c5f508254a8d9729a863fb26f3b99971b2/docs/real-device-qa/images/current-menu-sidebar-more-right-81409.png)的主窗右下位置已不作为当前展示。不沿用 `54534a36` 或音频弹窗的接缝结论；本帧为 RGB，不作为原始 alpha、品红衬底或深色材质的证明。原版没有同名侧栏菜单，只参考其浅色标题菜单样式，不宣称同态像素一致。

浅深色普通聊天思考展开、更多菜单、Code 双收/仅首卡展开、提问卡已选待提交，以及设置中的引擎连接、桌面集成、社区扩展、浅色模型账号列表和浅深色搜索授权（合成预置），均来自 [Linux `0.1.0-r2` 发行包](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-linux-amd64-v0.1.0-r2)。源码为 `c6029449`，桌面包 SHA-256 为 `df21558216289b5283eec698785bbbb71f118efecb824f55d910ee10137dc310`。

这 12 张均在 GXDE OS 独立私有 X11 中取景，仅含合成资料，不是日用桌面截图。其中更多菜单、两张 Code 子任务图和账号列表的采集环境为 GXDE OS 25.5 / Qt 6.8.2。更多菜单和三张 Code 图保留完整私有显示区及黑色窗外背景，两张普通聊天和六张设置图保留完整原窗；均直接复制原件，未裁剪、缩放、遮盖、拼接或修图。两张 Code 子任务图是已回传的历史取景，不据此描述当前会话运行状态，也未重放中断批次。

### Code 提问卡：已选待提交

「周末阅读清单」中的「阅读偏好」是一道普通的合成单选题。只点选了一次「自然观察」。左侧蓝色圆点表示已选，行底色是悬停效果。「城市漫步」未选，「其他回答」为空。提示从「待回答」变为「待提交」，「提交回答」按钮变为可用。**仅本地草稿变化，未提交答案、未授权，也未调用模型或执行工具。**

[![r2 Code 提问卡：「自然观察」已选，「城市漫步」未选，状态为待提交，取消和提交回答按钮均可见](images/current-chat-code-question-selected-pending-r2.png)](images/current-chat-code-question-selected-pending-r2.png)

原图为私有 X11 显示区的 1280×900 全帧，左上角主窗为 1180×780，右侧和底部的黑边未裁切。上表中 `81409ecf` 的未选图不是本次点选前的画面。

### 普通聊天：浅色无壁纸，思考展开

在 GXDE OS 25.5（rina）实机的私有 X11 会话中，点开 r2 合成历史「整理本机样例」的「思考内容」。正文显示「正在整理两条本机样例。」，下方「读取样例清单」工具卡仍收起，「今日清单」两行完整可见。**本次未发起新推理，也未执行工具。**

[![r2 中文聊天：浅色无壁纸，思考内容展开，工具卡收起，下方为两行合成清单](images/current-chat-reasoning-plain-light-r2.png)](images/current-chat-reasoning-plain-light-r2.png)

上表的收起态来自另一版本 `34881735`；该帧与原版滚动位置不同，表格宽度分别为 527 和约 588 像素。

### 普通聊天：深色无壁纸，思考展开

同版深色原窗中，「整理本机样例」的提问和思考正文完整可见。「读取样例清单」工具卡收起，未打开分支菜单。「今日清单」显示晨光、午后两行。此次只展开合成历史的思考内容，未发起新推理或执行工具。

[![r2 中文聊天：深色无壁纸，思考内容展开，工具卡收起，无菜单](images/current-chat-reasoning-plain-dark-r2.png)](images/current-chat-reasoning-plain-dark-r2.png)

浅、深两场分别取景，不证明同窗切换主题。每场的屏幕取样和原生 RGBA 取样只计一张，均展示实机回传的 RGB 原图，未使用服务器隔离图。摄影壁纸下的思考展开、工具卡及分支菜单的浅深四帧，以及未勾选 PNG 的「更多」展开态仍待实拍。

## 聊天配色与背景

本节保留 `61cb7276` 的实机操作记录。[新版输入框的隔离配色图](#聊天输入框隔离)不替代该记录。

上排为 KWin 开启合成时同一窗口跟随系统切换明暗。下排为关闭合成后，移走源图并重启，再重新启用窗口背景。[操作和回退结果](PROGRESS.md#聊天配色和背景恢复)。

| 切换前 | 切换后 |
| --- | --- |
| [![跟随系统：浅色](images/current-chat-theme-follow-light.png)](images/current-chat-theme-follow-light.png) | [![跟随系统：深色](images/current-chat-theme-follow-dark.png)](images/current-chat-theme-follow-dark.png) |
| [![无合成：冷开时背景关闭](images/current-chat-theme-background-off.png)](images/current-chat-theme-background-off.png) | [![无合成：恢复保存的背景](images/current-chat-theme-background-on.png)](images/current-chat-theme-background-on.png) |

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [跟随系统：浅色](images/current-chat-theme-follow-light.png) | [`61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be) | 1180×780 | `40b05346b41a03faaf939ed3410e5bb7bac88b77dbce0d5cc7093fd7bb7020b0` |
| [跟随系统：深色](images/current-chat-theme-follow-dark.png) | [`61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be) | 1180×780 | `e4baeb37fd6d8c4b1867f58fd930e22262c62695cb2872703ad2f090fb6c1418` |
| [无合成：冷开时背景关闭](images/current-chat-theme-background-off.png) | [`61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be) | 1180×780 | `f6732aae20b3c0bd25123d10be7ea91dc7023c5d0f7589e80166bd104c174d6e` |
| [无合成：恢复保存的背景](images/current-chat-theme-background-on.png) | [`61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be) | 1180×780 | `b16fab79a3565c88f7f97285f03dc69d77a213f0042e6cb5648c2e9943f74b01` |

## 聊天冷启动与设置窗口

前五张来自 GXDE OS 同机测量的按需加载候选，后两张是后续修正版在 Qt 6.8.2 离屏环境中的保存失败提示。两版都不是 Linux `0.1.0-r2` 发行包。这里的设置图只记录当时的首次打开、重开与保存失败状态；新版工具选项见[本机引擎两项工具（隔离）](#设置本机引擎的两项工具)。[测量方法、逐项结果及既有失败](N01-COLD-START.md)。

| 首个聊天正文帧 | 中英文输入与读回 |
| --- | --- |
| [![首个聊天正文帧](images/n01-qt-first-frame.png)](images/n01-qt-first-frame.png) | [![中英文输入与读回](images/n01-qt-input.png)](images/n01-qt-input.png) |

| 首次打开设置 | 从菜单重开设置 |
| --- | --- |
| [![首次打开设置](images/n01-candidate-settings-first.png)](images/n01-candidate-settings-first.png) | [![从菜单重开设置](images/n01-candidate-settings-reopened.png)](images/n01-candidate-settings-reopened.png) |

| 未打开设置时在聊天窗提示 | 设置打开时在设置窗提示 |
| --- | --- |
| [![未打开设置时在聊天窗提示](images/n01-lazy-save-failure-chat.png)](images/n01-lazy-save-failure-chat.png) | [![设置打开时在设置窗提示](images/n01-lazy-save-failure-settings.png)](images/n01-lazy-save-failure-settings.png) |

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [首个聊天正文帧](images/n01-qt-first-frame.png) | [`8c25de6d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/8c25de6db06177dcfb3d2892a4b09c214b3752c1) | 1000×700 | `58f46bec5605a781798386db608b5be7e21ae148f7fd58dce014e6b8d278216f` |
| [中英文输入与读回](images/n01-qt-input.png) | [`8c25de6d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/8c25de6db06177dcfb3d2892a4b09c214b3752c1) | 1000×700 | `874d1844fbf68c14ef6eaffe4c98c77a50e6f29178c6f52c42ee3744939e2a7a` |
| [首次打开设置](images/n01-candidate-settings-first.png) | [`8c25de6d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/8c25de6db06177dcfb3d2892a4b09c214b3752c1) | 840×640 | `0335dbfdee878bc3bdd64c84dead91743f6bde66bb33e3d035b934915d8b31c8` |
| [勾选后保留选择](images/n01-candidate-settings-selected.png) | [`8c25de6d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/8c25de6db06177dcfb3d2892a4b09c214b3752c1) | 840×640 | `dcaeeb7505334ad05c00d43b97159ecc0a3ba92a17244a0c4f349ba803c9379d` |
| [从菜单重开设置](images/n01-candidate-settings-reopened.png) | [`8c25de6d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/8c25de6db06177dcfb3d2892a4b09c214b3752c1) | 840×640 | `bea89d82b88770393c7f371f3deb61242e5a9cc13c36cd9191b7a4c2eac33c77` |
| [未打开设置时在聊天窗提示](images/n01-lazy-save-failure-chat.png) | [`510e0067`](https://github.com/jiwangyihao/gxde-aios-v3/commit/510e0067a64c53688eda8c2276e79462779e6744) | 800×780 | `4bb2f98cf48999a0fbb2944fcffe59b3e8fcfc1eeb7f0c2ba482ac5372ec22a9` |
| [设置打开时在设置窗提示](images/n01-lazy-save-failure-settings.png) | [`510e0067`](https://github.com/jiwangyihao/gxde-aios-v3/commit/510e0067a64c53688eda8c2276e79462779e6744) | 800×680 | `acef4b19ed626ae92dc7264ee578ba370cf351406192cb4fd797ca247a405a11` |

## 双宿主断网与恢复

同一窗口连接两个测试宿主，分别经由独立虚拟网卡通信。只断开 A 的网卡，B 保持在线。下图展示两个会话各自的草稿和审批状态。[步骤与持久记录](PROGRESS.md#双宿主断网与恢复)。

| B 的在途审批与 amber 草稿；A 同时待决由原生事件证实 | 专属 veth A down：A 原审批卡禁用，cedar 草稿保留 |
| --- | --- |
| [![B 的在途审批与 amber 草稿；A 同时待决由原生事件证实](images/n02-real-link-two-distinct-pending.png)](images/n02-real-link-two-distinct-pending.png) | [![专属 veth A down：A 原审批卡禁用，cedar 草稿保留](images/n02-real-link-a-offline-disabled-approval.png)](images/n02-real-link-a-offline-disabled-approval.png) |

| A 仍断链期间，B 明确拒绝，仅 B 结算 | A veth up 后原待决审批恢复，cedar 草稿未发送 |
| --- | --- |
| [![A 仍断链期间，B 明确拒绝，仅 B 结算](images/n02-real-link-b-refused-a-still-down.png)](images/n02-real-link-b-refused-a-still-down.png) | [![A veth up 后原待决审批恢复，cedar 草稿未发送](images/n02-real-link-a-original-approval-recovered.png)](images/n02-real-link-a-original-approval-recovered.png) |

| A 明确拒绝后两宿主均终态，审批按钮不可再次操作 | 终态二次 down/up 后 A 历史、拒绝与草稿保持 |
| --- | --- |
| [![A 明确拒绝后两宿主均终态，审批按钮不可再次操作](images/n02-real-link-both-owned-terminal.png)](images/n02-real-link-both-owned-terminal.png) | [![终态二次 down/up 后 A 历史、拒绝与草稿保持](images/n02-real-link-terminal-history-and-drafts-recovered.png)](images/n02-real-link-terminal-history-and-drafts-recovered.png) |

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [B 的在途审批与 amber 草稿；A 同时待决由原生事件证实](images/n02-real-link-two-distinct-pending.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1180×780 | `72d02bb22c3ab18fe64db4d4dcdfe6713ae87fb8490906b41e4d16ba5a8a6ca3` |
| [专属 veth A down：A 原审批卡禁用，cedar 草稿保留](images/n02-real-link-a-offline-disabled-approval.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1180×780 | `0e52f8b5e69abd3e841ce469e062e3d69d490c5069417cde835087f924b18251` |
| [A 仍断链期间，B 明确拒绝，仅 B 结算](images/n02-real-link-b-refused-a-still-down.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1180×780 | `e946a01dbc8ba2536b5b0cea9bd48861350b2ffad98732dbd489bb52f5a0bbb6` |
| [A veth up 后原待决审批恢复，cedar 草稿未发送](images/n02-real-link-a-original-approval-recovered.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1180×780 | `bacda1e3a77f15921fbdcb08af150b90a02fa795127f577d637b68ae330f812e` |
| [A 明确拒绝后两宿主均终态，审批按钮不可再次操作](images/n02-real-link-both-owned-terminal.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1180×780 | `bd0e65a319dcba1c70ec667d61cec4b3123bab96f2b841e2d4fb15a3cab6d47d` |
| [终态二次 down/up 后 A 历史、拒绝与草稿保持](images/n02-real-link-terminal-history-and-drafts-recovered.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1180×780 | `20c177597e999cbc600da22072aa26b5169591c218ee1238d2aadcfe066f7fcd` |

## 双宿主分别重启

GXDE OS 25.5 私有 X11 显示。保持桌面窗口不变，分别终止两个宿主再用原数据启动。未完成的审批和问答不会在恢复后自动执行。[持久记录与复验方法](PROGRESS.md#双宿主分别重启)。

| 四个不同内容回合同时待决；当前 B-b 问答尚未选择 | B-b 明确提交 green ribbon，原生问答结算一次 |
| --- | --- |
| [![四个不同内容回合同时待决；当前 B-b 问答尚未选择](images/n02-host-01-four-pending-B-question.png)](images/n02-host-01-four-pending-B-question.png) | [![B-b 明确提交 green ribbon，原生问答结算一次](images/n02-host-02-B-answer-settled.png)](images/n02-host-02-B-answer-settled.png) |

| A Host 停止前：原 A-b 问答待决 | 仅 A Host 被 SIGKILL；桌面进程与原会话保留，旧请求不可操作 |
| --- | --- |
| [![A Host 停止前：原 A-b 问答待决](images/n02-host-03-A-before-host-stop.png)](images/n02-host-03-A-before-host-stop.png) | [![仅 A Host 被 SIGKILL；桌面进程与原会话保留，旧请求不可操作](images/n02-host-04-A-host-stopped-same-desktop.png)](images/n02-host-04-A-host-stopped-same-desktop.png) |

| A Host 重启后恢复原 A-b 对话；工具安全中断，不重发 | B Host 停止前：原 B-a read 审批待决 |
| --- | --- |
| [![A Host 重启后恢复原 A-b 对话；工具安全中断，不重发](images/n02-host-05-A-recovered-original-history.png)](images/n02-host-05-A-recovered-original-history.png) | [![B Host 停止前：原 B-a read 审批待决](images/n02-host-03-B-before-host-stop.png)](images/n02-host-03-B-before-host-stop.png) |

| 仅 B Host 被 SIGKILL；桌面保持，旧审批不可操作 | B Host 重启后恢复原 B-a 对话；read 未获批准且未执行 |
| --- | --- |
| [![仅 B Host 被 SIGKILL；桌面保持，旧审批不可操作](images/n02-host-04-B-host-stopped-same-desktop.png)](images/n02-host-04-B-host-stopped-same-desktop.png) | [![B Host 重启后恢复原 B-a 对话；read 未获批准且未执行](images/n02-host-05-B-recovered-original-history.png)](images/n02-host-05-B-recovered-original-history.png) |

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [四个不同内容回合同时待决；当前 B-b 问答尚未选择](images/n02-host-01-four-pending-B-question.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1800×1200 | `6426d015bdb3ef054c49f2e740d52f91cb511cca307550d73a4e28edf4751daf` |
| [B-b 明确提交 green ribbon，原生问答结算一次](images/n02-host-02-B-answer-settled.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1800×1200 | `99d7bf7ea41120e29912eac9eaa779cf7b3f063f9f2d975c1a3d4195338a6a61` |
| [A Host 停止前：原 A-b 问答待决](images/n02-host-03-A-before-host-stop.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1800×1200 | `2d2eda240638b77f1cbaffe6d7e3adc2f39029f42990697a70d72a90f1248d71` |
| [仅 A Host 被 SIGKILL；桌面进程与原会话保留，旧请求不可操作](images/n02-host-04-A-host-stopped-same-desktop.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1800×1200 | `dbf238d162196e6c5db7398ab1ac6a5529500f68457942234432f6ebb8cf9652` |
| [A Host 重启后恢复原 A-b 对话；工具安全中断，不重发](images/n02-host-05-A-recovered-original-history.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1800×1200 | `1f47fc958d33c44684471dcc7410b85a75f252a0ab7edc758da01c79a14a05e9` |
| [B Host 停止前：原 B-a read 审批待决](images/n02-host-03-B-before-host-stop.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1800×1200 | `ae80df25fd802f54a062adadddc8a2b8a04e1b0849fa570c02b57dd223e6d675` |
| [仅 B Host 被 SIGKILL；桌面保持，旧审批不可操作](images/n02-host-04-B-host-stopped-same-desktop.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1800×1200 | `d9a665eea296165ec67f79966d3f7a8cc444cae6db45a7d6eaf582261747449f` |
| [B Host 重启后恢复原 B-a 对话；read 未获批准且未执行](images/n02-host-05-B-recovered-original-history.png) | [`5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057) | 1800×1200 | `d5b0daceeb86700d2feb775f84b3e8371e60b2bea7db91aa45e794384c47ec47` |

## 可选 MCP 服务故障与恢复

Linux `0.1.0-r2` 正式窗口，使用包内桌面程序与随包宿主，在 Debian 13 的独立 X11 会话中以普通用户运行。故障提示只出现在受影响的服务下。修复后需明确重启。[启动与恢复结果](PROGRESS.md#可选-mcp-服务故障与恢复)。

| 程序不可用，另一项仍可用 | 服务启动失败，配置保留 |
| --- | --- |
| [![程序不可用，另一项仍可用](images/R127-mcp-unavailable.png)](images/R127-mcp-unavailable.png) | [![服务启动失败，配置保留](images/R127-mcp-activation-failed.png)](images/R127-mcp-activation-failed.png) |

| 修复后两项均可用 | 普通引擎新建空会话 |
| --- | --- |
| [![修复后两项均可用](images/R127-mcp-recovered.png)](images/R127-mcp-recovered.png) | [![普通引擎新建空会话](images/R127-mcp-normal-session.png)](images/R127-mcp-normal-session.png) |

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [程序不可用，另一项仍可用](images/R127-mcp-unavailable.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 840×640 | `b2e78237a0514af3105fff8e5892c69a9ad078a131f20b71494285a6f66f9ef7` |
| [服务启动失败，配置保留](images/R127-mcp-activation-failed.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 840×640 | `3eda4c326d7bcc19cdda4432d1c8881b57a4ee7748aaa90e375b1a7238e9bbae` |
| [修好原路径并重启后恢复](images/R127-mcp-recovered.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 840×640 | `edc95be1d0d4a5271fad7715ae80c536880cc87a7f131862945032ba44e986ba` |
| [普通引擎新建空会话](images/R127-mcp-normal-session.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 1450×920 | `cb412165044e983c8458315b00febd15e9f03c0c20ff7887153076c22004e871` |

## Linux 桌面与六个扩展位

以下图片来自 GXDE OS 25.5 上的 [Linux amd64 发行包](PROGRESS.md#linux-amd64-完整桌面-010)。三入口使用普通用户安装环境。扩展位使用独立的 1600×1000 X11 桌面和合成会话历史，按窗口边界原尺寸取图。首次启用与重新启用后的设置画面相同，图表只列一次。

消息尾注只显示状态；侧栏、顶栏、输入区、设置和传送门悬浮面板五处可操作。[交互与拒绝对照](PROGRESS.md#六个原生扩展位)。

| 聊天收到本地模型回复 | 冷开读回且未重发 |
| --- | --- |
| [![聊天收到本地模型回复](images/linux-desktop-send.png)](images/linux-desktop-send.png) | [![冷开读回且未重发](images/linux-desktop-cold.png)](images/linux-desktop-cold.png) |

| 传送门初始窗口 | 待办初始窗口 |
| --- | --- |
| [![传送门初始窗口](images/linux-desktop-portal.png)](images/linux-desktop-portal.png) | [![待办初始窗口](images/linux-desktop-todo.png)](images/linux-desktop-todo.png) |

| 四个聊天扩展位同屏 | 会话置顶，尾注和状态条更新，真实路径插入草稿 |
| --- | --- |
| [![四个聊天扩展位同屏](images/linux-ui-04-chat-topbar-composer-sidebar-footer.png)](images/linux-ui-04-chat-topbar-composer-sidebar-footer.png) | [![会话置顶，尾注和状态条更新，真实路径插入草稿](images/linux-ui-05-topbar-and-composer-interacted.png)](images/linux-ui-05-topbar-and-composer-interacted.png) |

| 初始未开启设置扩展 | 启用后显示待办管理 |
| --- | --- |
| [![初始未开启设置扩展](images/linux-ui-00-settings-off.png)](images/linux-ui-00-settings-off.png) | [![启用后显示待办管理](images/linux-ui-00a-settings-enabled.png)](images/linux-ui-00a-settings-enabled.png) |

| 待办未完成 | 已完成 1 项 |
| --- | --- |
| [![待办未完成](images/linux-ui-02-settings-panel-before.png)](images/linux-ui-02-settings-panel-before.png) | [![已完成 1 项](images/linux-ui-03-settings-panel-after.png)](images/linux-ui-03-settings-panel-after.png) |

| 未固定，修订号 1 | 已固定，修订号 2 |
| --- | --- |
| [![未固定，修订号 1](images/linux-ui-08-floating-panel-before.png)](images/linux-ui-08-floating-panel-before.png) | [![已固定，修订号 2](images/linux-ui-09-floating-panel-after.png)](images/linux-ui-09-floating-panel-after.png) |

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [初始未开启设置扩展](images/linux-ui-00-settings-off.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 840×640 | `bf941068e549c40fd04f5027dfd61796cfbd8b59f41ad51e5a439179c5bcf58d` |
| [启用后显示待办管理](images/linux-ui-00a-settings-enabled.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 840×640 | `18b1eb6de4960807c17c90bb6f4efc50bd4970b42073431d449e32c02973708f` |
| [仅关闭待办插件，卡片撤回](images/linux-ui-00b-settings-disabled.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 840×640 | `c17812d1a0f3272a3d7a19ea20f11d1c96c6e6ec54d4e5ae31c730ff300327f0` |
| [待办未完成](images/linux-ui-02-settings-panel-before.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 760×720 | `474fd72e9b6770017a5ae499ec981135979109d329379050dd02d01302e759be` |
| [已完成 1 项](images/linux-ui-03-settings-panel-after.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 760×720 | `7326f9241108f94f252fc9f1801d8673a9de4c063019ab10de435ec0cda84494` |
| [四个聊天扩展位同屏](images/linux-ui-04-chat-topbar-composer-sidebar-footer.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 1450×920 | `68de8180f1d2085ee68bf90ffd0d38a3fedd6cdcbab618b875234bb624ba2221` |
| [会话置顶，尾注和状态条更新，真实路径插入草稿](images/linux-ui-05-topbar-and-composer-interacted.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 1450×920 | `577d0efd4f0e75870a1697cfe2f05b0796f6bc8c3aa734c13fba09cc34fdeee4` |
| [侧栏打开当前会话的置顶面板](images/linux-ui-06-sidebar-panel.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 760×720 | `7d84649e5d8d066bb27a43a8023d87c0846115be24848cec70c746bf55347873` |
| [取消置顶，尾注恢复，草稿仍在](images/linux-ui-06a-unpinned-note.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 1450×920 | `39d747a440517d6c6d1c03f2281e8e02bf91132dd54df301de03ce452b68d0d7` |
| [切到空会话 B，无 A 的草稿和尾注](images/linux-ui-06b-session-b.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 1450×920 | `692fd3ddfd3a525e11def998ebd1412c4d45ba4ab4f17cb553f9d4671bf4d447` |
| [回到 A，停用工作区插件后相关控件撤回](images/linux-ui-06c-disabled.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 1450×920 | `cf9bfecf74f5f6b2e14f862dbe901e395585e0a36d4e950679ee4b527413cafb` |
| [传送门展开暂存区概览入口](images/linux-ui-07-floating-panel-slot.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 420×237 | `2619c75fd0fc710d66e66ba3d3f9df93e0457bdacd349e219b5ca61b05cbca53` |
| [未固定，修订号 1](images/linux-ui-08-floating-panel-before.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 520×460 | `1b845dc5cec33e0ad624b51bc105a145eead6e9a47481523056ea5a19d5463fa` |
| [已固定，修订号 2](images/linux-ui-09-floating-panel-after.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 520×460 | `9012fdc4d51c42bcf1625fa7b2ce456cad7e40ecd9f98f1c8536becd2e0ed4a0` |
| [聊天收到本地模型回复](images/linux-desktop-send.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 1180×780 | `5367108edc645f6151c26853d5def084a11c474b6e6d4aad009d368a918ff29c` |
| [冷开读回且未重发](images/linux-desktop-cold.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 1180×780 | `30028e55dbb7695a8fc6e95447c47ca1732e578e3609115b49c1be02813e70e8` |
| [传送门初始窗口](images/linux-desktop-portal.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 420×184 | `5061c762bd89967d1dc9f9668172415058def42dc22d7b91c81a6d71d54a7475` |
| [待办初始窗口](images/linux-desktop-todo.png) | [`b5268a0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) | 320×136 | `dfb2d0fe3c3b70b3a778249efcb29d5d7139c86538aabf117ddf41a7308d7f7a` |

## 星小火与作品许可

安装[星小火选装包](PROGRESS.md#星小火选装包)后，形象跟随应用配色。选择「关闭形象」后，切换配色或重启都不再显示。未装包、缺少署名、隐藏后冷启动及卸载后的空态画面相同，只列一次。

原始设定稿：钛山 Tyson Tan（CC BY-SA，版本未注明）。浅、深两幅星火商店官网导出按比例缩放并保留标志。官网没有另列导出作者或单件许可，代码许可证不代替作品授权。详见[逐图来源、原件及修改说明](../../workspace/mascot-packs/spark.sparky/licenses/ATTRIBUTION.txt)。

| 首次启动 · 浅色 | 运行中切换深色 |
| --- | --- |
| [![首次启动 · 浅色](images/linux-sparky-first-launch-light-zh.png)](images/linux-sparky-first-launch-light-zh.png) | [![运行中切换深色](images/linux-sparky-live-dark-zh.png)](images/linux-sparky-live-dark-zh.png) |

| 浅色作品许可 | 深色作品许可 |
| --- | --- |
| [![浅色作品许可](images/linux-sparky-light-zh-license.png)](images/linux-sparky-light-zh-license.png) | [![深色作品许可](images/linux-sparky-dark-zh-license.png)](images/linux-sparky-dark-zh-license.png) |

| 英文首次启动 · 浅色 | 英文实时切换深色 |
| --- | --- |
| [![英文首次启动 · 浅色](images/linux-sparky-first-launch-light-en.png)](images/linux-sparky-first-launch-light-en.png) | [![英文实时切换深色](images/linux-sparky-live-dark-en.png)](images/linux-sparky-live-dark-en.png) |

| 隐藏后同配置冷启动 | 手动隐藏 · 深色 |
| --- | --- |
| [![隐藏后同配置冷启动](images/linux-sparky-hidden-cold-restart.png)](images/linux-sparky-hidden-cold-restart.png) | [![手动隐藏 · 深色](images/linux-sparky-hidden-after-click-dark.png)](images/linux-sparky-hidden-after-click-dark.png) |

| 浅色 · 键盘高亮 | 深色 · 键盘高亮 |
| --- | --- |
| [![浅色 · 键盘高亮](images/linux-sparky-settings-light-keyboard.png)](images/linux-sparky-settings-light-keyboard.png) | [![深色 · 键盘高亮](images/linux-sparky-settings-dark-keyboard.png)](images/linux-sparky-settings-dark-keyboard.png) |

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [首次启动 · 浅色](images/linux-sparky-first-launch-light-zh.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 1180×780 | `363c44bdd47c8c94627ab32db9f9dc84fe00392039f228a6bb77f1f733be962a` |
| [运行中切换深色](images/linux-sparky-live-dark-zh.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 1180×780 | `599c27e456a435d0dc2625cf2f210d70a003d28fa59eef1e4bf6201c141d5826` |
| [浅色作品许可](images/linux-sparky-light-zh-license.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 660×560 | `65e11930f8f365094cd0e1cc16224135b6c792824d222323821b27369ed24dd8` |
| [深色作品许可](images/linux-sparky-dark-zh-license.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 660×560 | `4cd2b7beb8f18a7ab791c13e0de2069b40530af3f471df04aefeadb8543ce5b8` |
| [英文首次启动 · 浅色](images/linux-sparky-first-launch-light-en.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 1180×780 | `4cf624a4310fe8b1acbe29adc80895ce4b96d2341a8694c94bf18bc1575de9a7` |
| [英文实时切换深色](images/linux-sparky-live-dark-en.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 1180×780 | `eef36a46faf2e993aebe2a00745231767389ceff649560cbf82d29b8bc1b2771` |
| [英文浅色作品许可](images/linux-sparky-light-en-license.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 660×560 | `1e944b2290e7a8a096fc985165f5b2cda0a89ec4ce0246bc537482e643800b9e` |
| [英文深色作品许可](images/linux-sparky-dark-en-license.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 660×560 | `97f83e2e35d36047bbc409e91e74f7770344c9d9d1f39850c4c348feb0643676` |
| [浅色作品许可 · 选区](images/linux-sparky-light-zh-license-selection.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 660×560 | `19cb9ed00d63dfe8c2582a24a0be078885b93b78eaffd91769c1d0532382a33d` |
| [深色作品许可 · 选区](images/linux-sparky-dark-zh-license-selection.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 660×560 | `06c5e5e54d1f0e0bdad9cc5a9d7b512155cb7a83bc071559633c581c01ef88c4` |
| [隐藏后同配置冷启动](images/linux-sparky-hidden-cold-restart.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 1180×780 | `041378a56825d514f78b28987a3613113959a636742678e8870cbce8ee8081e2` |
| [手动隐藏 · 深色](images/linux-sparky-hidden-after-click-dark.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 1180×780 | `2b340fa2cd08fed6af90bd85702f4deaf808b5a29f3f37be2f423fd27420773f` |
| [浅色 · 许可按钮悬停](images/linux-sparky-button-light-license.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 1180×780 | `ed9f2ab8c3148ff5b1a5e2ef05517f20c5fa02beae564488b234895fa3d17d4f` |
| [浅色 · 隐藏按钮悬停](images/linux-sparky-button-light-hide.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 1180×780 | `18076ef1995547cb6ba6bd663f43b1d8c89431453236a88848370f228cc2e6d2` |
| [深色 · 许可按钮悬停](images/linux-sparky-button-dark-license.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 1180×780 | `63997fb85a6df65f39cb4995163a468f8722147ea6c98ea55455b6f935289db9` |
| [深色 · 隐藏按钮悬停](images/linux-sparky-button-dark-hide.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 1180×780 | `122d95b278c46b7bf1f827dbda6e922c0923e40aa0f6cd72873ba7f0daf0b177` |
| [浅色 · 下拉选中](images/linux-sparky-settings-light-selected.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 880×680 | `4b758f218db9ffe2bb3d03e91696eddaba8576d07baae4e1e31bed591fe8af06` |
| [深色 · 下拉选中](images/linux-sparky-settings-dark-selected.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 880×680 | `a4706c0158b47a50ba802e8bd513cfbf7cae7c867e485f861f8ab7f1e184fbdd` |
| [浅色 · 悬停未选项](images/linux-sparky-settings-light-hover.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 880×680 | `335ccf976456b7e7e4017eea4f6f1c73e9a11847472e7b37b916a67157b54f14` |
| [深色 · 悬停未选项](images/linux-sparky-settings-dark-hover.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 880×680 | `bde92e604652abbc79860886ff733fa1300f10a706519fe86273630543857e26` |
| [浅色 · 键盘高亮](images/linux-sparky-settings-light-keyboard.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 880×680 | `4c7e5c4e3c3557a4e5f88e74242d5d00b983c6d3c894f691ab878add8117f692` |
| [深色 · 键盘高亮](images/linux-sparky-settings-dark-keyboard.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 880×680 | `5c38ab03642fa08882815417faee85eb419f2bb3cf42924c1bd6fbd2646112fd` |
| [浅色 · 设置许可切图复位](images/linux-sparky-settings-license-light.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 600×520 | `34c3a4834d175c2edce6a7c37fb000fa5256c87070dd2a7da83d627d5bc40133` |
| [深色 · 设置许可切图复位](images/linux-sparky-settings-license-dark.png) | [`951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0) | 600×520 | `e49f48d298cda0d99ed344af272dc3e91d8f298a6ca3504b46fbdc229129af2f` |

## 设置：数据目录反馈（隔离）

在「新数据目录」输入相对路径 `x`，用键盘提交。目录没有切换，焦点仍在切换按钮上。下表是 [`8c183a6d`][dir-build] 的 **Qt 6.8.2 离屏原窗**（GXTK7 0.1.4-4，软件绘制），不是实机截图。左列为简体中文，右列为 `fr_CA` 回退到英文的数据目录页；宽窗下方的 MCP 说明仍是中文。

| 窗口与字号 | 简体中文 | 英文回退 |
|---|---|---|
| 窄窗 · 12 px | [![窄窗 · 12 px，中文](images/R137-settings-data-zh_CN-narrow.png)](images/R137-settings-data-zh_CN-narrow.png) | [![窄窗 · 12 px，英文回退](images/R137-settings-data-fr_CA-narrow.png)](images/R137-settings-data-fr_CA-narrow.png) |
| 窄窗 · 38 px | [![窄窗 · 38 px，中文](images/R137-settings-data-zh_CN-38px.png)](images/R137-settings-data-zh_CN-38px.png) | [![窄窗 · 38 px，英文回退](images/R137-settings-data-fr_CA-38px.png)](images/R137-settings-data-fr_CA-38px.png) |
| 宽窗 · 12 px | [![宽窗 · 12 px，中文](images/R137-settings-data-zh_CN-wide.png)](images/R137-settings-data-zh_CN-wide.png) | [![宽窗 · 12 px，英文回退](images/R137-settings-data-fr_CA-wide.png)](images/R137-settings-data-fr_CA-wide.png) |

窄窗放大前，中文提示一行，英文两行。反馈出现后将字号从 24 px 调到 38 px，窗口自动滚到反馈处：中文按钮一行、提示三行，英文按钮两行、提示五行。两种语言的按钮和提示都完整可见，页首已滚出视口。正常宽窗下，两种提示都只占一行。

原版的三节设置没有数据目录页，只对照侧栏选中样式。分别用上方署名的摄影壁纸和纯色父窗复拍，设置窗保持白底，按钮和提示区未见差异。这里保留摄影父窗下的 RGB 原图，黑边是窗口外缘，不作透明度验证。相对路径被拒绝不等于只读目录回滚或成功迁移。

| 原图 | 产品版本 | 尺寸 | SHA-256 |
|---|---|---|---|
| [窄窗 · 12 px，中文](images/R137-settings-data-zh_CN-narrow.png) | [`8c183a6d`][dir-build] | 740×520 | `91f1b9acefeb7f12ff3c4d8485f5e8a8bd04adad60d714514be006c765c1c2a9` |
| [窄窗 · 12 px，英文回退](images/R137-settings-data-fr_CA-narrow.png) | [`8c183a6d`][dir-build] | 740×520 | `7d069bfcf4d2eb4c4eb1e12812e0ed5591a17efab616ed9dfe831eff8ecdc3db` |
| [窄窗 · 38 px，中文](images/R137-settings-data-zh_CN-38px.png) | [`8c183a6d`][dir-build] | 740×520 | `344c100483ef32198ae22dad5e3a189556a0bfc6b097db31e0254e124cb914c5` |
| [窄窗 · 38 px，英文回退](images/R137-settings-data-fr_CA-38px.png) | [`8c183a6d`][dir-build] | 740×520 | `509cb1fcfc2fb66d0b30f0090004ce9b5f0c0ca35177d420297d86eb544f0629` |
| [宽窗 · 12 px，中文](images/R137-settings-data-zh_CN-wide.png) | [`8c183a6d`][dir-build] | 880×680 | `c527df135482937bbb8ace0236d25ccfe796f98aff04c3bb98c3b28d0a0464e3` |
| [宽窗 · 12 px，英文回退](images/R137-settings-data-fr_CA-wide.png) | [`8c183a6d`][dir-build] | 880×680 | `0c120838b7327b800fdc8c16aa664e8843583c8f9e08c2648c89a3012689aedd` |

[dir-build]: https://github.com/jiwangyihao/gxde-aios-v3/commit/8c183a6dfaa6e2ebb93e8923335874857d600657

## 设置：本机引擎的两项工具

在「引擎连接」中可为本次启动分别选择隔离浏览器和电脑控制。**六张原窗均来自 Debian 13 私有 X11 的隔离安装，不是 GXDE OS 实机或正式发行包。** 完整版五张、精简版一张；[r2 已连接原窗](#设置引擎连接简体中文)另列。

| 完整：两项可选，默认均未勾选 | 精简：两项均未勾选且不可用 |
| --- | --- |
| [![完整：两项可选，默认均未勾选](images/R133-engine-full-default.png)](images/R133-engine-full-default.png) | [![精简：两项均未勾选且不可用](images/R133-engine-slim-default.png)](images/R133-engine-slim-default.png) |

| 完整：引擎已停止，两项已勾选 | 完整：重启后已连接，两项勾选且锁定 |
| --- | --- |
| [![完整：引擎已停止，两项已勾选](images/R133-engine-full-both-selected.png)](images/R133-engine-full-both-selected.png) | [![完整：重启后已连接，两项勾选且锁定](images/R133-engine-full-both-restart.png)](images/R133-engine-full-both-restart.png) |

| 完整：缺隔离浏览器，仅电脑控制可选且已勾选 | 完整：缺电脑控制组件，仅隔离浏览器可选且已勾选 |
| --- | --- |
| [![完整：缺隔离浏览器，仅电脑控制可选且已勾选](images/R133-engine-full-missing-browser.png)](images/R133-engine-full-missing-browser.png) | [![完整：缺电脑控制组件，仅隔离浏览器可选且已勾选](images/R133-engine-full-missing-provider.png)](images/R133-engine-full-missing-provider.png) |

| 原尺寸图片与状态 | 受测版本（桌面 / Host 基线） | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [完整：两项可选，默认均未勾选](images/R133-engine-full-default.png) | [`7ba46dd0` / `0b81a328`][engine-builds] | 840×640 | `281ed328f7c3f0c83305f80d95e86e9bfeb87c19a26442e2f5f98ffb180f4e8b` |
| [精简：两项均未勾选且不可用](images/R133-engine-slim-default.png) | [`7ba46dd0` / `f9ce6988`][engine-builds] | 840×640 | `7024788956e280f604e0f629182583eed681222e8a2ae79687ba0905e3a1693f` |
| [完整：引擎已停止，两项已勾选](images/R133-engine-full-both-selected.png) | [`7ba46dd0` / `0b81a328`][engine-builds] | 840×640 | `cbaaec8212ddf65b30be5d0f6690fe5dc726806aef12ccb26be8cf3c98a9e834` |
| [完整：重启后已连接，两项勾选且锁定](images/R133-engine-full-both-restart.png) | [`7ba46dd0` / `0b81a328`][engine-builds] | 840×640 | `554167252eb198f630a1e8ee4d8a0f1347121a40f06fe1ad20bb70d7a9d1c61f` |
| [完整：缺隔离浏览器，仅电脑控制可选且已勾选](images/R133-engine-full-missing-browser.png) | [`7ba46dd0` / `0b81a328`][engine-builds] | 840×640 | `c612eff49fbfe0e891c63763d188f27c2c2a4f2853b5a8ab3ffce9a8fe975450` |
| [完整：缺电脑控制组件，仅隔离浏览器可选且已勾选](images/R133-engine-full-missing-provider.png) | [`7ba46dd0` / `0b81a328`][engine-builds] | 840×640 | `961689da559526064f2deb85afb952907dc059b74aa1c6b5728170a5174584f6` |

完整安装使用 `0b81a328` 联合 Host，精简安装使用 `f9ce6988` 基线的 Host，未带两项可选组件。缺件两图取自完整安装的独立副本，分别移走浏览器或电脑控制组件后停机取景，并非精简版。见[两套安装件摘要与启动、重启记录][engine-builds]。

逐张目审：八节侧栏选中「引擎连接」，两项说明与启停按钮均完整可读。完整版提示开启隔离浏览器后不会逐次询问，控制电脑前仍需在本机确认。输入框只有占位提示，已连接图只显示本机回环地址；无真实凭据、个人资料或其他窗口。六图直接复制，未裁剪、缩放、遮盖或拼接。**勾选不等于授权**，画面不证明执行过浏览器操作或控制过电脑。

[engine-builds]: PROGRESS.md#本机引擎的两项工具

## 设置：引擎连接（简体中文）

这是 Linux `0.1.0-r2` 在 GXDE OS 实机私有 X11 中的完整原窗。八节侧栏选中「引擎连接」，右侧显示「已登录 DSH」和「本机引擎已连接」。可见地址仅为本机回环，空输入框中是占位提示，不含凭据。[新版双选项](#设置本机引擎的两项工具)另列，不用隔离图替换本次实机记录。

[![简体中文引擎连接：已登录 DSH，桌面管理的本机引擎已连接](images/current-settings-engine-zh-r2.png)](images/current-settings-engine-zh-r2.png)

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [引擎连接：简体中文，本机引擎已连接](images/current-settings-engine-zh-r2.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 840×592 | `037580072cad437d8466551ed0e905ed61c99e4255f2d68559cbac151999927d` |

本图只展示这一页的连接状态，不证明重启或停止操作，也不覆盖其余七节、加拿大法语（`fr_CA`）回退或窄窗。[服务端隔离窗口的宽窄窗和语言回退记录](PROGRESS.md#设置导航与传送门首图隔离-linuxx11)不计作实机图。

## 设置：桌面集成（简体中文）

Linux `0.1.0-r2` 在 GXDE OS rina 实机私有 X11 中的完整原窗。八节侧栏选中「桌面集成」。全屏时隐藏传送门未勾选，拖动时自动弹出传送门已勾选。此场使用独立数据目录，登录保活选项不可用，窗口提示无系统托盘。

[![简体中文桌面集成：拖动时自动弹出传送门已勾选，登录保活不可用](images/current-settings-desktop-zh-r2.png)](images/current-settings-desktop-zh-r2.png)

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [桌面集成：简体中文，独立数据目录，未登录本机 DSH](images/current-settings-desktop-zh-r2.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 840×600 | `3a452d8475487d4b8b1074976de4b1755e903db9e9ef94f733e65b2196e20d91` |

本图取自实机独立回传的原件，未使用字节相同的服务器隔离图。此场未启动 Host，未操作设置开关，只记录「桌面集成」的可见状态。下方「远程设备」的未登录提示不算该节实拍，也不据此判定任何功能通过。新版[中英文通知说明](#桌面集成中的通知说明)按两种隔离构建另列。

## 后台审批与窗口跃迁通知

**点击通知只打开原请求。** 以下 13 张均来自 [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) 的 Linux 私有 X11（Ubuntu 26.04、Qt 6.10.2）。同一份源码分别使用 `freedesktop`（8 张）和 `unsupported`（5 张）通知后端。后者仍在 Linux 上运行，不是 Windows 或 macOS 原机图。[Windows 完整版与精简版](#windows-x64-桌面集成通知说明)和[macOS 完整版的自有设置窗](#macos-arm64-桌面集成通知说明)另列。[双构建与操作记录](PROGRESS.md#两种通知后端的隔离对照) · [旧版 GXDE OS 实机记录](PROGRESS.md#后台审批通知)。

### 桌面集成中的通知说明

上排为 `freedesktop`，下排为 `unsupported`。两版均显示托盘可用；能否发布系统通知与托盘是否可用是两件事。下排说的是**此构建不支持**，不是通知服务暂时离线。

| 简体中文（zh_CN） | 英文（en_US） |
| --- | --- |
| [![freedesktop · 中文：尝试发送，点击只定位原请求](images/R134-notice-linux-zh_CN-settings.png)](images/R134-notice-linux-zh_CN-settings.png) | [![freedesktop · 英文：点击不批准也不拒绝](images/R134-notice-linux-en_US-settings.png)](images/R134-notice-linux-en_US-settings.png) |
| [![unsupported · 中文：此版本不支持系统通知，仍可在聊天中处理](images/R134-notice-unsupported-zh_CN-settings.png)](images/R134-notice-unsupported-zh_CN-settings.png) | [![unsupported · 英文：此构建不支持系统通知，仍可在聊天中处理](images/R134-notice-unsupported-en_US-settings.png)](images/R134-notice-unsupported-en_US-settings.png) |

### 待审批横幅与聊天定位

`freedesktop`：右上角的 Dunst 横幅只提示有请求待确认。点击后，聊天卡多出「查看审批请求」标题和蓝色粗框，合成的 `read_file` 请求仍为「等待处理」。

| 中文：横幅与点击后的聊天 | 英文：横幅与点击后的聊天 |
| --- | --- |
| [![freedesktop · 中文：Dunst「待审批」横幅](images/R134-notice-linux-zh_CN-approval-notice.png)](images/R134-notice-linux-zh_CN-approval-notice.png) | [![freedesktop · 英文：Dunst「Approval required」横幅](images/R134-notice-linux-en_US-approval-notice.png)](images/R134-notice-linux-en_US-approval-notice.png) |
| [![freedesktop · 中文：点击后定位「查看审批请求」，等待处理](images/R134-notice-linux-zh_CN-pending-in-chat.png)](images/R134-notice-linux-zh_CN-pending-in-chat.png) | [![freedesktop · 英文：点击后定位「Review approval request」，Pending](images/R134-notice-linux-en_US-pending-in-chat.png)](images/R134-notice-linux-en_US-pending-in-chat.png) |

`unsupported`：没有系统横幅。手动重开聊天，卡片仍列出允许这一次、拒绝、转交审批三个选项，没有通知定位标题。两版均未选择任何一项，**没有作出审批决定**。

| 中文：手动重开 | 英文：手动重开 |
| --- | --- |
| [![unsupported · 中文：手动重开聊天，等待处理](images/R134-notice-unsupported-zh_CN-pending-in-chat.png)](images/R134-notice-unsupported-zh_CN-pending-in-chat.png) | [![unsupported · 英文：手动重开聊天，Pending](images/R134-notice-unsupported-en_US-pending-in-chat.png)](images/R134-notice-unsupported-en_US-pending-in-chat.png) |

### 窗口跃迁提醒与悬停提示

`freedesktop`：守护模式检测到不支持窗口跃迁时，Dunst 显示普通提醒。这不是审批请求。检测使用 Qt 离屏平台触发，横幅由私有 X11 中的 Dunst 绘制。

| 中文：窗口跃迁不可用 | 英文：窗口跃迁不可用 |
| --- | --- |
| [![freedesktop · 中文：Dunst「传送门：窗口跃迁不可用」](images/R134-notice-linux-zh_CN-daemon-notice.png)](images/R134-notice-linux-zh_CN-daemon-notice.png) | [![freedesktop · 英文：Dunst「Portal: Window switching unavailable」](images/R134-notice-linux-en_US-daemon-notice.png)](images/R134-notice-linux-en_US-daemon-notice.png) |

`unsupported`：守护检测未显示系统横幅。下图是另一次在没有 EWMH 窗口管理器的 X11 会话中，悬停跃迁入口看到的**应用内提示**。仅有英文图，暂存列表尚未读入，底栏显示只读。不能据此判断暂存或跃迁成功。

[![unsupported · 英文：传送门内悬停提示无 EWMH 窗口管理器，暂存区只读](images/R134-notice-unsupported-en_US-portal-tooltip.png)](images/R134-notice-unsupported-en_US-portal-tooltip.png)

逐张目审：四张设置图保留 840×640 原窗，通知说明完整可读。其余九张保留 1360×900 私有显示区全帧和黑色背景；英文传送门本身为 420×212。画面仅见本应用、合成请求及其托盘和通知，无私人会话、凭据或其他应用内容。原件未裁剪、缩放、遮盖、拼接或重编码。

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [freedesktop · 中文：尝试发送，点击只定位原请求](images/R134-notice-linux-zh_CN-settings.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 840×640 | `4107fc3aec530122ae2c894d52c06dbf54c51de5e64d5e286399215165d9b377` |
| [freedesktop · 英文：点击不批准也不拒绝](images/R134-notice-linux-en_US-settings.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 840×640 | `27e62a2e405291aa4765296bc72124e1b3e91c6886cc753922a09d89243474fa` |
| [unsupported · 中文：此版本不支持系统通知，仍可在聊天中处理](images/R134-notice-unsupported-zh_CN-settings.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 840×640 | `c33a8de8d368d375ac97c6123bded90a284f6522a619d200ed306c7a39357a62` |
| [unsupported · 英文：此构建不支持系统通知，仍可在聊天中处理](images/R134-notice-unsupported-en_US-settings.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 840×640 | `b02dede422f99b510d9603b667e1b5dd9725614e406df6cea8ae2519b6d5eb6c` |
| [freedesktop · 中文：Dunst「待审批」横幅](images/R134-notice-linux-zh_CN-approval-notice.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 1360×900 | `d5b1069fefc92595311643ebe9c1c5b1e66cd563a316908fce9695913411ede7` |
| [freedesktop · 英文：Dunst「Approval required」横幅](images/R134-notice-linux-en_US-approval-notice.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 1360×900 | `e9f4d52d6a8dc09d3f3e12a3bff1a28db4bde674892fe1da54b5c79d45a30393` |
| [freedesktop · 中文：点击后定位「查看审批请求」，等待处理](images/R134-notice-linux-zh_CN-pending-in-chat.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 1360×900 | `63e6bbc9be0b9eb12ebe0d4e931e78aa7795aa73e7dd632f76d5e34a4dbeae9b` |
| [freedesktop · 英文：点击后定位「Review approval request」，Pending](images/R134-notice-linux-en_US-pending-in-chat.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 1360×900 | `378ef2e6c270e6550f716e152cf276540a0c275218667c9ec2992ec4bd05a6c4` |
| [unsupported · 中文：手动重开聊天，等待处理](images/R134-notice-unsupported-zh_CN-pending-in-chat.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 1360×900 | `eb05ca15be6652d54520e7be5687dd623b869d67c16748c72a9aa2c88478b807` |
| [unsupported · 英文：手动重开聊天，Pending](images/R134-notice-unsupported-en_US-pending-in-chat.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 1360×900 | `6f116e5a4ad61972c4e7c1963c7a6c5735139215c232a58a838419282593c17d` |
| [freedesktop · 中文：Dunst「传送门：窗口跃迁不可用」](images/R134-notice-linux-zh_CN-daemon-notice.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 1360×900 | `9498bd20f83e71f07215c3646f9ab5a16e64c57777389bc2f90d1610c64314ba` |
| [freedesktop · 英文：Dunst「Portal: Window switching unavailable」](images/R134-notice-linux-en_US-daemon-notice.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 1360×900 | `64a872d7e1b0a5c5d54d56bb60181756b200fb3db75db2777c34e14d3acc14ed` |
| [unsupported · 英文：传送门内悬停提示无 EWMH 窗口管理器，暂存区只读](images/R134-notice-unsupported-en_US-portal-tooltip.png) | [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03) | 1360×900 | `f2619e2739b648e30c63746c6246a590c72f7d81fa6d05d01d656cbefda2c602` |

## 设置：社区扩展（简体中文）

Linux `0.1.0-r2` 在 GXDE OS 实机私有 X11 中的浅色原窗。八节侧栏选中「社区扩展」，页面提示「未找到扩展。连接服务器后再刷新。」网页地址栏只有占位提示，「允许在浏览器中打开网页扩展」和「显示所选形象」均关闭，底部显示「不使用形象包」。

[![简体中文社区扩展：未连接服务器，网页扩展与形象显示均关闭](images/current-settings-community-zh-r2.png)](images/current-settings-community-zh-r2.png)

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [社区扩展：简体中文，未连接服务器，网页扩展与形象显示均关闭](images/current-settings-community-zh-r2.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 840×480 | `13d56362cbde0f51541b2215f832fde3c32cfa3d95daeedc03f0b24a83af927f` |

形象包路径指向本场专用的临时空目录。本场只用键盘导航，未启动 Host，未填写表单或操作开关；不证明刷新、启用、授权或浏览器访问，也不覆盖扩展列表、`fr_CA` 回退或窄窗。

## 设置：模型账号列表与待补状态

「连接代理」之后新增了第八节「MCP stdio」。原来的六张设置图都拍到了完整的七节侧栏，已从当前展示撤下。[七节版实拍、受测版本和图片摘要](https://github.com/jiwangyihao/gxde-aios-v3/blob/53b6d663831bdd7bf8886e256e9b4e7a880a8b48/docs/real-device-qa/GXDE-VISUAL-IMAGES.md#设置七节)仅供回看旧版。

[`c8586447`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c8586447048a60af1ee0413bd121836a43389560) 的旧验收只取八节导航与标题，不含表单。下图是 Linux `0.1.0-r2` 的浅色账号下拉原窗：八节侧栏、两条合成账号、Alpha 默认标记和“已读取宿主中的 2 个模型账号”同屏；「计价单位」和「模型目录」选项也可见。账号名称、短标识和模型名均为合成资料。

[![模型请求：浅色账号列表，两条合成账号，Alpha 为默认](images/current-settings-model-accounts-light-r2.png)](images/current-settings-model-accounts-light-r2.png)

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [模型请求：浅色账号列表，两条合成账号，Alpha 为默认](images/current-settings-model-accounts-light-r2.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 840×640 | `874176f8b308e004f88df3d1865929913aa90be7b9959875817d90ec991e891a` |

与只读原版 `f7f8afd` 的深色、三节设置账号页对照，新版为浅色、八节导航，账号下拉和当前模型仍分别呈现；这不是同主题像素对齐图。此帧只证明列表读取与展开，不证明编辑、保存、刷新、模型发现、重试或搜索授权，也不证明表单已滚动到末尾或其余设置页已补齐。原始 RGBA 全帧没有全透明像素；不据此冒记现场品红衬底或深色状态已验。

既有同名替换后的取消、保存和 Tab／Shift+Tab 焦点结果是另批功能记录，不由这张列表图代签。仍需补拍深色列表、浅深色完整编辑动作、保存反馈及刷新后的列表；密钥栏不得采集，并分别核原窗、品红衬底和 4× 接缝。

百炼套餐及地区切换、模型发现成功与失败后重试、账号初读失败时的重读焦点仍缺图。

## 设置：搜索授权（合成预置）

Linux `0.1.0-r2` 在 GXDE OS rina 实机的独立私有 X11 和 D-Bus 会话中分别取景，使用新建的合成配置。浅色和深色原窗均在八节侧栏选中「模型请求」，展开「搜索授权」，显示「搜索服务：桌面宿主 · DeepSeek 消息搜索」和「搜索密钥已保存」。

| 浅色 · 独立授权已配置（合成预置） | 深色 · 独立授权已配置（合成预置） |
| --- | --- |
| [![模型请求 · 搜索授权：独立授权已配置（浅色，合成预置）](images/current-settings-model-search-saved-light-r2.png)](images/current-settings-model-search-saved-light-r2.png) | [![模型请求 · 搜索授权：独立授权已配置（深色，合成预置）](images/current-settings-model-search-saved-dark-r2.png)](images/current-settings-model-search-saved-dark-r2.png) |

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [模型请求 · 搜索授权：独立授权已配置（浅色，合成预置）](images/current-settings-model-search-saved-light-r2.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 840×640 | `32e8d0da2433534a1a5f8d734172f1b84a78dcf9754ed4f2a9135e0245671c73` |
| [模型请求 · 搜索授权：独立授权已配置（深色，合成预置）](images/current-settings-model-search-saved-dark-r2.png) | [`c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) | 840×640 | `fb162a4b1ee7739d37cfcda378fc8f78fdd06d148a5f82cc1ef6a78e5e341c10` |

两张原窗四边完整，中文提示无遮挡。账号和模型均为合成资料，地址仅指向本机回环，密钥输入框只显示占位提示。**两场的「已保存」均来自合成预置，不是实际保存或授权的结果。** 取景时未操作密钥输入框，未写入账号、设置或凭据，也未发出模型请求。

搜索授权的沿用、未配置、移除确认和执行保存后的反馈仍缺实机图。[账号与搜索服务的操作记录](PROGRESS.md#切换账号套餐和搜索服务)另列；隔离桌面图、诊断图、退回图及结果未知的批次不作实机图。

## 登录后保活与托盘退出

| 新会话仍勾选保活（设置局部） | 从主托盘退出 |
| --- | --- |
| [![桌面集成的保活设置](images/current-k9-enabled.png)](images/current-k9-enabled.png) | [![退出 GXDE AIOS](images/current-k9-quit-menu.png)](images/current-k9-quit-menu.png) |

[三次独立图形会话的启动情况与外接引擎对照](PROGRESS.md#登录后保活与托盘退出)。设置图仅截取桌面集成区域，保留原始像素。

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [保活启用后的桌面集成设置（局部）](images/current-k9-enabled.png) | [`b4a47a03`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b4a47a03798d76771e354899950d74446ead2d5d) | 599×394 | `69e1f81c41ad854ab919894970fc6437371e79ae1429816421b723c557594068` |
| [主托盘的退出菜单](images/current-k9-quit-menu.png) | [`b4a47a03`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b4a47a03798d76771e354899950d74446ead2d5d) | 138×102 | `83eb2a655b7e2933846b3834ac186e654ce19f99105d42095fb7280a7d39b3e6` |

## 桌面待办

| 待办列表 | 编辑与保存 |
| --- | --- |
| [![仅第一项完成，第二项未勾选](images/current-todo-first-complete.png)](images/current-todo-first-complete.png) | [![编辑独立窗：草稿已改，未保存](images/current-todo-edit-unsaved.png)](images/current-todo-edit-unsaved.png) |
| [![移除副屏后，原事项在主屏可见](images/current-todo-recovered.png)](images/current-todo-recovered.png) | [![编辑保存后，重启保留新内容](images/current-todo-cold.png)](images/current-todo-cold.png) |

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [已同步的空待办列表](images/todo-empty-synchronized.png) | [`3c481966`](https://github.com/jiwangyihao/gxde-aios-v3/commit/3c481966da09feb34f349a88bc1e2069b14faa87) | 320×136 | `d946affc17a5ec109b3cb2b0fc1cc24893022595f10e9d358612647ab539dfee` |
| [两项均未完成，保留按钮焦点和新建提示](images/current-todo-two-pending.png) | [`3c481966`](https://github.com/jiwangyihao/gxde-aios-v3/commit/3c481966da09feb34f349a88bc1e2069b14faa87) | 320×144 | `ad13f007f2418e94c12b3fbdd9607989aa626ef9a57a4fc45f8f41487e0a6f50` |
| [仅第一项完成，第二项未勾选](images/current-todo-first-complete.png) | [`3c481966`](https://github.com/jiwangyihao/gxde-aios-v3/commit/3c481966da09feb34f349a88bc1e2069b14faa87) | 320×144 | `f6188bec757b2c74ad115c8e9ebd147333a485f503282d156c60e9984b832988` |
| [移除副屏后，原事项在主屏可见](images/current-todo-recovered.png) | [`61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be) | 320×136 | `d472288fead1e5f1b8f97a9c27a9f2401303443fb7316e9d95e77442188ad037` |
| [编辑独立窗：草稿已改，未保存](images/current-todo-edit-unsaved.png) | [`61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be) | 440×212 | `ba48ca2a5b81a1a62393e0ccb2463a3528170bdc6748a7f327953b8f1336a452` |
| [编辑保存后，重启保留新内容](images/current-todo-cold.png) | [`61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be) | 320×136 | `3b58b11f27d52b463c37190e4e84cce47e7d8edd41b54e10443776a695330cba` |

撤去副屏后，待办回到主屏。将 `Plan tomorrow` 改为 `Plan tomorrow at noon` 并保存，重启后同一事项仍未勾选。[查看重开位置与保存结果](PROGRESS.md#待办重开与撤屏恢复)。

## 自动化任务

| 确认删除当前任务 | 普通消息和相邻任务的回复仍在 |
| --- | --- |
| [![删除前的任务范围提示](images/linux-schedule-delete.png)](images/linux-schedule-delete.png) | [![两条回复和三条已停止记录](images/current-schedule-retained.png)](images/current-schedule-retained.png) |

[查看暂停、删除和到期时的处理结果](PROGRESS.md#本地媒体与自动化任务)。

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [确认删除在途任务](images/linux-schedule-delete.png) | [`6a1c5c7a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/6a1c5c7a02991e6508d7857cfc80cfe87bce6125) | 1440×960 | `f5884450ece16566305dfbc7abe292c69e82c82cfd6b3f282cbe3e220983cfd5` |
| [普通消息和相邻任务的回复仍在](images/current-schedule-retained.png) | [`6a1c5c7a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/6a1c5c7a02991e6508d7857cfc80cfe87bce6125) | 1440×960 | `394869f99371f95927d78c7fc07b1e9c0b16c1c4c5793dd19092e667002a69d8` |

## VS Code 工作区编辑

| Orchid-A：拒绝第一次编辑 | Cedar-B：仅允许本次编辑 | 回到 Orchid-A：再次拒绝 |
| --- | --- | --- |
| [![Orchid-A：拒绝第一次编辑](images/linux-vscode-reject-preview.png)](images/linux-vscode-reject-preview.png) | [![Cedar-B：仅允许本次编辑](images/linux-vscode-accepted-preview.png)](images/linux-vscode-accepted-preview.png) | [![回到 Orchid-A：再次拒绝](images/linux-vscode-return-preview.png)](images/linux-vscode-return-preview.png) |

三个窗口状态都在审批前截取。确认框列出工作区和路径，状态栏显示“GXDE AIOS 正在处理提问”。[查看逐轮审批、命令解锁与文件结果](PROGRESS.md#vs-code-工作区编辑)。

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [Orchid-A：拒绝第一次编辑](images/linux-vscode-reject-preview.png) | [`5eea797a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5eea797a4bbecd2ec9b7137d86829115e06d1827) | 1440×900 | `acfa4b462ee9086e51427b7690a48edbfa4580b9c0b67ce68001690bc23904f2` |
| [Cedar-B：仅允许本次编辑](images/linux-vscode-accepted-preview.png) | [`5eea797a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5eea797a4bbecd2ec9b7137d86829115e06d1827) | 1440×900 | `f3d6d3d64aa6981b61e2835e3a366e5fd9db53016ab3809a96c920f042f53330` |
| [回到 Orchid-A：再次拒绝](images/linux-vscode-return-preview.png) | [`5eea797a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5eea797a4bbecd2ec9b7137d86829115e06d1827) | 1440×900 | `4ae2ae7987046ef72f0b3c3e22877f5a650396b65ad1b596d7e8179bb29c93bc` |

## 传送门、内容工厂与结果窗

[R228 精简态拖柄 · Linux 隔离截图](#传送门精简态拖柄r228)。下方各版本原图保留拍摄时的界面。

| 选中原生接收窗口，尚未松手 | 录音转写后，文字留在草稿中 |
| --- | --- |
| [![原生窗口跃迁](images/current-portal-native-selection.png)](images/current-portal-native-selection.png) | [![本地转写草稿](images/current-voice-transcribed-draft.png)](images/current-voice-transcribed-draft.png) |

**KWin X11 历史图 · `f17c6042`**（非下方 Labwc 修复版）。

| 拖入跃迁区，列出两个窗口 | 按 Esc 取消，网格收起 | 切换目标后重开，暂存仍为空 |
| --- | --- | --- |
| [![KWin 下的两个窗口](images/current-portal-kwin-grid.png)](images/current-portal-kwin-grid.png) | [![取消后回到拖源](images/current-portal-kwin-cancel.png)](images/current-portal-kwin-cancel.png) | [![重开后等待关闭的传送门](images/current-portal-kwin-reopened.png)](images/current-portal-kwin-reopened.png) |

[查看焦点、空白区松手和 Ctrl+W 退出结果](PROGRESS.md#窗口网格降级与切换)。

### 默认 Labwc 网格：选择与取消

**F031 · 仅服务器隔离通过，非实机。** [`63fbe0bc`](https://github.com/jiwangyihao/gxde-aios-v3/commit/63fbe0bcda98a57c7262d2ac730e40ecf16ef609) 在原版 Labwc 0.9.3 的私有无头 Wayland 会话中使用默认焦点策略。Qt 本地拖入事件展开传送门网格，原生窗口状态和键盘输入验证焦点。未连接 GXDE 服务，未做跨应用数据投递或文件保存。

先在 A 输入 `a`。网格中两个窗口同名，左侧是 B，右侧是当前窗口 A。选择或取消后直接键入 `z`，不再点击编辑器。原先最小化的第三个窗口始终保持最小化。

| 按住拖入：只列出 B 和 A | 悬停选择 B：传送门隐藏，B 收到 `z` | 点击「取消窗口选择」：面板保留，A 变为 `az` |
| --- | --- | --- |
| [![展开同名窗口网格](images/R232-labwc-grid.png)](images/R232-labwc-grid.png) | [![选择后 B 显示 z](images/R232-labwc-select.png)](images/R232-labwc-select.png) | [![取消后 A 显示 az](images/R232-labwc-cancel.png)](images/R232-labwc-cancel.png) |

<details>
<summary>默认 Labwc 原图与 SHA-256</summary>

| 原图 | SHA-256 |
| --- | --- |
| [展开网格](images/R232-labwc-grid.png) | `b0a32ebea84f50e0a450f0f7e798fd1df970069f25c6a2d8f90a3ff6138deaec` |
| [选择 B](images/R232-labwc-select.png) | `15ba4c2227e5b0de94c9d6e7e9e2a75d7e0d79f0bba9f94cdd2312d9b9766208` |
| [取消选择](images/R232-labwc-cancel.png) | `85f1e59b0550c993d90f63e5e6a8f9d24eb50f38e0fc5021436af94583c47012` |

</details>

### 外部拖入后直接保存 · Labwc 0.9.3 配套版

服务器隔离 Wayland 会话，非实机。使用配套的 Labwc 0.9.3 与 wlroots 0.19.2 补丁，保留默认焦点设置。原版 FeatherPad 从 Source.txt 拖向 Target.txt；松手后没有点击目标窗口。

| 长按等待 | 松手投递 |
| --- | --- |
| [![按住超过 13 秒，仍在选窗](images/R217-linux-portal-labwc-held.png)](images/R217-linux-portal-labwc-held.png) | [![松手后目标出现文本和未保存星号](images/R217-linux-portal-labwc-after.png)](images/R217-linux-portal-labwc-after.png) |
| [![直接按 Ctrl+S，星号消失](images/R217-linux-portal-labwc-saved.png)](images/R217-linux-portal-labwc-saved.png) | [![关闭重开后文本仍在](images/R217-linux-portal-labwc-reopen.png)](images/R217-linux-portal-labwc-reopen.png) |

<details>
<summary>1900×1080 原图与 SHA-256</summary>

| 原图 | SHA-256 |
| --- | --- |
| [按住超过 13 秒，仍在选窗](images/R217-linux-portal-labwc-held.png) | `0607932811da2acd9264b6cae67978169cbedbb7dccaac4c1227c97b8713898e` |
| [松手后目标出现文本和未保存星号](images/R217-linux-portal-labwc-after.png) | `8208683d15bbf519e03907c437878f9fa276c2a8382ddfdfc1741696aae351f9` |
| [直接按 Ctrl+S，星号消失](images/R217-linux-portal-labwc-saved.png) | `d2e6e0619058d5662fc6dd16d0fd07f74087889ec3d5cb3038a17783e561de5a` |
| [关闭重开后文本仍在](images/R217-linux-portal-labwc-reopen.png) | `25f038998b8fcac8fb5f8a10ef4035aee7e35b6226b17536500fd8c33181bf4b` |

</details>

### 手动传送门拖入时展开网格

**Labwc / Wayland 隔离会话，非实机。** 两个 FeatherPad 窗口使用合成文本。除左上角的修复前对照外，均为 [`83880400`](https://github.com/jiwangyihao/gxde-aios-v3/commit/838804009eaadd54aa8ff208605a24a683a42cb5)。点击查看 1280×720 原图。

| 修复前：按住拖入 | 修复后：拖入前 |
| --- | --- |
| [![修复前：卡片被裁切](images/portal-labwc-baseline-grid.png)](images/portal-labwc-baseline-grid.png) | [![修复后：拖入前](images/portal-labwc-default-before.png)](images/portal-labwc-default-before.png) |

| 修复后：按住拖入，面板增高 | 修复后：悬停在目标卡片上 |
| --- | --- |
| [![按住拖入，网格完整展开](images/portal-labwc-default-grid.png)](images/portal-labwc-default-grid.png) | [![悬停在 Target.txt 卡片上](images/portal-labwc-default-hover.png)](images/portal-labwc-default-hover.png) |

| 默认焦点策略 | 启用 `followMouse` |
| --- | --- |
| [![默认：松手后提示未确认焦点](images/portal-labwc-default-dropped.png)](images/portal-labwc-default-dropped.png) | [![followMouse：松手后目标获焦](images/portal-labwc-follow-mouse-dropped.png)](images/portal-labwc-follow-mouse-dropped.png) |
| [![默认：保存后仍有星号](images/portal-labwc-default-saved.png)](images/portal-labwc-default-saved.png) | [![followMouse：保存后星号消失](images/portal-labwc-follow-mouse-saved.png)](images/portal-labwc-follow-mouse-saved.png) |

上排为在目标编辑器内松手后，下排为按 `Ctrl+S` 后。两组都收到文本，但只有右侧目标文件名旁的星号消失。[焦点事件与保存结果](PROGRESS.md#手动传送门拖入时展开网格)。

<details>
<summary>Labwc 原图与 SHA-256</summary>

| 原图 | SHA-256 |
| --- | --- |
| [修复前：卡片被裁切](images/portal-labwc-baseline-grid.png) | aea3e468f6bfa498fd84d5c9ff56fec3bdcbe2b3bf3dcef96d0bc9cadde83769 |
| [修复后：拖入前](images/portal-labwc-default-before.png) | ab2940776caaefa95ddc4562fe0ae800bcae05225c587fe6f933e6d51c9e6b04 |
| [按住拖入，网格完整展开](images/portal-labwc-default-grid.png) | a1cbfec28c4d18927baa7c44571b2fa7b403e729c31892170a7fd033e81e12bb |
| [悬停在 Target.txt 卡片上](images/portal-labwc-default-hover.png) | 068701758955ac0d049aa2f92af01cb5493c2ef4e2fe554d1c41094c40e9277b |
| [默认：松手后提示未确认焦点](images/portal-labwc-default-dropped.png) | 42078269b111d14e47f62c5878b02ba925e8c899ac8d548b23acb6cba7f7c68f |
| [followMouse：松手后目标获焦](images/portal-labwc-follow-mouse-dropped.png) | 00c4a6e8b34cdebc4bdbcf59b27914ff609767634a14afdd725158ea1d2af7fb |
| [默认：保存后仍有星号](images/portal-labwc-default-saved.png) | 42078269b111d14e47f62c5878b02ba925e8c899ac8d548b23acb6cba7f7c68f |
| [followMouse：保存后星号消失](images/portal-labwc-follow-mouse-saved.png) | c75e9c18cdbbe6a6a077c7e756c7c237d9e39fd85f2529b732c33bbbc0aa122c |

</details>

### 投递后谁收到保存快捷键

**F031 · rina 私有 headless Wayland，非默认桌面。** [`abb0e8d7`](https://github.com/jiwangyihao/gxde-aios-v3/commit/abb0e8d7adb458b670728a66fc6adba273edc245) 的 Portal 未连接 Host，暂存区只读。以下是两个 FeatherPad 窗口之间的真实文本拖放，文本为测试用例生成。点击查看 1280×720 原图。

| gxde-labwc `0.8.3-1+gxde3`：悬停选窗 | 移入目标编辑器松手，`*` 表示尚未保存 |
| --- | --- |
| [![按住文本悬停在 Target.txt 卡片上](images/portal-labwc-gxde3-hover.png)](images/portal-labwc-gxde3-hover.png) | [![松手后目标显示文本，尚未保存](images/portal-labwc-gxde3-drop.png)](images/portal-labwc-gxde3-drop.png) |

松手后不再点击，直接按 `Ctrl+S`。两边都能看到文本，只有右边的 `*` 消失。

| 原版 Labwc：目标未持焦，文件仍为空 | gxde3：目标获焦，保存了 22 字节 |
| --- | --- |
| [![原版：保存后目标仍有星号](images/portal-labwc-stock-saved.png)](images/portal-labwc-stock-saved.png) | [![gxde3：保存后目标星号消失](images/portal-labwc-gxde3-saved.png)](images/portal-labwc-gxde3-saved.png) |

| gxde3：等待超时，迟到的完成事件未抢焦 | gxde3：取消选窗，已投递的文本没有撤回 |
| --- | --- |
| [![gxde3：超时后目标有文本，未获焦](images/portal-labwc-gxde3-expired.png)](images/portal-labwc-gxde3-expired.png) | [![gxde3：取消后目标仍有文本](images/portal-labwc-gxde3-cancel.png)](images/portal-labwc-gxde3-cancel.png) |

[焦点事件、文件结果与旧版风险](PROGRESS.md#投递后谁收到保存快捷键)

<details>
<summary>投递对照原图与 SHA-256</summary>

| 原图 | SHA-256 |
| --- | --- |
| [按住文本悬停在 Target.txt 卡片上](images/portal-labwc-gxde3-hover.png) | 832941cfa3774a4ef52a35106148fc39d77302744e7bc7edc6e069cd9e5f34fc |
| [松手后目标显示文本，尚未保存](images/portal-labwc-gxde3-drop.png) | c18d04782568a630bb8f77d9ac5a11c55079b763d4dfe9ba215eb25ef57e3c2e |
| [原版：保存后目标仍有星号](images/portal-labwc-stock-saved.png) | 292bdcdc4f71d0a376528bdebf8434e834119fe4dde08252f363febd14ba5e7f |
| [gxde3：保存后目标星号消失](images/portal-labwc-gxde3-saved.png) | 07ca0540271804035cc82edbd6e4f61e77049d5c23cf0cd1779b31fe025804f0 |
| [gxde3：超时后目标有文本，未获焦](images/portal-labwc-gxde3-expired.png) | 36b09da70226f49a43a448d73545c093be6c84297c51f1916027ac733ed8bffa |
| [gxde3：取消后目标仍有文本](images/portal-labwc-gxde3-cancel.png) | 661211ff5373da202be7efe88f9537341b7b69a86a3a5b6c26d6a605496fbbc0 |

</details>

### 离线媒体新同包候选

以下 **15 张原窗**来自 Debian 13 的独立私有 X11 会话，以普通用户实际安装并运行桌面包；不是 GXDE OS 实机验收、日用桌面取景或 Qt 离屏图。WAV 与 MP4 转写预览逐字节相同，16 次窗口取景共用 15 个公开 PNG。

受测源码为 [`a61c5e98`][mediajoin-source]，同包候选版本 `0.1.0+r129.mediajoin1`；桌面包 SHA-256 为 `93fb07e7719ea2e3538c6c395783d4e02f545d88245ef9e99a4faf825414e675`，六场均运行同一安装态程序（ELF SHA-256 `6d0d3a4f497930c2fc523462a4279b6370ecbd2a0b836d6cd9729128da9c766c`）。**此候选不是公开 Linux `0.1.0-r2`（`c6029449`）**；r2 的纯色背景移除、居中人声提取和下载入口不随本组图库更新而改变。

每张均逐张目审后直接复制窗口原件，未另行裁剪、缩放、遮盖、拼接或修图。只含自有应用和生成的熊形图片、语音、混音及合成文本；`Private control.` 是测具写入的固定夹具，不是私人文字。屏幕取景不作为原始 alpha、毛玻璃或精细抠图的证明。

#### 去背景

| 去背景：单选原图，菜单可用 | 去背景：逐文件确认 |
| --- | --- |
| [![去背景：单选原图，菜单可用](images/mediajoin-background-menu.png)](images/mediajoin-background-menu.png) | [![去背景：逐文件确认](images/mediajoin-background-confirm.png)](images/mediajoin-background-confirm.png) |

| 去背景：透明 PNG 已另存 | 去背景：缺模型，入口隐藏 |
| --- | --- |
| [![去背景：透明 PNG 已另存](images/mediajoin-background-result.png)](images/mediajoin-background-result.png) | [![去背景：缺模型，入口隐藏](images/mediajoin-background-missing.png)](images/mediajoin-background-missing.png) |

新菜单与确认框均为“去除背景”，说明使用本机离线模型识别主体，不再是旧版“仅移除边缘相连纯色”。结果窗保留原图、另增透明 PNG；原输出仍有少量彩色边缘残留和小碎片，不称为精细光学抠图。缺模型图只证明入口隐藏、预览和复制等仍在，画面中没有缺模型报错文案。

#### 人声分离与字节超限

| 人声分离：WAV 菜单 | 人声分离：Demucs 逐文件确认 |
| --- | --- |
| [![人声分离：WAV 菜单](images/mediajoin-vocals-menu.png)](images/mediajoin-vocals-menu.png) | [![人声分离：Demucs 逐文件确认](images/mediajoin-vocals-confirm.png)](images/mediajoin-vocals-confirm.png) |

| 人声分离：WAV 已另存 | 人声分离：字节超限 |
| --- | --- |
| [![人声分离：WAV 已另存](images/mediajoin-vocals-result.png)](images/mediajoin-vocals-result.png) | [![人声分离：字节超限](images/mediajoin-vocals-byte-limit.png)](images/mediajoin-vocals-byte-limit.png) |

确认框明确列出离线 Demucs、单声道或立体声 WAV、最长 120 秒及残留或失真风险；结果窗另存 `music-mix-vocals.wav` 并保留原混音。结果文件在画面中仍标为尚待服务读取验证，不据此宣称已完成音频属性读取或主观听音。超限帧只覆盖 **8,388,652 > 8,388,608 字节**：不显示“提取人声”，其他动作保留，不等于已拍到时长超限。

#### 同包音视频转写

| 音频：转写与人声入口并存 | 视频：仅提供本地转写 |
| --- | --- |
| [![音频：转写与人声入口并存](images/mediajoin-audio-menu.png)](images/mediajoin-audio-menu.png) | [![视频：仅提供本地转写](images/mediajoin-video-menu.png)](images/mediajoin-video-menu.png) |

| 音频：逐文件转写确认 | 视频：逐文件转写确认 |
| --- | --- |
| [![音频：逐文件转写确认](images/mediajoin-audio-confirm.png)](images/mediajoin-audio-confirm.png) | [![视频：逐文件转写确认](images/mediajoin-video-confirm.png)](images/mediajoin-video-confirm.png) |

| 音频：转写文本已保存 | 视频：转写文本已保存 |
| --- | --- |
| [![音频：转写文本已保存](images/mediajoin-audio-result.png)](images/mediajoin-audio-result.png) | [![视频：转写文本已保存](images/mediajoin-video-result.png)](images/mediajoin-video-result.png) |

[![音视频：本地转写预览](images/mediajoin-transcript-preview.png)](images/mediajoin-transcript-preview.png)

音频菜单同时提供转写与人声分离，视频菜单只提供转写。两种输入均先逐文件确认，再预览合成句；点击“保存到暂存区”后新增文本，原文件仍在。音视频共用上面的同像素预览原件，不重复计图。菜单帧原有的“收起操作”悬浮提示保留，未遮住被核对的媒体动作；列表中的长结果文字有省略，全文以预览窗为准。

#### 原尺寸、版本与摘要

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [去背景：单选原图，菜单可用](images/mediajoin-background-menu.png) | [`a61c5e98`][mediajoin-source] | 420×570 | `bb4ffeb2cd0e1ee0c695a71190d5565a1c79fc921cf969d628e17bded8c3e218` |
| [去背景：逐文件确认](images/mediajoin-background-confirm.png) | [`a61c5e98`][mediajoin-source] | 404×183 | `a580d94e1ace6f8eec7cd2133005a9a6d427b04321a38e52992898405bc9ae2a` |
| [去背景：透明 PNG 已另存](images/mediajoin-background-result.png) | [`a61c5e98`][mediajoin-source] | 420×687 | `64f07867d10c214e5c5719daae8426ec8edf636594f87eb712439f68e35822ae` |
| [去背景：缺模型，入口隐藏](images/mediajoin-background-missing.png) | [`a61c5e98`][mediajoin-source] | 420×582 | `32053d5cde4b82ac5c8695ece3d523b2f66029ad8f68ab67a4364f1257da3f21` |
| [人声分离：WAV 菜单](images/mediajoin-vocals-menu.png) | [`a61c5e98`][mediajoin-source] | 420×508 | `4764666ca39f20c70c641b2e42367a468e0dbb1c250f3ed00d95454bfcfae59d` |
| [人声分离：Demucs 逐文件确认](images/mediajoin-vocals-confirm.png) | [`a61c5e98`][mediajoin-source] | 404×183 | `8fefcda70128e51192e3192edd96a023bde4c60f35c1412361fed1038a8160e8` |
| [人声分离：WAV 已另存](images/mediajoin-vocals-result.png) | [`a61c5e98`][mediajoin-source] | 420×637 | `435c6ac1965d5fd0b08f8f4ba619c472d730771a35b97fd4f110322e3fbcc1a1` |
| [人声分离：字节超限](images/mediajoin-vocals-byte-limit.png) | [`a61c5e98`][mediajoin-source] | 420×550 | `9c761fab5bbee28fbb7ca391c06b5cca7be44963d9c90536a95317ca7c49d0b1` |
| [音频：转写与人声入口并存](images/mediajoin-audio-menu.png) | [`a61c5e98`][mediajoin-source] | 420×508 | `2b0b6fb6fada8f7f941972de3527f9a14627964c3b8acabe2ae356aef4fee1ae` |
| [音频：逐文件转写确认](images/mediajoin-audio-confirm.png) | [`a61c5e98`][mediajoin-source] | 404×165 | `aae9315794fa6f5147149a666df38e8594f288e1ca5df54cd8da8f3577554479` |
| [音视频：本地转写预览](images/mediajoin-transcript-preview.png) | [`a61c5e98`][mediajoin-source] | 404×162 | `d7eef2e7e8ce80b001884d1cd015e80fb40aa4220bfb5cd1f2a67a4979212cfc` |
| [音频：转写文本已保存](images/mediajoin-audio-result.png) | [`a61c5e98`][mediajoin-source] | 420×637 | `61b0eccedc6c464613ee08f23ca568bec7250d71efed8a0d654c895bfb3015cc` |
| [视频：仅提供本地转写](images/mediajoin-video-menu.png) | [`a61c5e98`][mediajoin-source] | 420×508 | `634e8fa13bbb6e8855aa7e3396271ebc805899865a6bfeb3689ef580b10bfbdf` |
| [视频：逐文件转写确认](images/mediajoin-video-confirm.png) | [`a61c5e98`][mediajoin-source] | 404×165 | `abdf564b75f6c35ec1e92adbaa44354a08099556b2fa984131673e85b868d0bd` |
| [视频：转写文本已保存](images/mediajoin-video-result.png) | [`a61c5e98`][mediajoin-source] | 420×637 | `ad286eb8a6da6e332c4f0518c0dcd38f94c8a3aee3bb5f54dc32d49b76a2f3d3` |

本组只覆盖上述可见状态。**尚无新同包同态 UI 图**：人声模型缺失、损坏或不兼容的错误提示；去背景推理时模型或依赖不可用、未识别主体的提示；WAV 格式错误；去背景大小/尺寸/像素和人声时长超限。消费者退出码和数值质量检查不替代这些缺图。确认取消、音频运行中取消和零自动发题依据实装记录，静态帧本身不证明动作完成。[安装态六场与旧版实机范围](PROGRESS.md#本地媒体与自动化任务)。

[mediajoin-source]: https://github.com/jiwangyihao/gxde-aios-v3/commit/a61c5e983db0befe0ff2449136c548859eb0110f

### 传送门其他状态


| 键盘上移：固定的 Bravo 到首位 | 继续重排并重开：Bravo 在末位，仍保持固定 |
| --- | --- |
| [![固定项上移到首位](images/current-portal-order-pinned-to-head.png)](images/current-portal-order-pinned-to-head.png) | [![重开后顺序为 Charlie、Alpha、Bravo](images/current-portal-order-reopened.png)](images/current-portal-order-reopened.png) |

[查看重排步骤、首尾边界和原文核对结果](PROGRESS.md#暂存区键盘重排)。

| 无窗口管理器：面板可能被遮挡 | KWin：可置顶，不显示警告 |
| --- | --- |
| [![置顶与窗口切换提示分开显示](images/current-portal-above-warning.png)](images/current-portal-above-warning.png) | [![支持置顶的手动传送门](images/current-portal-above-kwin.png)](images/current-portal-above-kwin.png) |

[![退出全屏后，传送门保持固定](images/current-portal-fullscreen-restored.png)](images/current-portal-fullscreen-restored.png)

[查看默认和手调位置的恢复对照](PROGRESS.md#全屏后恢复传送门位置)。

| 复制链接名称：显示文件名，保留原网址 | 复制图片原件：只勾选图片 |
| --- | --- |
| [![链接名称与原网址](images/current-portal-link-name.png)](images/current-portal-link-name.png) | [![图片已保存原件](images/current-portal-image-original.png)](images/current-portal-image-original.png) |

| 从条目右侧拖出文本 | 松手前的两行预览 |
| --- | --- |
| [![拖拽前的传送门](images/current-portal-text-drag-source.png)](images/current-portal-text-drag-source.png) | [![跟随指针的预览窗](images/current-portal-text-drag-preview.png)](images/current-portal-text-drag-preview.png) |

[查看预览移动轨迹和独立窗口收件结果](PROGRESS.md#文本拖拽预览与收件)。

[![传送门批量菜单：按钮提示已收起，首项完整可见](images/current-portal-batch.png)](images/current-portal-batch.png)

[![文本内容工厂：已勾选，尚未展开更多动作](images/current-factory-plain-text-selected.png)](images/current-factory-plain-text-selected.png)

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [原生跃迁：选中接收窗口](images/current-portal-native-selection.png) | [`c67b5897`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c67b5897484d4a6d63983796bd9aa89520d2e9b6) | 1280×720 | `f329fbac2760a784bbca46c4d4ba739068af2191a447dae17f74ff3f6f9258e9` |
| [语音输入：本地转写后尚未发送](images/current-voice-transcribed-draft.png) | [`79e1739f`](https://github.com/jiwangyihao/gxde-aios-v3/commit/79e1739fa76f908ca48a03e510a4378ea7113ba8) | 1440×960 | `1845850255fa7b15def3118343d60d9076746fecda49f84cdb448510730689cc` |
| [手动打开传送门：零项](images/current-portal-empty.png) | [`f17c6042`](https://github.com/jiwangyihao/gxde-aios-v3/commit/f17c60422aefcf31df21b247e5d7cedf3e22b7ce) | 420×184 | `f575f54ece57c811afb91e4dfd16b37ad514ffc2628977e91c39b1109b8a2942` |
| [拖动中：网格列出拖源和目标](images/current-portal-kwin-grid.png) | [`f17c6042`](https://github.com/jiwangyihao/gxde-aios-v3/commit/f17c60422aefcf31df21b247e5d7cedf3e22b7ce) | 584×480 | `560e417e03aecb4d7d4e9b41f94ce002f9b65ae6d6e89318243a11ebb13babba` |
| [按 Esc 取消：网格收起](images/current-portal-kwin-cancel.png) | [`f17c6042`](https://github.com/jiwangyihao/gxde-aios-v3/commit/f17c60422aefcf31df21b247e5d7cedf3e22b7ce) | 584×480 | `ec412246a909c1fd8165d5086be13bfc6ca4813b56fadb9b4a4f6bf3bfb2dd25` |
| [选中目标后重新打开：暂存仍为零项](images/current-portal-kwin-reopened.png) | [`f17c6042`](https://github.com/jiwangyihao/gxde-aios-v3/commit/f17c60422aefcf31df21b247e5d7cedf3e22b7ce) | 584×480 | `bdfe7853fd0a499ebaad618d107e8a2f7a44548a04853eac75451513ee9a51c4` |
| [手动打开：无法保证置顶](images/current-portal-above-warning.png) | [`babf5a2e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/babf5a2e2c9bf99fe924c85078e6ed5339656cb5) | 420×184 | `94cf1c4ccb924d9e441abea2248ef79b725a82b0ec2285cf286c892a8b817625` |
| [手动打开：KWin 支持置顶](images/current-portal-above-kwin.png) | [`babf5a2e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/babf5a2e2c9bf99fe924c85078e6ed5339656cb5) | 420×184 | `5ab2a493fa0099896bac1cc4f0738dedeb86226250b33a9eec9e18f9655894ed` |
| [退出全屏后恢复的固定传送门](images/current-portal-fullscreen-restored.png) | [`89469232`](https://github.com/jiwangyihao/gxde-aios-v3/commit/89469232f6221b20bcf07a2ee74a42795b2b6d48) | 420×184 | `ac186028da868416e203954bb6d0868a35d83a3ee403e6909dd3131c0cd034b8` |
| [固定项上移到首位](images/current-portal-order-pinned-to-head.png) | [`89469232`](https://github.com/jiwangyihao/gxde-aios-v3/commit/89469232f6221b20bcf07a2ee74a42795b2b6d48) | 940×940 | `55503dceed8aa70d266d714d73abdf331b6e8fb77fedc002b2c50f368ace2f11` |
| [重开后保留顺序和固定状态](images/current-portal-order-reopened.png) | [`89469232`](https://github.com/jiwangyihao/gxde-aios-v3/commit/89469232f6221b20bcf07a2ee74a42795b2b6d48) | 940×940 | `8b55672a41a51b3d8264af0d2890255069c894f013377eab3d002dfc9238399b` |
| [历史版 · 拖入 PNG：未勾选，指针仍在窗内](images/current-portal-png-entered.png) | [`0e01980a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0e01980acfc554ac5af72d0f52b62235b0770526) | 420×260 | `9013add04aa7309bbbe46676154ca57cd64ef1daee97f674ff8aac58235c1e0d` |
| [历史版 · 同一 PNG：指针移出后的紧凑窗](images/current-portal-png-idle.png) | [`0e01980a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0e01980acfc554ac5af72d0f52b62235b0770526) | 320×116 | `6e532bfa0267f87bcb7e6053ee127189eec65e888bacc8c732d545571347cc13` |
| [批量菜单：两项中勾选一项，指针停在按钮上](images/current-portal-batch.png) | [`a1984098`](https://github.com/jiwangyihao/gxde-aios-v3/commit/a19840981b9abb95d926d324908aec7906f7a995) | 420×482 | `c4b151152ac8a510c9b32661589f2efaa4d49bd8acefab1e2b7863a3be522ce4` |
| [文本拖拽：悬停条目右侧拖柄](images/current-portal-text-drag-source.png) | [`61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be) | 420×389 | `bd428878e5f590f4cc8cd158fedd3e284ee9db091ab031672746c422cf8480ac` |
| [文本拖拽：松手前预览](images/current-portal-text-drag-preview.png) | [`61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be) | 146×60 | `5af34460fde29178d48bf96d05b02392854c8df9bf4e19faa5ce833f3c8ea585` |
| [复制链接名称：Blue Notes.pdf](images/current-portal-link-name.png) | [`9a76c281`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9a76c2813569c98c20234c54c93acbf59a57a4d9) | 1400×910 | `f9db7c35b5b84cdc7fe687bec7a4789efb5b60da8c7e8b4471b965d345bf8241` |
| [复制图片原件：已保存原件](images/current-portal-image-original.png) | [`9a76c281`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9a76c2813569c98c20234c54c93acbf59a57a4d9) | 1400×910 | `99e5d3226f85722bcde3d3ff857cf81850f312de36505bde734ae3f386690fd9` |
| [文本内容工厂：已勾选，尚未提取](images/current-factory-plain-text-selected.png) | [`44ceba8c`](https://github.com/jiwangyihao/gxde-aios-v3/commit/44ceba8c8014e8c730adc21d1b80741f05fdd990) | 420×389 | `828ff26ade9a92e11ed3e839c75ee3a77874885d190fc6c8496b4f2df6ed7abf` |
| [添加文本或链接：三行草稿未保存](images/current-dialog-add-text.png) | [`0e01980a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0e01980acfc554ac5af72d0f52b62235b0770526) | 436×228 | `d2f204486245a14595abdf69d75d35f67e88d68c398c69921001088f2bb0e136` |
| [提取链接与邮箱：两条示例链接](images/current-factory-extracted-links.png) | [`0e01980a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0e01980acfc554ac5af72d0f52b62235b0770526) | 436×202 | `eb81e15209e31f53a39b4fed967de33eb268484fd0aa9f8d090d09118e9dbda2` |
| [本地朗读预览：默认、未播放](images/current-factory-speech-default.png) | [`0e01980a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0e01980acfc554ac5af72d0f52b62235b0770526) | 436×412 | `e9b7c7661d4153945181f6025ff23fea8ecb0bfbd00dc7069fc14026d964e8a1` |
| [本地朗读预览：文本选中、未播放](images/current-factory-speech-selected.png) | [`0e01980a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0e01980acfc554ac5af72d0f52b62235b0770526) | 436×412 | `3a739e22187ed796bc7d1a8423fec05c247f0706ae91e9e908e9e3449da4044b` |
| [音频详情：0.375 秒、576.0 kbit/s](images/current-dialog-audio-details.png) | [`0e01980a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0e01980acfc554ac5af72d0f52b62235b0770526) | 428×254 | `87a9e6477cca86ee9e6a0b71d51c699afda56392e9bdb74d29700981b6c6f848` |
| [分词：零选](images/visual-001-words-default.png) | [`1b26f962`](https://github.com/jiwangyihao/gxde-aios-v3/commit/1b26f962c291f6851f05b5e9d2e7fcd335e290c4) | 592×452 | `dbdea842d10ad53b78f9828df4d83841c7c1a285d12a78a351d9af9593914eb4` |
| [分词：跨行选中四词](images/visual-001-words-selected.png) | [`1b26f962`](https://github.com/jiwangyihao/gxde-aios-v3/commit/1b26f962c291f6851f05b5e9d2e7fcd335e290c4) | 592×452 | `fb21eea5999fdf57f05e12a8d5d6d1e5fa6035e5fffd3b78250c14cb9c15934a` |
| [包装地址：选中 demo.txt，显示「查看地址」与「复制地址」](images/visual-005-actions.png) | [`9a76c281`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9a76c2813569c98c20234c54c93acbf59a57a4d9) | 420×389 | `5c98b8d5cec482a46c0d6349d37c36397969429f8e8524dda119f58419c7072c` |
| [真实地址：完整正文、确定及复制](images/visual-005-address.png) | [`1b26f962`](https://github.com/jiwangyihao/gxde-aios-v3/commit/1b26f962c291f6851f05b5e9d2e7fcd335e290c4) | 384×164 | `da68697dcd9dd4568d84040f1ab5070ef308b6d88217943295e64942fd02fafd` |

「更多」展开后，现在会显示 OCR、语音与翻译服务是否可用。旧的未勾选 PNG 展开图没有这行说明，已撤下；须按同一拖入、未勾选、展开状态补拍。上面的已勾选文本图没有展开「更多」，朗读预览图也不证明实际播放。

## 原生网格跨屏

在 GXDE OS 实机的两个嵌套 Wayland 输出中，先在主屏打开系统网格，再按住原拖动移向副屏。绿色接收窗在网格中居中，松手后回到原位。四帧来自同一场次的独立测试窗口，不是两台物理显示器。需要安装[带跨屏补丁的合成器](PROGRESS.md#跨屏拖放账号撤销和文件恢复)。

| 1× 主屏先打开网格 | 2× 副屏的原始接收窗 |
| --- | --- |
| [![1× 主屏先打开网格](images/portal-cross-primary-open.png)](images/portal-cross-primary-open.png) | [![2× 副屏的原始接收窗](images/portal-cross-secondary-before.png)](images/portal-cross-secondary-before.png) |

| 同次拖动，2× 副屏选中缩略图 | 松手后网格关闭，指针在原窗外 |
| --- | --- |
| [![同次拖动，2× 副屏选中缩略图](images/portal-cross-secondary-selected.png)](images/portal-cross-secondary-selected.png) | [![松手后网格关闭，指针在原窗外](images/portal-cross-secondary-released.png)](images/portal-cross-secondary-released.png) |

| 原尺寸图片与状态 | 受测补丁 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [1× 主屏先打开网格](images/portal-cross-primary-open.png) | [`bf594e3a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/bf594e3ae8a42cb8b07f65843a4745227bf2741c) | 1280×720 | `64c6f8fd065fccb93421c109f866b1e45858927a9e1362aa82a179e2733b6f93` |
| [2× 副屏的原始接收窗](images/portal-cross-secondary-before.png) | [`bf594e3a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/bf594e3ae8a42cb8b07f65843a4745227bf2741c) | 1280×720 | `469b169beaadad5a68736f51fe6bdfba8b5eaa1d4c955f00c409da55afd1ab8a` |
| [同次拖动，2× 副屏选中缩略图](images/portal-cross-secondary-selected.png) | [`bf594e3a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/bf594e3ae8a42cb8b07f65843a4745227bf2741c) | 1280×720 | `46701c3f63bf4f246a96cf7d788f22889ef44dfc8648804646f7e5900abc47ae` |
| [松手后网格关闭，指针在原窗外](images/portal-cross-secondary-released.png) | [`bf594e3a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/bf594e3ae8a42cb8b07f65843a4745227bf2741c) | 1280×720 | `f5c97f5e34f0bafb6b3008e104b86daaa04a23352c77778eff86bd0ef80eeba3` |

## Windows 本地限窗同意窗

受测提交为 [`eeefed88`](https://github.com/jiwangyihao/gxde-aios-v3/commit/eeefed8851e895d0369a176690940aca7e4df19d)。GXDE 本地限窗同意层保护 DSH 官方 Windows 后端 `cua-driver-native`（适配器 `0.2.2-rc.1`、SDK `0.28.0`），不是替换官方后端。本批只在独立私有 Win32 桌面运行自有合成目标 `R130 WinConsent - OWNED SYNTHETIC WINDOW`，**未切换至该私有桌面、未改变系统权限、未派发输入，默认拒绝**；不据此扩大已发布完整桌面包的能力范围。

[![Windows 本地限窗同意窗：默认拒绝，自有合成目标](images/windows-local-window-consent-default-deny.png)](images/windows-local-window-consent-default-deny.png)

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [本地限窗请求：只读、1000 ms、默认拒绝](images/windows-local-window-consent-default-deny.png) | [`eeefed88`](https://github.com/jiwangyihao/gxde-aios-v3/commit/eeefed8851e895d0369a176690940aca7e4df19d) | 666×289 | `c9ff4228d9d76d44631a293a66b2350d8a8ac700ad2b5ad801df6746a69385a1` |

原图为自有 HWND 的 `PrintWindow` 取景，直接复制 `owned-safety.png`，完整保留窗口边界与黑色窗外区域，未裁剪、缩放、遮盖、拼接或修图。逐图目检仅见自有程序标题、合成目标名及临时 PID/HWND，没有私人桌面、账号、路径、凭据或私人正文；PNG 不含文本类元数据。

`result.json` 与 `device-run-final.log` 只支持未回答请求返回 `revoked`、目标窗口销毁重建后返回 `destroyed` 的拒绝路径。画面中的 Allow、Deny / Revoke、EMERGENCY STOP 仅证明控件可见；**未观察到本人授权、授权后的读取与租约到期、在途主动撤销或物理急停**，不以会话结束或杀进程代替急停证明，不新增功能实机通过。

同批的 `owned-before.png`、`owned-after.png` 均已目检：两张都是输入区空白的自有合成测具，不是产品图，未入公开图片目录，也不计入图库。

## Windows 非输入桌面

在 Windows 11 的独立非输入桌面运行正式图形组件，经 `--daemon` 和 `--portal` 打开传送门。未切换输入桌面，未发送输入。窗口未展示目标卡片，暂存区只读。这是拒绝路径，不是正向选窗、激活或投递证明。[受测文件与环境](R126-N07Win.json)。

[![非输入桌面上的只读暂存区](images/r126-n07win-inactive-guard.png)](images/r126-n07win-inactive-guard.png)

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [未开放选窗](images/r126-n07win-inactive-guard.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 735×322 | `e3e0e8efa8fa005a8c883c163c2ace1c21d4da9e4ab33a2f56a2706f33587145` |

## Windows x64 传送门

在独立的非活动 Win32 桌面上，窗口跃迁不可用且不枚举其他桌面窗口标题。以下三张来自完整便携桌面 0.1.0（[`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9)）同一解压包：空态、保存一次合成文本和冷开读回。

| 保存前：暂存区占满面板 | 冷开后：仍是原来的一项 |
| --- | --- |
| [![未显示跃迁栏的空暂存区](images/windows-portal-availability.png)](images/windows-portal-availability.png) | [![冷开后的原条目](images/windows-portal-cold-restart.png)](images/windows-portal-cold-restart.png) |

[![单次保存后的条目和内容工厂](images/windows-portal-saved.png)](images/windows-portal-saved.png)

[查看窗口操作、退出方式和原生网格的验收范围](PROGRESS.md#windows-传送门与窗口跃迁)。

| 原尺寸图片与状态 | 客户端版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [独立非活动桌面，跃迁入口隐藏、暂存区为空（0 项）](images/windows-portal-availability.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 735×322 | `3393e550337a88770096f91afdd5e3d68899ce2a18ce2c81dfbb1adbc1a1006c` |
| [独立桌面保存一次合成文本后（1 项：Delivery note 718）](images/windows-portal-saved.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 560×245 | `f627a76913253bcaff679b1e99ec7a7263d8cc25f9d956cad94f397d9937468a` |
| [独立桌面冷开读回原条目（1 项：Delivery note 718）](images/windows-portal-cold-restart.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 560×203 | `46d0cd737ec4adcc38128c5457d7566a2e27b862047fa320b3c96a076464342b` |

## Windows x64 完整桌面（0.1.0）

Windows x64 完整便携版 `0.1.0`（[`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9)，175% 缩放、168 DPI），含聊天、传送门、待办、随包 Node/DSH 宿主与 GXTK7/Bernese。前台浅色和深色主聊天窗在 12 DIP 下开启毛玻璃后，侧栏随受控底板反转跟色；关闭材质或切到后台均回退不透明。合成回环收发、冷开读回和待办保存/冷读均来自同一解压包。[下载、校验和运行](PROGRESS.md#windows-x64-完整桌面-010)。

| 前台 12 DIP 浅色，开启毛玻璃（原色底板） | 前台 12 DIP 浅色，开启毛玻璃（反转底板） |
| --- | --- |
| [![前台 12 DIP 浅色，开启毛玻璃（原色底板）](images/windows-desktop-chat-light-glass-before.png)](images/windows-desktop-chat-light-glass-before.png) | [![前台 12 DIP 浅色，开启毛玻璃（反转底板）](images/windows-desktop-chat-light-glass-after.png)](images/windows-desktop-chat-light-glass-after.png) |

| 前台 12 DIP 深色，开启毛玻璃（原色底板） | 前台 12 DIP 深色，开启毛玻璃（反转底板） |
| --- | --- |
| [![前台 12 DIP 深色，开启毛玻璃（原色底板）](images/windows-desktop-chat-dark-glass-before.png)](images/windows-desktop-chat-dark-glass-before.png) | [![前台 12 DIP 深色，开启毛玻璃（反转底板）](images/windows-desktop-chat-dark-glass-after.png)](images/windows-desktop-chat-dark-glass-after.png) |

| 前台 12 DIP 浅色，关闭系统背景材质（原色底板） | 后台失焦 12 DIP 浅色不透明回退（原色底板） |
| --- | --- |
| [![前台 12 DIP 浅色，关闭系统背景材质（原色底板）](images/windows-desktop-chat-light-off-before.png)](images/windows-desktop-chat-light-off-before.png) | [![后台失焦 12 DIP 浅色不透明回退（原色底板）](images/windows-desktop-chat-light-unfocused-before.png)](images/windows-desktop-chat-light-unfocused-before.png) |

| 前台合成回环发题与 SSE 助手回复（原色底板） | 冷启动重开读回原会话与回复（零回环调用） |
| --- | --- |
| [![前台合成回环发题与 SSE 助手回复（原色底板）](images/windows-desktop-chat-loopback-reply.png)](images/windows-desktop-chat-loopback-reply.png) | [![冷启动重开读回原会话与回复（零回环调用）](images/windows-desktop-chat-cold-readback.png)](images/windows-desktop-chat-cold-readback.png) |

| 置顶待办空态（受控底板） | 前台新建共享待办并保存（Check parcel 718） |
| --- | --- |
| [![置顶待办空态（受控底板）](images/windows-desktop-todo-initial.png)](images/windows-desktop-todo-initial.png) | [![前台新建共享待办并保存（Check parcel 718）](images/windows-desktop-todo-saved.png)](images/windows-desktop-todo-saved.png) |

| 冷启动重开读回共享待办（Check parcel 718） | 应用外观设置弹窗（受控底板） |
| --- | --- |
| [![冷启动重开读回共享待办（Check parcel 718）](images/windows-desktop-todo-cold-readback.png)](images/windows-desktop-todo-cold-readback.png) | [![应用外观设置弹窗（受控底板）](images/windows-desktop-chat-appearance-dialog.png)](images/windows-desktop-chat-appearance-dialog.png) |

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [前台 12 DIP 浅色，开启毛玻璃（原色底板）](images/windows-desktop-chat-light-glass-before.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `9b31a375df4f9bea63003d374b0c4989fbc3cbec1bb665e9fd82017a1707ef96` |
| [前台 12 DIP 浅色，开启毛玻璃（反转底板）](images/windows-desktop-chat-light-glass-after.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `ce3788d34bd0d51c1d01036cac69f60f6da994e783fff69897650ea06c50bbcf` |
| [后台失焦 12 DIP 浅色不透明回退（原色底板）](images/windows-desktop-chat-light-unfocused-before.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `d2735a40718e7ac1010da9f962765f2c0704759a28cfb7238d6f125ae0a47fbd` |
| [后台失焦 12 DIP 浅色不透明回退（反转底板）](images/windows-desktop-chat-light-unfocused-after.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `fabe1bbb5d855645e530f650bee974312301e8cc0b174dc3a3381f5e66ffeb9b` |
| [应用外观设置弹窗（受控底板）](images/windows-desktop-chat-appearance-dialog.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 790×825 | `1748883162229ae068f04358a383b2daa0096bdc5bd3308823cca95ecd81ac58` |
| [前台 12 DIP 浅色，关闭系统背景材质（原色底板）](images/windows-desktop-chat-light-off-before.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `e5ff7ddc5c86089388b68213b698f19ec462e9ddf547405eecd7b3c5c265bf9d` |
| [前台 12 DIP 浅色，关闭系统背景材质（反转底板）](images/windows-desktop-chat-light-off-after.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `6e6fb117da9227cacda9cc4fd03814b5e81c2ccb3fb8879ec5c0392ddadae1bd` |
| [前台 12 DIP 深色，开启毛玻璃（原色底板）](images/windows-desktop-chat-dark-glass-before.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `648fc096f6bd751382c8e36b0b8bde7726473840d63b65f0a45ae64508b8bcab` |
| [前台 12 DIP 深色，开启毛玻璃（反转底板）](images/windows-desktop-chat-dark-glass-after.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `99b3dae513a3078214bc115c87f0969707e4759f97d73b0466d1b39e58fc0067` |
| [后台失焦 12 DIP 深色不透明回退（原色底板）](images/windows-desktop-chat-dark-unfocused-before.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `ca52d281b4cc137120c1305dff251f8aff27de5367b62ee7ff3c69e3712e81fb` |
| [后台失焦 12 DIP 深色不透明回退（反转底板）](images/windows-desktop-chat-dark-unfocused-after.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `80ba487b23e2fc2eb67fb785dbc9fdb86f6e283f47ac72c6f1ba5a270ca906b3` |
| [前台合成回环发题与 SSE 助手回复（原色底板）](images/windows-desktop-chat-loopback-reply.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `2d128ba7c8f833a965f8503077539fcfda113ccf05cc410de9f4397839c511ed` |
| [前台合成回环发题与 SSE 助手回复（反转底板）](images/windows-desktop-chat-loopback-reply-alt.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `b4357b71dc88628f8a70f2e79e8be3d939815fdde71bfa49c0ab262ee2cfafa9` |
| [冷启动重开读回原会话与回复（零回环调用）](images/windows-desktop-chat-cold-readback.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 2085×1385 | `7fa4f89b1d234650f9b18cbcd0453c1db06eaf470c999c421b79914194c149c4` |
| [置顶待办空态（受控底板）](images/windows-desktop-todo-initial.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 580×258 | `ccc7431fe07a22dc53f984b496de9fa7067c9a45bf43d9cf3787449b247cc57b` |
| [前台新建共享待办并保存（Check parcel 718）](images/windows-desktop-todo-saved.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 580×258 | `54566f186e430ab86342e8e6ab8e59072d374ed3252179bbd277ae453ca56a06` |
| [冷启动重开读回共享待办（Check parcel 718）](images/windows-desktop-todo-cold-readback.png) | [`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) | 580×258 | `2c6ea6bf9d91186d01f0615bc95ddcef1e3904603766f5bd1ff4b3834fa7ba3c` |

## Windows x64 桌面集成通知说明

R134 的 Windows x64 完整版和精简版（[`e810edbd`](https://github.com/jiwangyihao/gxde-aios-v3/commit/e810edbdfd347e8855810f0a04d209f4c80f9841)）首次打开「设置 → 桌面集成」时，均显示：**「此版本不支持系统通知。你仍可在聊天中查看和处理审批请求。」** [受测安装包与首开记录](PROGRESS.md#windows-完整版与精简版的通知说明) · [Linux 双构建对照](#后台审批与窗口跃迁通知) · [macOS 完整版](#macos-arm64-桌面集成通知说明)。

| 完整版 · 首次打开「桌面集成」 | 精简版 · 首次打开「桌面集成」 |
| --- | --- |
| [![Windows x64 完整版首次打开桌面集成：不支持系统通知，仍可在聊天中处理审批请求](images/R134-notice-windows-x64-full-zh_CN-desktop-integration-first.png)](images/R134-notice-windows-x64-full-zh_CN-desktop-integration-first.png) | [![Windows x64 精简版首次打开桌面集成：不支持系统通知，仍可在聊天中处理审批请求](images/R134-notice-windows-x64-slim-zh_CN-desktop-integration-first.png)](images/R134-notice-windows-x64-slim-zh_CN-desktop-integration-first.png) |

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [完整版（full）· 中文桌面集成首开](images/R134-notice-windows-x64-full-zh_CN-desktop-integration-first.png) | [`e810edbd`](https://github.com/jiwangyihao/gxde-aios-v3/commit/e810edbdfd347e8855810f0a04d209f4c80f9841) | 1470×1120 | `0ab1d367342c7fe16dcbebc7ff7f8eca2da265accee6095d7cc25babc37eaf9c` |
| [精简版（slim）· 中文桌面集成首开](images/R134-notice-windows-x64-slim-zh_CN-desktop-integration-first.png) | [`e810edbd`](https://github.com/jiwangyihao/gxde-aios-v3/commit/e810edbdfd347e8855810f0a04d209f4c80f9841) | 1470×1120 | `8c8b3951d4167b18142af973fba5879af24b565a4928d650e10d120e42f740cd` |

逐帧目审：两张原窗的八节侧栏均选中「桌面集成」，通知说明在「旧版聊天归档」下方一行完整可读。「全局拖拽未启用：权限被拒绝」说的是拖拽；「系统托盘可用」不表示支持系统通知。下方「配对手机」仅部分进入视口，未显示配对码、真实账号、私人路径或其他窗口。

两张均为私有桌面上自有设置窗的 `PrintWindow` 物理全帧（175% 缩放，168 DPI），保留四边，未裁剪、缩放、遮盖或重编码。只记录首开说明，不作为通知送达、实际处理审批或本人授权的证明。

## Windows x64 外观窗口

Windows x64 预览版 0.1.1，175% 缩放。前台 12 DIP 与 8 DIP 开启毛玻璃后，窗内颜色跟随底板交换，白色斜纹被模糊；关闭后窗内不再换色。[下载、校验和运行](PROGRESS.md#windows-x64-外观窗口)。

| 前台 12 DIP，开启毛玻璃 | 前台 12 DIP，反转底板色带 |
| --- | --- |
| [![前台 12 DIP，开启毛玻璃](images/windows-gx7-foreground-requested-12.png)](images/windows-gx7-foreground-requested-12.png) | [![前台 12 DIP，反转底板色带](images/windows-gx7-foreground-glass-12-after.png)](images/windows-gx7-foreground-glass-12-after.png) |

| 前台 12 DIP，关闭毛玻璃 | 前台 12 DIP，关闭后反转色带 |
| --- | --- |
| [![前台 12 DIP，关闭毛玻璃](images/windows-gx7-foreground-initial.png)](images/windows-gx7-foreground-initial.png) | [![前台 12 DIP，关闭后反转色带](images/windows-gx7-foreground-off-12-after.png)](images/windows-gx7-foreground-off-12-after.png) |

| 前台 8 DIP，开启毛玻璃 | 前台 8 DIP，反转底板色带 |
| --- | --- |
| [![前台 8 DIP，开启毛玻璃](images/windows-gx7-foreground-glass-before.png)](images/windows-gx7-foreground-glass-before.png) | [![前台 8 DIP，反转底板色带](images/windows-gx7-foreground-glass-after.png)](images/windows-gx7-foreground-glass-after.png) |

| 前台 8 DIP，关闭毛玻璃 | 前台 8 DIP，关闭后反转色带 |
| --- | --- |
| [![前台 8 DIP，关闭毛玻璃](images/windows-gx7-foreground-off-before.png)](images/windows-gx7-foreground-off-before.png) | [![前台 8 DIP，关闭后反转色带](images/windows-gx7-foreground-off-after.png)](images/windows-gx7-foreground-off-after.png) |

| 前台 12 DIP，深色，开启毛玻璃 | 前台 12 DIP，深色，反转底板色带 |
| --- | --- |
| [![前台 12 DIP，深色，开启毛玻璃](images/windows-gx7-foreground-dark-12.png)](images/windows-gx7-foreground-dark-12.png) | [![前台 12 DIP，深色，反转底板色带](images/windows-gx7-foreground-dark-12-after.png)](images/windows-gx7-foreground-dark-12-after.png) |

**后台对照。** 两档圆角在失去焦点后均回退为不透明背景。毛玻璃开关表示用户请求，旁边的文字显示当前是否回退。

| 后台 12 DIP，关闭毛玻璃 | 后台 12 DIP，浅色，开启后回退为不透明背景 |
| --- | --- |
| [![后台 12 DIP，关闭毛玻璃](images/windows-gx7-initial.png)](images/windows-gx7-initial.png) | [![后台 12 DIP，浅色，开启后回退为不透明背景](images/windows-gx7-fallback-12.png)](images/windows-gx7-fallback-12.png) |

| 后台 8 DIP，开启后回退为不透明背景 | 前台 8 DIP，深色，关闭毛玻璃 |
| --- | --- |
| [![后台 8 DIP，开启后回退为不透明背景](images/windows-gx7-fallback-8.png)](images/windows-gx7-fallback-8.png) | [![前台 8 DIP，深色，关闭毛玻璃](images/windows-gx7-dark-off-8.png)](images/windows-gx7-dark-off-8.png) |

[![后台 12 DIP，深色，开启后回退为不透明背景](images/windows-gx7-dark-fallback-12.png)](images/windows-gx7-dark-fallback-12.png)

| 原尺寸图片与状态 | 客户端版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [前台 12 DIP，关闭毛玻璃](images/windows-gx7-foreground-initial.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `f8152325a894d59b6477b3e1193e245c41b4f18b7050013700b2ef6db3030422` |
| [前台 12 DIP，开启毛玻璃](images/windows-gx7-foreground-requested-12.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `b873485a536bf1fb8f897a26e9b506d509be7723f7db9a7b4f427e4a568e0436` |
| [前台 12 DIP，反转底板色带](images/windows-gx7-foreground-glass-12-after.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `6259cb046f7e10e774a2f159b393cb45f80ff01ae65ef4ab6638d9013a0d0d6d` |
| [前台 12 DIP，关闭后反转色带](images/windows-gx7-foreground-off-12-after.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `48ed9b2433ca5d2f885dc9180b86b435d12bc307c265ffb2a5c677c7d152ef60` |
| [前台 8 DIP，开启毛玻璃](images/windows-gx7-foreground-glass-before.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `485c474564b90e4c1b93aaccf20310f0136a0e8e1d84f31dcedbcb512e07e725` |
| [前台 8 DIP，反转底板色带](images/windows-gx7-foreground-glass-after.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `15383ba8e306e5b0fda392cb70f358d4cf9fc74df384dad5d977a900dfc385c6` |
| [前台 8 DIP，关闭毛玻璃](images/windows-gx7-foreground-off-before.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `10b1c81b7c1c8a6f36b05f129caea0fe7c54e8ad75fc09cadffb74644a9b1dd3` |
| [前台 8 DIP，关闭后反转色带](images/windows-gx7-foreground-off-after.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `7af79aed37443428b531a1f2860f546e1854ab3e4cd037367c4696eb9a7d6de3` |
| [后台 12 DIP，关闭毛玻璃](images/windows-gx7-initial.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `771b8eabc062f1a00e2a89e6c70dcf8b1100a3593fece56504e35dc4cd259bd3` |
| [后台 12 DIP，浅色，开启后回退为不透明背景](images/windows-gx7-fallback-12.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `c75e02821d1319e31133c553b6ef821b9513a3bd8e7bd21b53f2dd2bd73122a1` |
| [后台 8 DIP，开启后回退为不透明背景](images/windows-gx7-fallback-8.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `619b3061b040160fc5c0473f07ffd2ca65d0c31d6e6eb974c153d91fad7fae02` |
| [前台 8 DIP，深色，关闭毛玻璃](images/windows-gx7-dark-off-8.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `473824cd8d7abd84c3b4394627c5d15f224a16d4782039876eebf9464501bdf2` |
| [后台 12 DIP，深色，开启后回退为不透明背景](images/windows-gx7-dark-fallback-12.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `d1021f0718cc66f50a3411d7bc8b22d9cda6b3baed5ac0c98db3d1834f338b93` |
| [前台 12 DIP，深色，开启毛玻璃](images/windows-gx7-foreground-dark-12.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `4a228e45c97ab8165a5925bcc2508891d6d76d196039651070934e1b9b2825d3` |
| [前台 12 DIP，深色，反转底板色带](images/windows-gx7-foreground-dark-12-after.png) | [0.1.1 · `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) | 1064×679 | `e389005df0a8aa8e7385ce59b777416a6d894058357a7ee7f3f352dc0a9ea432` |

## Apple M5 原比例实拍：刷新窗口列表与文件拖入

以下截图来自包含 `89b97be1` 的源码构建，使用 r5 的 Host。已发布的 r5 桌面包不含这项刷新改动。

| 窗口列表不可用时仍可刷新 | 点击刷新后提示需要辅助功能权限 | 从 AppKit 窗口拖入文件并松开后 |
| --- | --- | --- |
| [![刷新入口](images/R354-macos-retry-before.png)](images/R354-macos-retry-before.png) | [![刷新后的权限提示](images/R354-macos-retry-after.png)](images/R354-macos-retry-after.png) | [![暂存区收到一项文件](images/R354-macos-received.png)](images/R354-macos-received.png) |

暂存区从 0 项变为 1 项，索引中新增一条 `R354.txt` 本地文件引用。刷新请求已发出，但未获辅助功能权限，窗口列表没有恢复，未验证系统切窗。

## macOS arm64 · Apple M5 实拍（r5）

同一份 `e091669de8` 桌面包在 Apple M5 上的实拍。连接本机 DSH 引擎后，从传送门暂存区起草待办，点击「添加」，从菜单退出并重新启动。待办仍显示 `R353-M5-Review`，共 1 项。

| 聊天首页 | 本机引擎已连接 |
| --- | --- |
| [![聊天首页](images/R353-macos-chat.png)](images/R353-macos-chat.png) | [![本机引擎已连接](images/R353-macos-online.png)](images/R353-macos-online.png) |

| 传送门暂存文本 | 重开后读回待办 |
| --- | --- |
| [![传送门暂存文本](images/R353-macos-staged.png)](images/R353-macos-staged.png) | [![重开后读回待办](images/R353-macos-todo-reopen.png)](images/R353-macos-todo-reopen.png) |

本次传送门显示「暂时无法切换窗口」。暂存与起草待办可用，不代表跨窗口切换已通过。

## macOS arm64 完整桌面（0.1.0）

以下两张图是 [0.1.0 原版](https://github.com/jiwangyihao/gxde-aios-v3/commit/fdd89eb54e14ca8af0bea4463617bc2a720dd325)在 Apple M5 上由应用自己的 `QQuickWindow::grabWindow()` 输出的未连接状态。它们展示界面布局，不是 r2 的系统截屏或外部点击证据。[下载 r2 与实测范围](PROGRESS.md#macos-arm64-完整桌面-010)。

| macOS 完整桌面：主聊天窗（2360×1560） | macOS 完整桌面：传送门空态（840×436） |
| --- | --- |
| [![macOS 完整桌面主聊天窗](images/macos-desktop-chat.png)](images/macos-desktop-chat.png) | [![macOS 完整桌面传送门](images/macos-desktop-portal.png)](images/macos-desktop-portal.png) |

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [macOS 完整桌面主聊天窗（Metal 自有渲染）](images/macos-desktop-chat.png) | [`fdd89eb5`](https://github.com/jiwangyihao/gxde-aios-v3/commit/fdd89eb54e14ca8af0bea4463617bc2a720dd325) | 2360×1560 | `827b9cca9447a126c9abfc1251731a5a1e6ce98f540653edd6b017b6f9d13777` |
| [macOS 完整桌面传送门空态（Metal 自有渲染）](images/macos-desktop-portal.png) | [`fdd89eb5`](https://github.com/jiwangyihao/gxde-aios-v3/commit/fdd89eb54e14ca8af0bea4463617bc2a720dd325) | 840×436 | `906a28750ac6106c8009a0f016aa4b735912050eb263f72b72b30e2c516d035c` |

## macOS arm64 桌面集成通知说明

Apple M5 上的 [`e810edbd`](https://github.com/jiwangyihao/gxde-aios-v3/commit/e810edbdfd347e8855810f0a04d209f4c80f9841) 完整版，私有 Cocoa 会话、Metal 渲染，设备像素比为 2。程序调用 `openSettings("desktop")` 打开「桌面集成」，用 `QQuickWindow::grabWindow()` 只取应用自己的设置窗。**不是系统截屏或本人点按，未获系统操作或采屏授权。** [构建与取景范围](PROGRESS.md#macos-完整版的通知说明) · [Linux 双构建对照](#后台审批与窗口跃迁通知)。

[![macOS arm64 完整版 · 中文桌面集成：此版本不支持系统通知，仍可在聊天中处理审批请求](images/R134-notice-macos-arm64-complete-zh_CN-desktop-integration.png)](images/R134-notice-macos-arm64-complete-zh_CN-desktop-integration.png)

| 原尺寸图片与状态 | 受测版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [macOS arm64 完整版 · 中文桌面集成：此版本不支持系统通知，仍可在聊天中处理审批请求](images/R134-notice-macos-arm64-complete-zh_CN-desktop-integration.png) | [`e810edbd`](https://github.com/jiwangyihao/gxde-aios-v3/commit/e810edbdfd347e8855810f0a04d209f4c80f9841) | 1760×1360 | `52972cb4fd5d4df916ab04f3b7e0d06b9ea60678f112ff46a9d9e1c2ac948c4f` |

逐图目审：八节侧栏选中「桌面集成」，通知说明完整可读。「未能读取窗口列表：权限被拒绝」指窗口列表访问，与「系统托盘可用」及通知后端是否受支持分开判读。未显示真实账号、配对码或其他应用窗口。原件未经裁剪、缩放、遮盖或重编码；不证明通知送达或审批操作。

## macOS arm64 删除会话与取消保留

Apple M5 · **`58731a90` 候选包，不是已发布的 r4**。左列为非激活的 Cocoa 窗口，使用 Metal 渲染；右列使用包外的 Qt offscreen 平台插件和软件渲染。两组均由程序驱动并抓取应用自有窗口，不是前台点按或系统截屏。

| Cocoa / Metal（非激活） | offscreen（包外插件） |
| --- | --- |
| [![Cocoa / Metal · 会话菜单中的「删除…」](images/R160-macos-arm64-native-menu.png)](images/R160-macos-arm64-native-menu.png) | [![offscreen / 软件渲染 · 会话菜单中的「删除…」](images/R160-macos-arm64-offscreen-menu.png)](images/R160-macos-arm64-offscreen-menu.png) |
| [![Cocoa / Metal · 删除会话确认窗](images/R160-macos-arm64-native-confirm.png)](images/R160-macos-arm64-native-confirm.png) | [![offscreen / 软件渲染 · 删除会话确认窗](images/R160-macos-arm64-offscreen-confirm.png)](images/R160-macos-arm64-offscreen-confirm.png) |
| [![Cocoa / Metal · 取消后保留会话](images/R160-macos-arm64-native-retained.png)](images/R160-macos-arm64-native-retained.png) | [![offscreen / 软件渲染 · 取消后保留会话](images/R160-macos-arm64-offscreen-retained.png)](images/R160-macos-arm64-offscreen-retained.png) |

会话菜单底部有「删除…」。确认窗提示将删除 1 个会话及其消息和草稿，且无法撤销。「取消」后，侧栏仍选中 `R160 Synthetic Keep`，消息和输入框中的同名文本仍在。两组都未执行「确认删除」。图中的 `MISSING_CREDENTIAL` 表示模型调用缺少凭据，并非删除操作报错。

| 原尺寸图片与状态 | 渲染方式 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [会话菜单中的「删除…」](images/R160-macos-arm64-native-menu.png) | Cocoa / Metal | 2000×1400 | `dab739b0fdbc49316dc95c350c5316ee96102378e63f3be3df4ba0b3418a5984` |
| [会话菜单中的「删除…」](images/R160-macos-arm64-offscreen-menu.png) | offscreen / 软件渲染 | 1000×700 | `c9f551e09d96ab28f2dfc26bab713a47ad532d247133d1c28c2cd3c4c4812481` |
| [删除会话确认窗](images/R160-macos-arm64-native-confirm.png) | Cocoa / Metal | 1240×404 | `b9d5d62cc7e91ee7e8e46c1088e234fb8bd0079073fadda621646bbd435fd11f` |
| [删除会话确认窗](images/R160-macos-arm64-offscreen-confirm.png) | offscreen / 软件渲染 | 580×164 | `b2084e8d008987b52682caf5a55ed9576396c093e075ab9d0cdf52bc90f79a72` |
| [取消后保留会话](images/R160-macos-arm64-native-retained.png) | Cocoa / Metal | 2000×1400 | `8a52dda7ed9e09c16ab44a77286ae0e905eab1c66c408fba44ff04b800f16bf9` |
| [取消后保留会话](images/R160-macos-arm64-offscreen-retained.png) | offscreen / 软件渲染 | 1000×700 | `7dd62df57453483b5b5740a1b85fb841e3fa5f1367f857db42af272cb2812293` |

## macOS arm64 外观窗口

在同一扇 GXTK7 窗口下反转测试色带，窗内颜色随之变化，细斜纹变模糊。关闭毛玻璃或遇到遮罩冲突时，色带不再透入。[安装和实测范围](PROGRESS.md#macos-arm64-外观窗口)。

| 开启毛玻璃，12 DIP | 同一窗口下方反转色带 |
| --- | --- |
| [![开启毛玻璃，12 DIP](images/macos-gx7-glass-12.png)](images/macos-gx7-glass-12.png) | [![同一窗口下方反转色带](images/macos-gx7-changed-plate-12.png)](images/macos-gx7-changed-plate-12.png) |

| 深色外观，12 DIP | 小圆角，8 DIP |
| --- | --- |
| [![深色外观，12 DIP](images/macos-gx7-dark-12.png)](images/macos-gx7-dark-12.png) | [![小圆角，8 DIP](images/macos-gx7-glass-8.png)](images/macos-gx7-glass-8.png) |

| 关闭毛玻璃，12 DIP | 关闭毛玻璃，8 DIP |
| --- | --- |
| [![关闭毛玻璃，12 DIP](images/macos-gx7-opaque-12.png)](images/macos-gx7-opaque-12.png) | [![关闭毛玻璃，8 DIP](images/macos-gx7-off-8.png)](images/macos-gx7-off-8.png) |

| 遮罩冲突，回退为不透明背景 | 移除冲突，恢复毛玻璃 |
| --- | --- |
| [![遮罩冲突，回退为不透明背景](images/macos-gx7-declined-8.png)](images/macos-gx7-declined-8.png) | [![移除冲突，恢复毛玻璃](images/macos-gx7-restored-12.png)](images/macos-gx7-restored-12.png) |

| 原尺寸图片与状态 | 客户端版本 | 像素 | 公开 PNG 的 SHA-256 |
| --- | --- | --- | --- |
| [开启毛玻璃，12 DIP](images/macos-gx7-glass-12.png) | [`39542691`](https://github.com/jiwangyihao/gxde-aios-v3/commit/39542691bf30fd6dd92440eefa9e715c8b8ad936) | 1280×840 | `ec51756174e3af0b41b101595dc971dcb7d95e08803db5450d46a71e6884d37e` |
| [同一窗口下方反转色带](images/macos-gx7-changed-plate-12.png) | [`39542691`](https://github.com/jiwangyihao/gxde-aios-v3/commit/39542691bf30fd6dd92440eefa9e715c8b8ad936) | 1280×840 | `c891c9bfd8d2e1c271f23ee32cc3e3d7ad802465ae8384455d9793d095bd56cb` |
| [深色外观，12 DIP](images/macos-gx7-dark-12.png) | [`39542691`](https://github.com/jiwangyihao/gxde-aios-v3/commit/39542691bf30fd6dd92440eefa9e715c8b8ad936) | 1280×840 | `4626117500496ef6dd7a2b9f2ea9a771f6b171c656ab291194789048e0fd600b` |
| [小圆角，8 DIP](images/macos-gx7-glass-8.png) | [`39542691`](https://github.com/jiwangyihao/gxde-aios-v3/commit/39542691bf30fd6dd92440eefa9e715c8b8ad936) | 1280×840 | `a5488a6410d4a9c6f15f3eef177bd9ae2aaaa531c7f2aede22a2bc25ce48422d` |
| [关闭毛玻璃，12 DIP](images/macos-gx7-opaque-12.png) | [`39542691`](https://github.com/jiwangyihao/gxde-aios-v3/commit/39542691bf30fd6dd92440eefa9e715c8b8ad936) | 1280×840 | `610fc8d8d7c80fc968258108d7689ecc5eeb860e8e794d0676bde604c1546b08` |
| [关闭毛玻璃，8 DIP](images/macos-gx7-off-8.png) | [`39542691`](https://github.com/jiwangyihao/gxde-aios-v3/commit/39542691bf30fd6dd92440eefa9e715c8b8ad936) | 1280×840 | `432a623c8ab70c4bac6747f73064704d9a14eeaf1b52c8687a74040c03866210` |
| [遮罩冲突，回退为不透明背景](images/macos-gx7-declined-8.png) | [`39542691`](https://github.com/jiwangyihao/gxde-aios-v3/commit/39542691bf30fd6dd92440eefa9e715c8b8ad936) | 1280×840 | `bcee14ebb19bc4bb295aaf0e0f60be4d4583e3e82dcf7e1785a9710ed4dd4b5d` |
| [移除冲突，恢复毛玻璃](images/macos-gx7-restored-12.png) | [`39542691`](https://github.com/jiwangyihao/gxde-aios-v3/commit/39542691bf30fd6dd92440eefa9e715c8b8ad936) | 1280×840 | `f2c90c96f4b52c8b9cfd4d54d12e4e174e281221bc10de48a9f71a6b8b6f259e` |

## 逐图替换清单

首次刷新以 [`2b62644f`](https://github.com/jiwangyihao/gxde-aios-v3/commit/2b62644f8fdb0c01876257847fca706c5d8bb0ed) 的 190 个文件为准：原名保留 5 个、另用新路径 36 个。成功工具卡改版后撤下三张旧聊天图，随后在 `current-chat-collapsed.png` 原路径放入 `34881735` 的新版收起态。无壁纸的思考展开态另列 r2 原窗（[浅色](#普通聊天浅色无壁纸思考展开) / [深色](#普通聊天深色无壁纸思考展开)），未复用旧路径 `current-chat-expanded.png`。`current-chat-expanded-photo.png`、`current-settings-model-redacted.png` 和 `current-factory-png-more-expanded.png` 仍未恢复。此前撤下的六张七节侧栏设置图，其旧文件名保留在下表。后续的 r2 左下更多原图替换 `current-menu-sidebar-more-right-81409.png`；浅色账号列表和浅深色搜索授权合成预置都不等于完整模型页的同态恢复，不改变这份历史基线的 190 项计数。

“同态换图”表示同一可见状态；“同页面新版展示”只说明该页面改版后的样子，不把新图当作旧功能操作的证据。没有新版同态图的历史操作或缺陷沿用当时的文字、版本和结论。Windows、macOS 的旧图不以 Linux 图替代。

引擎连接按版本分列：[新版两项工具](#设置本机引擎的两项工具)新增六张 Debian 13 隔离原窗。[r2 中文连接图](#设置引擎连接简体中文)保留为 GXDE OS 实机记录，[冷启动候选的设置图](#聊天冷启动与设置窗口)保留原操作与版本，均不作新版工具选项的证据。首次刷新清单仍为 190 项。

本次离线媒体换图以 `a61c5e98` 新同包候选为准，退出当前展示的三张 `896b2ad8` 实机图如下。**跨版本、跨采集环境，不是同平台实机复验**；根页媒体示例同步换图，旧三图从当前图片目录撤下，历史原件可回溯[换图前提交](https://github.com/jiwangyihao/gxde-aios-v3/tree/a61c5e983db0befe0ff2449136c548859eb0110f/docs/real-device-qa/images)。这三张不属于上面 190 个文件的首次刷新基线，也不计入当前图库。

| 原文件 | 展示变更 | 新图或处置 |
| --- | --- | --- |
| `linux-portal-background.png` | 旧纯色背景确认退出当前展示 | [离线主体模型确认](images/mediajoin-background-confirm.png)，另列菜单、结果与缺模型；不沿用旧纯色处理结论 |
| `linux-portal-transcript.png` | 旧实机预览退出当前展示 | [新同包音视频预览](images/mediajoin-transcript-preview.png)；像素与旧图相同，但采集来源、菜单、确认与结果单独记录 |
| `linux-portal-vocals.png` | 旧居中人声确认退出当前展示 | [Demucs 逐文件确认](images/mediajoin-vocals-confirm.png)，另列菜单、结果与字节超限；不沿用旧立体声居中提取结论 |

Code 的 `current-chat-code-two-live-children.png` 继续作为 `81409ecf` 双开历史帧；本轮新增 r2 [双收](images/current-chat-code-both-collapsed-r2.png)和[仅首卡展开](images/current-chat-code-only-first-open-r2.png)，是补充不同可见状态，不把旧双开图冒充 r2 同态复验。首卡内部“状态未知”原样保留，不写成业务完成。

[r2 Code 提问卡：已选待提交](images/current-chat-code-question-selected-pending-r2.png)补充单选草稿状态，保留 `81409ecf` 的[两项未选图](images/current-chat-question-unselected.png)。两图均不作为已提交或授权的证据。


<details>
<summary>展开全部 190 个旧文件的逐张去向</summary>

| 原文件（按文件名排序） | 展示变更 | 新图或处置 |
| --- | --- | --- |
| `f001-user-stopped-turn.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f002-host-a-before.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f002-second-host-only.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f003-return-to-stream-a.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f003-selected-only-b.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f006-regenerated-child.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f007-edit-keeps-child.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f009-readonly-archive-tool-state.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f010-admitted-reply-lost.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f011-first-chunk.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f011-markdown-in-progress.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f011-markdown-stream-error.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f012-running-path-redacted.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f013-reduced-motion-workspace.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f013-welcome-unselected.png` | 同页面新版展示 | [浅色首页，未启用背景](images/current-home-light-plain.png) |
| `f014-reopen-running-chat.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f014-running-before-close.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f015-cancel-leaves-no-attachment.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f016-separate-window-target.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f016-target-only-a.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f018-missing-original.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f018-selected-text-and-png.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f019-answer-current-turn.png` | 同页面新版展示 | [ACP 提问：两项未选、提交禁用](images/current-chat-question-unselected.png) |
| `f019-answer-new-turn.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f020-refused-after-mode-paths-redacted.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f022-restarted-path-redacted.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f023-active-user-instructions.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f023-cleared-user-instructions.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f024-known-path-redacted.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f024-unknown-path-redacted.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f025-account-routing.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f026-chat-reuses-offline-item.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f026-connected-control.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f026-offline-entry-readonly.png` | 历史反例，不配新版正例 | 不在当前图库展示 |
| `f026-offline-single-save.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f026-writer-unavailable.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f027-todo.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f028-chat-after-todo-exit.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f029-todo.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f032-global-drag-overlay.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f033-cold-staging.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f034-bulk-confirm-before-concurrent-add.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f034-concurrent-retained.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f035-pinned-before-drop.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f035-receipt-confirmed-source.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f035-retained-after-finished.png` | 历史反例，不配新版正例 | 不在当前图库展示 |
| `f036-clean-missing-only.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f037-file-details.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f038-owned-pdf-handler.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f038-pdf-none.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f039-invalid-link.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f039-link-decoded.png` | 同页面新版展示 | [选中 demo.txt 后的动作入口](images/visual-005-actions.png)、[真实地址：完整正文、确定及复制](images/visual-005-address.png) |
| `f040-preserve-download-target.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f042-segment-offsets.png` | 同页面新版展示 | [分词：零选](images/visual-001-words-default.png)、[分词：跨行选中四词](images/visual-001-words-selected.png) |
| `f043-extracted-links.png` | 同页面新版展示 | [提取链接与邮箱：两条示例链接](images/current-factory-extracted-links.png) |
| `f045-draft-original-language.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f046-local-before-send.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f047-text-only-model-refusal.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f048-save-no-space.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f049-submitting-selected-draft.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f049-target-after-image.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f050-cold-survivor.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f050-same-name-checked.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f050-todo-empty.png` | 同页面新版展示 | [已同步的空待办列表](images/todo-empty-synchronized.png) |
| `f050-todo-two-items.png` | 同页面新版展示 | [两项均未完成，保留按钮焦点和新建提示](images/current-todo-two-pending.png) |
| `f057-about-chinese-online.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f057-about-english-offline.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f058-chat-during-staging-failure.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f058-staging-unavailable.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f076-supported-high-effort.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f076-unsupported-model.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f077-original-model-after-discovery.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f079-invalid-context.png` | 旧模型请求页已撤 | 新版同状态实拍待补 |
| `f079-selected-context-88000.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f079-unknown-after-clear.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f081-reconnected-usage.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f086-balance-http503.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f086-balance-known.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f087-unsupported-balance-api.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f088-usage-and-unpriced-fees.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f101-other-workspace-denied.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f123-edited-version-after-restart.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f123-readonly-original.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f125-cold-winning-order.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f125-same-owner-stale-order.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f130-image-factory.png` | 同页面新版展示 | [Linux 隔离 · 拖入 PNG：未勾选，指针仍在窗内](images/R228-linux-portal-grip-entered-dark.png) |
| `f131-dropped-audio-read.png` | 同态换图 | [音频详情：0.375 秒、576.0 kbit/s](images/current-dialog-audio-details.png) |
| `f131-dropped-unchecked-failure.png` | 历史反例，不配新版正例 | 不在当前图库展示 |
| `f131-selected-audio-read.png` | 同态换图 | [音频详情：0.375 秒、576.0 kbit/s](images/current-dialog-audio-details.png) |
| `f131-selected-pcm-properties.png` | 同态换图 | [音频详情：0.375 秒、576.0 kbit/s](images/current-dialog-audio-details.png) |
| `f131-selected-vbr-unknown.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f140-cold-window-reply.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f140-disabled-default-temperature.png` | 旧模型请求页已撤 | 新版同状态实拍待补 |
| `f141-pinned-and-regular.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `f143-readonly-rollback.png` | 旧数据目录页已撤 | 只读回滚待原机补拍；另见[数据目录反馈（隔离）](#设置数据目录反馈隔离)，仅示相对路径拒绝 |
| `integrated-chat-table.png` | 旧图已撤；同页面新版展示 | 无壁纸：[浅色思考收起](images/current-chat-collapsed.png)、r2 思考展开（[浅色](images/current-chat-reasoning-plain-light-r2.png) / [深色](images/current-chat-reasoning-plain-dark-r2.png)） |
| `integrated-home-dark.png` | 原图移名 | [深色摄影首页](images/current-home-dark-photo.png) |
| `integrated-menu-dark.png` | 原图移名 | [深色标题菜单：背景已勾选](images/current-menu-dark-background-on.png) |
| `lnx-001-after.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `lnx-001-before.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `lnx-002-after-separated.png` | 旧社区扩展页已撤 | 新状态待原机补拍 |
| `lnx-002-before-overlap.png` | 旧社区扩展页已撤 | 新状态待原机补拍 |
| `lnx-003-fr-ca-community-page.png` | 旧社区扩展页已撤 | 新状态待原机补拍 |
| `lnx-003-fr-ca-remote-bottom.png` | 旧远程设备页已撤 | 新状态待原机补拍 |
| `lnx-003-fr-ca-remote-header.png` | 旧远程设备页已撤 | 新状态待原机补拍 |
| `lnx-003-zh-cn-community-page.png` | 旧图已撤；同页面新版展示 | [r2 简体中文社区扩展：未连接，网页扩展与形象显示均关闭](images/current-settings-community-zh-r2.png)，不替代旧版已连接的扩展列表 |
| `lnx-003-zh-cn-remote-bottom.png` | 旧远程设备页已撤 | 新状态待原机补拍 |
| `lnx-003-zh-cn-remote-header.png` | 旧远程设备页已撤 | 新状态待原机补拍 |
| `lnx-004-after-accepted.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `lnx-004-before-alpha-invalid.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `lnx-004-dark-off.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `lnx-004-dark-on-reopened.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `lnx-004-light-off.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `lnx-004-light-on-reopened.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `lnx-005-fr-ca-tab-elided.png` | 旧社区扩展页已撤 | 新状态待原机补拍 |
| `lnx-006-portal-after-image-visible-region.png` | 旧图留图时已选 1 项，仅保留[越界记录](PROGRESS.md#w9-lnx-006传送门首图入栈后出屏)；右侧不是同态复验 | [新版 Linux 隔离 · 拖入 PNG：未勾选，指针仍在窗内](images/R228-linux-portal-grip-entered-dark.png)、[同一 PNG：指针移出后的紧凑窗](images/R228-linux-portal-grip-idle-dark.png) |
| `lnx-006-portal-before-empty.png` | 同页面新版展示 | [手动打开传送门：零项](images/current-portal-empty.png) |
| `macos-arm64-chat-first-content.png` | 跨平台历史，无本轮同平台图 | 不在当前图库展示 |
| `p1-8b66-attachment-tab-focus.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-8b66-dark-main.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-8b66-dark-material-off-dialog.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-8b66-light-main.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-8b66-light-material-off-dialog.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-8b66-material-alpha-invalid.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-8b66-paste-tab-focus.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-c4b3-c4-dark-appearance-material-on.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-c4b3-c4-dark-material-off-blue.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-c4b3-c4-dark-material-on-blue.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-c4b3-c4-dark-material-on-red.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-c4b3-c4-follow-system-material-on-blue.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-c4b3-c4-light-material-off-blue.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-c4b3-c4-light-material-on-blue-control.png` | 历史参照，退出展示 | 不在当前图库展示 |
| `p1-c4b3-c4-light-material-on-blue.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-c4b3-c4-light-material-on-red-control.png` | 历史参照，退出展示 | 不在当前图库展示 |
| `p1-c4b3-c4-light-material-on-red.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `p1-c4b3-compare-current-material-on-off.png` | 历史参照，退出展示 | 不在当前图库展示 |
| `p1-c4b3-compare-current-native-frames.png` | 历史参照，退出展示 | 不在当前图库展示 |
| `p1-f050-f7-94b170-compare-todo-adjusted.png` | 历史参照，退出展示 | 不在当前图库展示 |
| `p1-f050-f7-94b170-compare-todo-natural.png` | 历史参照，退出展示 | 不在当前图库展示 |
| `p1-f050-f7-94b170-original-f7-todo-adjusted.png` | 历史参照，退出展示 | 不在当前图库展示 |
| `p1-f050-f7-94b170-original-f7-todo-natural.png` | 历史参照，退出展示 | 不在当前图库展示 |
| `p1-f050-f7-94b170-v3-94b170-todo-dark-adjusted.png` | 同页面新版展示 | [两项均未完成，保留按钮焦点和新建提示](images/current-todo-two-pending.png) |
| `p1-f050-f7-94b170-v3-94b170-todo-dark-natural.png` | 同页面新版展示 | [两项均未完成，保留按钮焦点和新建提示](images/current-todo-two-pending.png) |
| `p1-f7-f0a3-portal-empty-comparison.png` | 同页面新版展示 | [手动打开传送门：零项](images/current-portal-empty.png) |
| `p1-f7-portal-empty.png` | 同页面新版展示 | [手动打开传送门：零项](images/current-portal-empty.png) |
| `p1-v3-chat-dark-upper-before-after.png` | 历史参照，退出展示 | 不在当前图库展示 |
| `p1-v3-chat-light-upper-before-after.png` | 历史参照，退出展示 | 不在当前图库展示 |
| `root-home-dark-photo.png` | 同态换图 | [深色摄影首页](images/current-home-dark-photo.png) |
| `root-home-light-photo.png` | 同态换图 | [浅色摄影首页](images/current-home-light-photo.png) |
| `root-menu-dark-checked.png` | 同态换图 | [深色标题菜单：背景已勾选](images/current-menu-dark-background-on.png) |
| `root-menu-light-checked.png` | 同态换图 | [浅色标题菜单：背景已勾选](images/current-menu-light-background-on.png) |
| `server-2038-portal-first-png.png` | 同页面新版展示 | [Linux 隔离 · 拖入 PNG：未勾选，指针仍在窗内](images/R228-linux-portal-grip-entered-dark.png) |
| `server-2038-settings-en-narrow.png` | 旧社区扩展页已撤 | 新状态待原机补拍 |
| `server-2038-settings-zh-narrow.png` | 旧社区扩展页已撤 | 新状态待原机补拍 |
| `server-am1208-dark-cold-menu.png` | 同页面新版展示 | [深色标题菜单：外观子菜单](images/current-menu-dark-appearance.png) |
| `server-am1208-home-ordinary.png` | 同页面新版展示 | [浅色首页，未启用背景](images/current-home-light-plain.png) |
| `server-compare-portal-empty.png` | 同页面新版展示 | [手动打开传送门：零项](images/current-portal-empty.png) |
| `server-compare-portal-one-text.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `server-compare-todo-review-done.png` | 同页面新版展示 | [仅第一项完成，第二项未勾选](images/current-todo-first-complete.png) |
| `server-compare-todo-two-open.png` | 同页面新版展示 | [两项均未完成，保留按钮焦点和新建提示](images/current-todo-two-pending.png) |
| `server-f053-portal-first-open-inset.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `server-f136-chat-toolbar-740x520.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `server-f136-factory-dark-initial.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `server-f136-factory-dark-scrolled.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `server-f136-factory-light-initial.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `server-f136-factory-light-scrolled.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `server-f136-settings-fr-ca-focus.png` | 旧社区扩展页已撤 | 新状态待原机补拍 |
| `server-f136-settings-fr-ca-selected.png` | 旧社区扩展页已撤 | 新状态待原机补拍 |
| `server-model-choice-preview.png` | 旧模型请求页已撤 | 新版同状态实拍待补 |
| `server-se04-a-to-b-chat.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `server-se04-b-to-a-chat.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `server-sparky-artwork-license.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `server-sparky-first-launch.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `server-sparky-sidebar-compact.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `server-sparky-sidebar.png` | 无新版同态图，保留文字证据 | 不在当前图库展示 |
| `todo-empty-synchronized.png` | 原名保留 | [已同步的空待办列表](images/todo-empty-synchronized.png) |
| `visual-001-words-default.png` | 原名保留 | [分词：零选](images/visual-001-words-default.png) |
| `visual-001-words-selected.png` | 原名保留 | [分词：跨行选中四词](images/visual-001-words-selected.png) |
| `visual-005-actions.png` | 同名更新 | [包装地址显示文件名 demo.txt](images/visual-005-actions.png) |
| `visual-005-address.png` | 原名保留 | [真实地址：完整正文、确定及复制](images/visual-005-address.png) |
| `windows-sh02-restored-search.png` | 跨平台历史，无本轮同平台图 | 不在当前图库展示 |
| `windows-sh02-workarea-fill.png` | 跨平台历史，无本轮同平台图 | 不在当前图库展示 |
| `windows-x64-chat.png` | 跨平台历史，无本轮同平台图 | 不在当前图库展示 |
| `windows-x64-portal-redacted.png` | 跨平台历史，无本轮同平台图 | 不在当前图库展示 |
| `windows-x64-todo.png` | 跨平台历史，无本轮同平台图 | 不在当前图库展示 |
| `xiaoai-acp-question.png` | 同页面新版展示 | [ACP 提问：两项未选、提交禁用](images/current-chat-question-unselected.png) |
| `xiaoai-background-menu.png` | 同页面新版展示 | [浅色标题菜单：背景已勾选](images/current-menu-light-background-on.png) |
| `xiaoai-chat-tools.png` | 旧图已撤；同页面新版展示，不证明工具执行 | r2 合成历史：思考展开、工具卡收起（[浅色](images/current-chat-reasoning-plain-light-r2.png) / [深色](images/current-chat-reasoning-plain-dark-r2.png)） |
| `xiaoai-code-subtasks.png` | 同态换图 | [Code：两个进行中的子任务均展开](images/current-chat-code-two-live-children.png) |
| `xiaoai-home.png` | 同页面新版展示 | [浅色首页，未启用背景](images/current-home-light-plain.png) |

</details>

## 小埃聊天 · Apple M5 已连接首页与首发

在同一台 Mac 上对照 [r8 安装版](https://github.com/jiwangyihao/gxde-aios-v3/commit/a9355fcc2d) 和 [合入候选版 b9f1529b](https://github.com/jiwangyihao/gxde-aios-v3/commit/b9f1529b602a4819936be129520b1bc985863771)。候选版沿用 r8 随包 DSH Host，独立目录运行，未替换安装版。图为原生整窗 956×676，含阴影；内容区 900×620，输入框左沿距内容区左边 256 像素。

| 场景 | r8 安装版 | 合入候选版 |
| --- | --- | --- |
| 已连接、暂无会话 | [只有权限选项](images/S11563-macos-r8pair-home.png) | [权限、模型和推理强度均可选](images/S11563-macos-final-home.png) |
| 打开已有会话 | [Paper / High](images/S11563-macos-r8pair-session.png) | [仍显示 Paper / High](images/S11563-macos-first-session.png) |

候选版空首页可查看[默认权限](images/S11563-macos-final-permission.png)，从[模型菜单](images/S11563-macos-final-model.png)切换到 Stone，再将[推理强度](images/S11563-macos-final-effort.png)设为 High。首次发送时，本机合成模型端只收到一次请求，参数为 `model=stone`、`reasoning_effort=high`。这是桌面与随包 Host 的回环实测，不涉及云端模型。

![首条消息与本机回复，输入框仍显示 Stone 和 High](images/S11563-macos-final-sent.png)

## 小埃聊天 · Apple M5 删除工作区时用空格取消

在 Apple M5 上用 `fcb452cf` 的隔离诊断构建和 r8 随包 Host 打开合成工作区 `project`。删除框默认聚焦“取消”。空格松开后，焦点回到工作区操作按钮，工作区仍在，Host 收到 0 次删除请求。

| 外部投递后，焦点仍在“取消” | 本窗按下空格 | 松开后返回原窗 |
| --- | --- | --- |
| ![取消按钮显示焦点框](images/S11563-mackeys-named.png) | ![取消按钮按下](images/S11563-mackeys-held.png) | ![工作区 project 保留](images/S11563-mackeys-restored.png) |

**验证范围：** `mac-cua` 报告已投递 `space`，但应用未观察到相应的 AppKit 键盘事件。对照组将键码 49 的按下和松开事件放入本应用的 AppKit 队列，Qt 将两者交给“取消”。这验证了原生窗口内的焦点和取消行为，不代表外部投递或实体键盘已通过。

## 小埃聊天首页 · Linux X11 候选版

受测源码 [`11493337`](https://github.com/jiwangyihao/gxde-aios-v3/commit/114933375050d65b411d840d5c1d28e47b9a33f1)，Linux X11 隔离环境（Xvfb、Openbox、Qt 6.10.2、GXTK7，96 DPI）。四张均为未连接主机时的原生窗口，使用内置聊天标识，未裁剪、缩放或遮盖。不是已发布安装包或 GXDE OS 实机验收结果。

900×620 首页的输入框左沿距窗口左边 256 像素，与原版小埃 001 对齐。字体灰阶、设置图标和侧栏操作仍有差异。原版已连接，以下离线图不能用于比对模型、推理强度或权限选项。

### 浅色首页 · 900×620

![标题栏和问候语使用同一聊天标识，发送按钮禁用](images/R357-stock-home.png)

### 默认宽窗 · 1180×780

![左侧导航和空会话提示完整显示，问候语与输入框居中](images/R357-stock-wide.png)

### 窄窗草稿 · 740×520

![侧栏自动折叠，输入框保留未发送的示例草稿](images/R357-stock-draft.png)

### 深色首页 · 900×620

![深色输入区显示未连接状态和禁用按钮上的白色箭头](images/R357-dark-home.png)

## 小埃首页：浅色与深色文字层级（S11563 Tone）

受测提交 `40d7763a`（含侧栏与焦点修复），Linux Qt 6.10.2 / GXTK7，私有 Xvfb、Openbox、96 DPI、软件渲染。两张均为 900×620 的离线原窗，未缩放，输入框左边界均为 x256。仅作隔离原生验证，不代表实机验收。

| 浅色 | 深色 |
| --- | --- |
| [![浅色首页的欢迎语、会话说明和输入提示](images/S11563-tone-light.png)](images/S11563-tone-light.png) | [![深色首页的欢迎语、会话说明和输入提示](images/S11563-tone-dark.png)](images/S11563-tone-dark.png) |

浅色欢迎语、空会话说明、输入提示和底栏文字的最深像素分别为 `#111111`、`#858585`、`#b0b0b0`、`#6f6f6f`，与原版浅色图一致。原版为已连接状态；这里保留默认气泡图标、禁用的新会话和离线提示。Qt 与原版的字形边缘和标点位置仍有差异，深色仅验证文字层级。

## Windows x64 完整包：首发选型、删除与冷启（S11563）

`fcb452cf` · Windows 11 私有桌面，完整 ZIP 解压搬移后运行。主窗原图 956×676，内容区 900×620，首页输入框左边界 x256。使用随包 Node 和 Host、本地合成模型与独立资料目录，未调用线上模型。

| 操作 | 原窗 | 结果 |
| --- | --- | --- |
| 首次发送 | [![已连接，默认 Paper](images/S11563-winfull-home.png)](images/S11563-winfull-home.png) | [![首发前选定 Stone 和 High](images/S11563-winfull-draft.png)](images/S11563-winfull-draft.png) |
| 选择第二条会话 | [![保留 full11563，选中 remove11563](images/S11563-winfull-two.png)](images/S11563-winfull-two.png) | [![确认删除一条会话](images/S11563-winfull-confirm-modal.png)](images/S11563-winfull-confirm-modal.png) |
| 删除后退出并冷启 | [![主机确认永久删除 remove11563](images/S11563-winfull-deleted-modal.png)](images/S11563-winfull-deleted-modal.png) | [![冷启仅恢复 full11563 及原回复](images/S11563-winfull-recovered.png)](images/S11563-winfull-recovered.png) |

首条流式请求实际使用 `stone` 和 `reasoning_effort=high`。确认前没有删除请求，确认后仅向选中会话发送一次，返回 HTTP 200。退出桌面和 Host 后从同一资料目录重开，保留会话 ID 不变，未重发删除或提示词。

## 远程设备 · 逐设备撤销与冷启拒绝（REM-362-05）

受测提交 [`f905aa472e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/f905aa472ef3033d8242100d01d3bddd46bddb5b)。Linux 私有 Xvfb / Openbox，Qt 6.10.2、GXTK7、软件渲染；实际桌面连接隔离的 Remote Host、官方 v0.6.9 回环服务及两个合法合成客户端。三张均为 1440×1000 整屏原图，未裁剪、缩放或遮盖。设备名称、ID 和公钥指纹属于本次合成身份，不含启动令牌、私钥或配对二维码。

| 两台设备在线 | 确认仅撤销 A | 撤销后保留 B |
| --- | --- | --- |
| [![A 与 B 的设备信息及撤销入口](images/REM-362-05-remote-devices.png)](images/REM-362-05-remote-devices.png) | [![确认框显示 A 的名称、设备 ID 和公钥指纹](images/REM-362-05-remote-consent.png)](images/REM-362-05-remote-consent.png) | [![A 已移除，B 仍在线](images/REM-362-05-remote-retained.png)](images/REM-362-05-remote-retained.png) |

使用实际鼠标输入打开确认框并撤销 A。撤销仅影响该设备对**当前 Host** 的访问，不退出账号，也不撤销其他设备。随后原生定向回归确认：A 立即重连及 Host 冷启后均被拒绝，返回 `DEVICE_REVOKED`；B 保持在线并能在冷启后恢复。冷启结果来自原生回归，不由这三张截图单独证明。

**仅隔离电脑对照，不是 K80 实机验收。** 未执行 K80 的认领、手机断网恢复、撤销和重启拒绝；也不代表 Windows r6 / macOS r9 已重新发布或通过安装态验收。
