# GXDE AIOS

GXDE AIOS 将 DSH 接入原生桌面，提供聊天、传送门和待办。[下载完整桌面](#跨平台完整桌面010) · [从源码运行](#官方-dsh-发行入口) · [源码导航](#文件导航) · [本轮进度](#总体进度) · [历史矩阵](workspace/contracts/COVERAGE_MATRIX.json) · [实拍与已知问题](docs/real-device-qa/PROGRESS.md)

## 总体进度

<!-- progress:start -->

**2026-12-20 本轮实机复核通过 142/144 项，仅隔离通过 0 项，尚未通过本轮验收 2 项。**

本轮新增通过：

- F134：在 Windows 非活动桌面的传送门中暂存文本，冷启动后读回。未验证前台跨窗投递。
- F060：Gemini 合成回环的七组用量记录在冷启动后与原记录一致，未连接真实云服务。
- F061：使用合成来源验证凭据选择和 14 次拒绝，未验证真实云端鉴权。
- F108：四轮对话均触发结束回调。一个钩子抛出异常或异步拒绝时，另一个仍能收到回调。
- F137：传送门重开后，暂存项的顺序和固定状态保持不变。
- F142：应用内代理的九组接收端累计快照中未见错投，不能据此确认每个请求的状态码。

上次更新通过：

- F021：点击过期通知不会结算新的审批。
- F030：在嵌套单屏 GXDE Wayland 会话中，总线策略拒绝时不绕过策略投递，允许时收件端只收到一次。
- F144：使用虚拟音源完成五场验证，未使用真实麦克风。
- F145：验证了授权工作区内的恢复和对过期预览的拒绝。工作区外的效果不回滚。

本轮此前已通过：

- F121：在真实 VS Code 中验证了两个工作区的审批流程。
- F122：在 Qt 和原生 Windows 上使用 DSH Go 2.1.0 配套修复版 runner，验证了独立会话的置顶、取消置顶和归档拒绝。
- F133：通过正式桌面 `--portal` 和托管 Host 的真实起拖入口，在嵌套 KWin Wayland 会话中用虚拟触摸与数据源同时取消 A，独立收件端仅收到 B 的 20 字节。未使用物理触屏。
- F135：在正式桌面的私有 KWin-X11 会话中验证了文本预览，独立收件端收到 50 字节。
- F136：在 Qt 中验证了键盘和 AT-SPI 焦点，以及账号和待办的冷启动打开。未验收真实读屏器。
- F138：仅在 `r128-chat-c6029449` 正式 Host 上验证了排队和在途任务的暂停、删除和到期。

尚未通过本轮验收：

- F031：默认 Labwc 下，收件窗口收到内容后未自动持有焦点。
- F132：实机仅连接内屏，缺少物理扩展屏，双屏待验。

### 历史验收（不计入本轮）

**历史矩阵：实机通过 144/144 项，仅隔离通过 0 项，未过 0 项。**

| 最终归属 | 功能数 | 实机通过 | 仅隔离通过 | 未过 | 代码已合入 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 官方 DSH 直接承载 | 36 | 36 | 0 | 0 | 36 |
| DSH + 桌面接入 | 65 | 65 | 0 | 0 | 65 |
| GXDE 桌面产品 | 43 | 43 | 0 | 0 | 43 |
| **合计** | 144 | 144 | 0 | 0 | 144 |

已取消的 F111 不计入统计。

<!-- progress:end -->

按实机通过、仅隔离通过、未过三类统计，每项只计一次。代码合入单列，不代表验收通过。

**通过范围：** [跨屏跃迁](docs/real-device-qa/PROGRESS.md#跨屏拖放账号撤销和文件恢复)使用带补丁的 gxde-wlcom 和实机上的两个嵌套 Wayland 输出，不代表原版合成器或物理双屏通过。[双原生宿主](docs/real-device-qa/PROGRESS.md#同一插件在两个原生宿主上如何工作)验证 GXDE Qt 与 DSH Go Windows 共用插件后端时的面板交互。DSH Go 2.1.0 的 Windows 退出修复需要[单独打补丁](workspace/gxde-aios-platform/third-party/dsh-go/patches/v2.1.0-windows-close.patch)并重新构建。

**历史原版视觉对标通过 4/4 组。** [逐页同状态实拍对照](docs/real-device-qa/GXDE-VISUAL-BASELINE.md)；外观不计入功能数。

> **第一优先：在 GXDE OS 逐项完成功能实机验收。** Linux 正式聊天窗已换用上游 GXMainWindow，私有 X11 已验窗口操作。
> 固定上游：[GXTK7 `c69c9a0`](https://github.com/GXDE-OS/GXTK7/tree/c69c9a0e4ac39a3521f990e241ef0cd4adf71623) 和 [Bernese `dd60c11`](https://github.com/GXDE-OS/gxde-bernese/tree/dd60c1188281a88333e26158e75cb26ce12d376a)。Windows 原机已验同一会话收发和主托盘退出。Mac 的正式聊天窗已绘出可读内容并正常退出，前台点按待验。

## 桌面界面

[Linux amd64 r6 完整版](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-linux-amd64-v0.1.0-r6) · 服务器隔离 X11 原窗。山景由应用加载，待办使用合成事项。[查看设置、菜单、缩放和待办全过程](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#linux-r6-原窗)

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 山景 · 已连接 · 暂无会话 | [![山景 · 已连接 · 暂无会话 · 浅色](docs/real-device-qa/images/R177-linux-r6-landscape-home-light.png)](docs/real-device-qa/images/R177-linux-r6-landscape-home-light.png) | [![山景 · 已连接 · 暂无会话 · 深色](docs/real-device-qa/images/R177-linux-r6-landscape-home-dark.png)](docs/real-device-qa/images/R177-linux-r6-landscape-home-dark.png) |
| 已连接 · 模型账号 | [![已连接 · 模型账号 · 浅色](docs/real-device-qa/images/R177-linux-r6-account-light.png)](docs/real-device-qa/images/R177-linux-r6-account-light.png) | [![已连接 · 模型账号 · 深色](docs/real-device-qa/images/R177-linux-r6-account-dark.png)](docs/real-device-qa/images/R177-linux-r6-account-dark.png) |
| 重启桌面后读回 | [![重启桌面后读回 · 浅色](docs/real-device-qa/images/R177-linux-r6-todo-cold-light.png)](docs/real-device-qa/images/R177-linux-r6-todo-cold-light.png) | [![重启桌面后读回 · 深色](docs/real-device-qa/images/R177-linux-r6-todo-cold-dark.png)](docs/real-device-qa/images/R177-linux-r6-todo-cold-dark.png) |

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 提问卡 · 两项均未选 | [![提问卡 · 两项均未选 · 浅色](docs/real-device-qa/images/R177-linux-r6-question-unselected-light.png)](docs/real-device-qa/images/R177-linux-r6-question-unselected-light.png) | [![提问卡 · 两项均未选 · 深色](docs/real-device-qa/images/R177-linux-r6-question-unselected-dark.png)](docs/real-device-qa/images/R177-linux-r6-question-unselected-dark.png) |
| 批量菜单 | [![批量菜单 · 浅色](docs/real-device-qa/images/R177-linux-r6-portal-batch-light.png)](docs/real-device-qa/images/R177-linux-r6-portal-batch-light.png) | [![批量菜单 · 深色](docs/real-device-qa/images/R177-linux-r6-portal-batch-dark.png)](docs/real-device-qa/images/R177-linux-r6-portal-batch-dark.png) |
| 松手前 · 收件窗高亮 | [![松手前 · 收件窗高亮 · 浅色](docs/real-device-qa/images/R177-linux-r6-grid-continuous-selection-light.png)](docs/real-device-qa/images/R177-linux-r6-grid-continuous-selection-light.png) | [![松手前 · 收件窗高亮 · 深色](docs/real-device-qa/images/R177-linux-r6-grid-continuous-selection-dark.png)](docs/real-device-qa/images/R177-linux-r6-grid-continuous-selection-dark.png) |

[会话草稿与任务删除](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#会话与自动化任务) · [暂存区排序、拖出与窗口恢复](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#暂存区与窗口恢复) · [图片预览与键盘回焦](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#传送门与图片预览) · [连续拖动与单跳投递对照](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#窗口跃迁与投递) · [网页语音草稿](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#网页语音输入)

[Linux r7 候选：1.75× 传送门、调窗与预览回焦](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#linux-r7-候选传送门)

### macOS 与 Windows 完整版

[Apple M5 实拍](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#macos-m5-完整版原窗) · [Windows x64 私有桌面](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#windows-x64-完整版原窗)。下图均为未连接 DSH 的首页。

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| macOS · M5 | [![macOS · M5 · 浅色](docs/real-device-qa/images/R177-macos-chat-light.png)](docs/real-device-qa/images/R177-macos-chat-light.png) | [![macOS · M5 · 深色](docs/real-device-qa/images/R177-macos-chat-dark.png)](docs/real-device-qa/images/R177-macos-chat-dark.png) |
| Windows · x64 | [![Windows · x64 · 浅色](docs/real-device-qa/images/R177-windows-chat-light.png)](docs/real-device-qa/images/R177-windows-chat-light.png) | [![Windows · x64 · 深色](docs/real-device-qa/images/R177-windows-chat-dark.png)](docs/real-device-qa/images/R177-windows-chat-dark.png) |

[历史图库：各平台原窗、受测版本与尺寸](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#历次版本与平台对照)

<details>
<summary>历史对照：聊天输入框与 GXDE OS 实机记录</summary>

### 聊天输入框（历史隔离图）

以下画面来自 [`e02b2e4d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/e02b2e4d381cdcec9571ea51124de3965a380cb9) 在 Debian 13.8 隔离 X11 环境中的应用原窗，使用合成会话，不是发行包或 GXDE OS 实机截图。[查看全部 23 张原图](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#聊天输入框隔离)


| 普通聊天：思考收起 | Code：两个进行中的子任务均展开 |
| --- | --- |
| ![浅色聊天窗，思考收起](docs/real-device-qa/images/R135-composer-chat-collapsed.png) | ![Code：两个进行中的子任务均展开](docs/real-device-qa/images/R135-composer-chat-code-two-live-children.png) |

| 跟随系统：浅色 | 跟随系统：深色 |
| --- | --- |
| ![橙色背景上的浅色聊天窗](docs/real-device-qa/images/R135-composer-chat-theme-follow-light.png) | ![切换深色后的同一聊天窗](docs/real-device-qa/images/R135-composer-chat-theme-follow-dark.png) |

切换会话后，输入框分别显示[会话 A 的草稿](docs/real-device-qa/images/R135-composer-chat-draft-alpha.png)和[会话 B 的草稿](docs/real-device-qa/images/R135-composer-chat-draft-bravo.png)。

## GXDE OS 实机界面

以下为历次 GXDE OS 实机记录，保留原受测版本。上方 Linux r6 的隔离原窗不替代这些实测。

![提问卡：两项均未选](docs/real-device-qa/images/current-chat-question-unselected.png)

提问卡取自 `81409ecf` 的 GXDE OS 25.5 应用原窗，900×620，1×。[查看各页面实拍、受测版本及待补状态](docs/real-device-qa/GXDE-VISUAL-IMAGES.md)

[聊天配色和背景恢复](docs/real-device-qa/PROGRESS.md#聊天配色和背景恢复)：重启后仍能切换明暗，关闭桌面合成时窗外底色不会透进窗口。

[会话拖排冲突实拍](docs/real-device-qa/PROGRESS.md#会话拖排遇到并发修改)：提示会指出刚拖动的会话，当前选中的会话保持不变。

| 移除副屏后回到主屏 | 编辑保存后重新启动 |
| --- | --- |
| ![回到主屏的待办](docs/real-device-qa/images/current-todo-recovered.png) | ![重启后保留新内容的待办](docs/real-device-qa/images/current-todo-cold.png) |

[待办重开与撤屏恢复](docs/real-device-qa/PROGRESS.md#待办重开与撤屏恢复)：布局不变时保留手调位置，移除副屏后仍可编辑原事项。

| 无窗口管理器：提示可能被遮挡 | KWin 支持置顶：不显示警告 |
| --- | --- |
| ![置顶提示与窗口切换提示分开显示](docs/real-device-qa/images/current-portal-above-warning.png) | ![支持置顶的传送门](docs/real-device-qa/images/current-portal-above-kwin.png) |

[手动传送门的置顶提示](docs/real-device-qa/PROGRESS.md#手动传送门的置顶提示)不会抢走前台窗口的键盘焦点。

![退出全屏后原位恢复的固定传送门](docs/real-device-qa/images/current-portal-fullscreen-restored.png)

[全屏后恢复传送门位置](docs/real-device-qa/PROGRESS.md#全屏后恢复传送门位置)：切换前台或退出全屏后，面板留在原处，键盘焦点仍在前台窗口。

![传送门批量菜单：首项完整可见](docs/real-device-qa/images/current-portal-batch.png)

[传送门批量菜单](docs/real-device-qa/PROGRESS.md#传送门批量菜单)打开时，按钮提示自动收起，不再遮住第一项。关闭菜单后重新悬停，提示恢复。

| 传送门：拖出文本 | 松手前的预览 |
| --- | --- |
| ![文本条目右侧的拖柄](docs/real-device-qa/images/current-portal-text-drag-source.png) | ![跟随指针的两行文本预览](docs/real-device-qa/images/current-portal-text-drag-preview.png) |

[文本拖拽预览与收件](docs/real-device-qa/PROGRESS.md#文本拖拽预览与收件)：独立窗口收到的原文保留了换行和连续空格。

| 固定项上移到首位 | 继续调整顺序后重开传送门 |
| --- | --- |
| ![固定的 Bravo 位于首行](docs/real-device-qa/images/current-portal-order-pinned-to-head.png) | ![重开后 Bravo 位于末行，仍为固定状态](docs/real-device-qa/images/current-portal-order-reopened.png) |

[暂存区键盘重排](docs/real-device-qa/PROGRESS.md#暂存区键盘重排)：固定标记跟随条目，隐藏再打开面板后仍保留新顺序和原文。

| 传送门：链接名称和原网址 | 图片：只复制选中的原件 |
| --- | --- |
| ![链接名称与原网址](docs/real-device-qa/images/current-portal-link-name.png) | ![图片已保存原件](docs/real-device-qa/images/current-portal-image-original.png) |

[多格式复制](docs/real-device-qa/PROGRESS.md#传送门多格式复制)：Markdown 保留原网址，移走源图后仍能复制暂存的原件。

| 原生窗口跃迁：已选中接收窗口 | 语音输入：转写结果停在草稿中 |
| --- | --- |
| ![松手前的目标窗口](docs/real-device-qa/images/current-portal-native-selection.png) | ![本地识别后等待手动发送](docs/real-device-qa/images/current-voice-transcribed-draft.png) |

[原生窗口投递与语音输入](docs/real-device-qa/PROGRESS.md#原生窗口投递与语音输入)：松手后才投递；拒绝时不换路。录音取消不改草稿，转写后仍需手动发送。

[登录后保活](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#登录后保活与托盘退出)默认关闭。启用后，关闭窗口不会停止本机引擎。从托盘退出后，下一次会话不再自动启动。外接引擎不受管理。

[回执丢失与跨会话重连](docs/real-device-qa/PROGRESS.md#回执丢失与跨会话重连)：连接恢复后不重复发送。切换会话时，[B 的草稿](docs/real-device-qa/images/current-chat-reconnect-bravo.png)和 [A 的草稿](docs/real-device-qa/images/current-chat-reconnect-alpha.png)分别保留。

</details>

<details>
<summary>已通过完整实机验收的功能</summary>

F001、F002、F003、F004、F005、F006、F007、F008、F009、F010、F011、F012、F013、F014、F015、F016、F017、F018、F019、F020、F021、F022、F023、F024、F025、F026、F027、F028、F029、F030、F031、F032、F033、F034、F035、F036、F037、F038、F039、F040、F041、F042、F043、F044、F045、F046、F047、F048、F049、F050、F051、F052、F053、F054、F055、F056、F057、F058、F059、F060、F061、F062、F063、F064、F065、F066、F067、F068、F069、F070、F071、F072、F073、F074、F075、F076、F077、F078、F079、F080、F081、F082、F083、F084、F085、F086、F087、F088、F089、F090、F091、F092、F093、F094、F095、F096、F097、F098、F099、F100、F101、F102、F103、F104、F105、F106、F107、F108、F109、F110、F112、F113、F114、F115、F116、F117、F118、F119、F120、F121、F123、F124、F125、F126、F127、F128、F129、F130、F131、F133、F134、F135、F136、F137、F138、F139、F140、F141、F142、F143、F144、F145

</details>

## 本地媒体与自动化任务

Linux r6 在处理每个文件前单独确认。[转写、去背景、人声分离的结果与重开原图](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#离线媒体处理与重开) · [图片和音频操作](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#内容工厂与预览)

| 场景 | 浅色 | 深色 |
| --- | --- | --- |
| 去背景 · 逐文件确认 | [![去背景 · 逐文件确认 · 浅色](docs/real-device-qa/images/R177-linux-r6-background-confirm-light.png)](docs/real-device-qa/images/R177-linux-r6-background-confirm-light.png) | [![去背景 · 逐文件确认 · 深色](docs/real-device-qa/images/R177-linux-r6-background-confirm-dark.png)](docs/real-device-qa/images/R177-linux-r6-background-confirm-dark.png) |
| 提取人声 · 逐文件确认 | [![提取人声 · 逐文件确认 · 浅色](docs/real-device-qa/images/R177-linux-r6-vocals-confirm-light.png)](docs/real-device-qa/images/R177-linux-r6-vocals-confirm-light.png) | [![提取人声 · 逐文件确认 · 深色](docs/real-device-qa/images/R177-linux-r6-vocals-confirm-dark.png)](docs/real-device-qa/images/R177-linux-r6-vocals-confirm-dark.png) |
| 删除在途任务前确认 | [![删除在途任务前确认 · 浅色](docs/real-device-qa/images/R177-linux-r6-schedule-delete-light.png)](docs/real-device-qa/images/R177-linux-r6-schedule-delete-light.png) | [![删除在途任务前确认 · 深色](docs/real-device-qa/images/R177-linux-r6-schedule-delete-dark.png)](docs/real-device-qa/images/R177-linux-r6-schedule-delete-dark.png) |

[查看删除任务后保留的普通消息和相邻任务回复](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#会话与自动化任务)

<details>
<summary>历史对照：早期媒体候选与任务删除</summary>

以下为 `a61c5e98` 同包候选 `0.1.0+r129.mediajoin1` 在 Debian 13 独立私有 X11 安装态的原窗，不是 GXDE OS 实机或公开 r2 的新能力。

| 离线模型去背景：逐文件确认 | Demucs 人声分离：逐文件确认 |
| --- | --- |
| ![离线主体模型处理前确认](docs/real-device-qa/images/mediajoin-background-confirm.png) | ![Demucs 分离前确认](docs/real-device-qa/images/mediajoin-vocals-confirm.png) |

候选通过离线模型识别主体去背景，并用 Demucs 分离单/双声道 WAV 人声；[音视频转写预览](docs/real-device-qa/images/mediajoin-transcript-preview.png)与[菜单、结果、缺模型和超限范围](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#离线媒体新同包候选)另列。公开 r2 仍是纯色背景移除与立体声居中提取，不因这组候选图扩大能力。

[确认删除任务](docs/real-device-qa/images/linux-schedule-delete.png)会停止该任务的排队和在途执行，已完成的操作不会撤销。[普通消息和相邻任务的回复仍在](docs/real-device-qa/images/current-schedule-retained.png)。

</details>


<details>
<summary>展开已合入的桌面与跨平台改动</summary>

> [Windows 窗口缩放边缘](https://github.com/jiwangyihao/gxde-aios-v3/commit/cda4a05bcabe8ea437f2b1f173dba7bcb9deafb8)已修正左右、上下宽度不对称；服务器 66 项边界检查和 Win64 交叉构建通过，真实窗口命中待验。
> [传送门全屏恢复](https://github.com/jiwangyihao/gxde-aios-v3/commit/91ae134631fff365340bdf92da518960031b9199)：此前在隔离 X11 和嵌套 GXDE Wayland 测到面板恢复可见，原前台保持焦点。手动隐藏的面板只在明确打开时取焦。[全屏退回最大化时](https://github.com/jiwangyihao/gxde-aios-v3/commit/36ffa6f30fdfbab9f302cff2a1705d6ef1d8288f)，传送门被动显示时保留原前台的键盘焦点；显式打开才接收键盘输入。已在隔离 GXDE Wayland 窗口验证。
> [传送门跨屏](https://github.com/jiwangyihao/gxde-aios-v3/commit/f722a650433af23f3dc629e3602662baf41a077e)：在隔离 X11 上，窗口移过 1×、2× 输出再移回，仍为 520×368 逻辑像素。在 2× 屏保存后，原屏仍在就恢复选位；撤下原屏则在剩余 1× 屏内重开。另在同一 Wayland 输出原地切换 1×/2×，窗口保持 520×268 逻辑像素，两次换倍率后均有新的帧回调。物理显示另验。

> **拖动中跨屏选窗**：在 GXDE OS 的两个 Wayland 输出上，先打开网格再按住拖到副屏，需要配套的 [gxde-wlcom 2.3.9-gxde3 补丁](workspace/gxde-aios-platform/portal-backend/linux/patches/gxde-wlcom-2.3.9-portal-output.patch)。原版只显示起始屏的窗口；仅更新桌面客户端不会改变这个行为。[适用条件与实测](docs/real-device-qa/PROGRESS.md#跨屏拖放账号撤销和文件恢复) · [四张原图](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#原生网格跨屏)
> [传送门记住用户选位](https://github.com/jiwangyihao/gxde-aios-v3/commit/ac5005ef5c91eb9e14172db93298d54f92dcc8a6)：撤下原屏后，传送门在剩余屏幕展开，但不改写用户选定的位置和尺寸。接回原屏并重新打开，已在隔离 Linux/X11 安装窗验证恢复原位。
> **本次 Linux 安装窗对照：**[传送门空窗](https://github.com/jiwangyihao/gxde-aios-v3/commit/0ca8995d41a1a5e5e7ced6a48168f7f53d2852e8)恢复到 420×184；[待办空窗](https://github.com/jiwangyihao/gxde-aios-v3/commit/e6767687e2c25451143c1f726977002a5a5f3262)收至 320×136，默认只显示标题和列表，新增、筛选按需打开。[传送门收到 PNG 后](https://github.com/jiwangyihao/gxde-aios-v3/commit/885b644deb7a0a412ed4e9d39e27ff07a6c1887b)，指针在窗内保持 420×260，移出后收至 320×116；拖源单独退出不会触发收窄，菜单、预览和在途拖动也不会收成闲置窄窗。已与原版两态对照，计数和按钮样式仍有差异。[新增窗与两项列表](https://github.com/jiwangyihao/gxde-aios-v3/commit/a7a5b104869df2b2b43d7d0571bfb38f93997486)已在隔离 Linux/X11 与原版逐态对照：新增窗同为 320×82，两项列表同为 320×144，行距 40 像素。原版新增窗浅色，当前版深色；完成勾和顶栏菜单也有差异。
> [聊天侧栏键盘导航](https://github.com/jiwangyihao/gxde-aios-v3/commit/5b31c8c4d156f50db6a51e5b96ffee8df49f8f08)：在 Linux 安装窗的 34 个会话中，按 End 可聚焦屏外末项，按空格才打开；切到 Code 再返回，仍显示原来选中的会话。[重命名会话](https://github.com/jiwangyihao/gxde-aios-v3/commit/2ce1f8cb96ab2752ed6c065a86c9e106060bcbe6)时，即使两个同名会话交换了位置，确认或取消后，焦点都回到原会话；再按空格只打开它的菜单。
> [传送门本地朗读](https://github.com/jiwangyihao/gxde-aios-v3/commit/00f2b6492ea36b37e1b0f073e9653f13c31c9b71)会先显示预览，点开始才朗读。在隔离 Linux 验收中，按 Esc 或切换聊天宿主仅停止当前朗读，其他播放不受影响。
> [推理强度](https://github.com/jiwangyihao/gxde-aios-v3/commit/8eed20f5b81bd3d9af998545ee36b44b09074c4a)可以恢复为模型默认值。隔离测试中，恢复默认后下一笔请求不再附带强度字段，另一会话的设置保持不变。
> [中转站额度与账期用量](https://github.com/jiwangyihao/gxde-aios-v3/commit/71ebd7e18360640314c02149bffa5cac0a0b07ba)已通过隔离 Linux 整行验收。令牌额度与账号已用金额分开显示；同一账号同时查询只发一次请求，一端取消不影响另一端。
> [原生插件视图](https://github.com/jiwangyihao/gxde-aios-v3/commit/9e1b1f8261859763a861f3fce520109bb7dc8768)：聊天脚注只属于对应回合；旧置顶按钮失效，新按钮只修改当前会话。本次实测为消息尾注和侧栏两个位置。
> [模型上下文窗口覆盖](https://github.com/jiwangyihao/gxde-aios-v3/commit/6897644bb2a48532cfc8bba635c767096c6a62b2)已通过隔离 Linux 验收。按模型设置 88000 后显示该分母，清除后恢复未知；七类非法输入都没有写入或发起推理，输出上限不变。
> [Code 侧栏](https://github.com/jiwangyihao/gxde-aios-v3/commit/2d6b9665dd626e42e5f056bcb179146d56053f64)可打开记忆与技能管理，返回后仍是原会话。[工作区目录选择](https://github.com/jiwangyihao/gxde-aios-v3/commit/05e0da9593a6fb51424f1a14552bde5f8d2cd93d)仅用于已确认共用目录的自有本机宿主，其他宿主仍手填路径。两项已在隔离 Linux/X11 安装窗验证。
> [桌面上下文与费用明细](https://github.com/jiwangyihao/gxde-aios-v3/commit/2987d40dae938463b0a5d33fc8f56ed468c8e798)已通过隔离 Linux 分栏验收。切换会话后，容量、用量、费用估价和钱包各自显示；宿主未报告的金额不当作零，不同币种不混加。
> [DeepSeek 余额查询](https://github.com/jiwangyihao/gxde-aios-v3/commit/6cbfa3f76a24997afae9692e62df3d7e443bc2a5)已通过 Linux 隔离整行验收。有余额、余额为零和查询失败在面板与聊天头部显示一致；换账号后，旧查询的迟到结果不会覆盖新余额。
> [会话置顶](https://github.com/jiwangyihao/gxde-aios-v3/commit/f8c47c3b044abbf50eb148d410fb30219d04ed89)和普通拖排分别保存。在隔离 Linux 双窗验证中，重开宿主和两个窗口后，两边首次显示的顺序一致，不需要手动刷新。
> [聊天主题与材质](https://github.com/jiwangyihao/gxde-aios-v3/commit/24789c1a760f109efff9d9381a88da360c1b10d3)已通过 Linux 隔离整行验收。有合成器时标题和侧栏保持可读；没有合成器时改用不透明底色。重开聊天窗会恢复配色和背景图。
> [聊天图片被拒收时](https://github.com/jiwangyihao/gxde-aios-v3/commit/06ee8c17435dd0a433a07cdb33aea943d72e42a4)，原因只显示、播报一次。回到原会话，文字和图片还在，不会重复播报或重发。
> [传送门全屏恢复](https://github.com/jiwangyihao/gxde-aios-v3/commit/45c79f2024874ae4d44001bccfe9b9082adbee91)：退出全屏时，只恢复被全屏策略收起的面板，不抢前台焦点。手动隐藏的面板保持隐藏，直到再次明确打开。
> [待办菜单](https://github.com/jiwangyihao/gxde-aios-v3/commit/dd6deb2b18b19f0cae5c5f47463492a91fd459ba)：另一窗口替换或更新当前待办时，旧菜单会关闭；松开原按键不会改动同名新项，也不会覆盖较新的修订。
> [提问卡键盘导航](https://github.com/jiwangyihao/gxde-aios-v3/commit/ed9001937f61c611022662c54fcf224fbde106ce)：多行回答框内，Tab 插入制表符，Ctrl+Tab 到下一项，Ctrl+Shift+Tab 回上一项。切换控件保留原文和选区；只有明确提交才发送答案。
> [聊天工作区与正文](https://github.com/jiwangyihao/gxde-aios-v3/commit/106e1e3377bdf472d48c7b156b60609907ae070e)已换用正版 GXTK7 页和内容容器；[传送门长草稿](https://github.com/jiwangyihao/gxde-aios-v3/commit/6ea86fae2e08e4610f023a3e00c3f16a5b0af992)可用常显滚动条拖到末行。两项已在隔离 Linux/X11 验证。 [34 个 GXDE OS 取景场景](docs/real-device-qa/GXDE-VISUAL-BASELINE.md) · [历史图片出处](docs/real-device-qa/GXDE-VISUAL-IMAGES.md)。
> [Linux 全界面控件清单](docs/linux-controls/README.md)：从 349 条用户操作查到实际控件、源码和已验证的状态；清单行数不是换装通过数。
> [菜单回焦与前台设置提示](https://github.com/jiwangyihao/gxde-aios-v3/commit/ea3e0b4c4e4f132a297db200734c18d2bf2e92da)、[深色暂存草稿叠字修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/e3a4f2e5ef0f152e4a4375e146b1f7e5d2bfeddc)已在隔离 Linux 安装窗独立复验。
> [下载替换确认框](https://github.com/jiwangyihao/gxde-aios-v3/commit/b0d49a380f5d736fe98f4b195b2f7f46cfb75e67)已换用正版 GXTK7。默认回车取消，不发请求、不改文件；明确选择替换，才会在完整下载后替换选中的文件。三种操作均通过隔离 Linux 实窗独验。

**20B 已合入：** [形象包搬移修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/d5bd229c9d0a6aef8541ab7337bd3835027d6cda)通过三种发行目录布局验证；[F034 传送门整理](https://github.com/jiwangyihao/gxde-aios-v3/commit/0917718405cd3e334ac4b64ece8dfec28d505694)已在 Linux/X11 整项通过：拖排和批删后，另一端新增的同名条目在冷重开后仍保留。[F125 待办拖排](https://github.com/jiwangyihao/gxde-aios-v3/commit/c3edc36cc2ec4d0daf3027dd56e28bdaf7e00106)在 Linux/X11 双端通过：先提交者生效，陈旧拖动被拒绝；冷重开顺序不变。[Windows 三窗](docs/real-device-qa/PROGRESS.md#windows-11-x64三个原生窗口)Portal 和待办冷读、Chat 同会话收发已在原机验证。

</details>


## VS Code 工作区编辑

在受信任的本机工作区中加载[可选扩展](workspace/gxde-aios-plugins/optional/vscode)，用命令面板执行 **GXDE AIOS: 向工作区提问**。如果 Host 未安装在默认目录，请把 `gxdeAIOS.hostDirectory` 设为包含 `gxde-host-runtime.json` 的安装目录。

多根工作区先选择文件夹，再查看 VS Code 的只读差异。“仅允许一次”只批准当前修改。等状态栏的“GXDE AIOS 正在处理提问”消失后，再次提问可重新选择文件夹。[工作区切换实测](docs/real-device-qa/PROGRESS.md#vs-code-工作区编辑)。

历史实机对照：

![GXDE OS 实机：VS Code 中确认 Cedar-B 工作区 note.txt 的差异](docs/real-device-qa/images/linux-vscode-accepted-preview.png)

## 跨平台完整桌面（0.1.0）

- **Linux amd64 0.1.0 r4 精简版（`0.1.0+r135.slim1`）：** [下载桌面 `.deb`](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0-r4/gxde-aios-desktop_0.1.0%2Br135.slim1_amd64.deb) · [三包安装说明](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0-r4/INSTALL.md) · [校验清单](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0-r4/SHA256SUMS) · [配套依赖、源码与许可](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-linux-amd64-v0.1.0-r4)。项目构建（`Local Build`），非发行版官方包。保留离线转写、去背景和人声分离，不提供浏览器操作或电脑控制。**与 r3 同包名，安装会替换现有桌面，不能并装。**
- **Linux amd64 0.1.0 r3（包内版本 `0.1.0+r129.mediajoin1`）：** [下载桌面 `.deb`](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0-r3/gxde-aios-desktop_0.1.0%2Br129.mediajoin1_amd64.deb) · [校验](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0-r3/gxde-aios-desktop_0.1.0%2Br129.mediajoin1_amd64.deb.sha256) · [四包、对应源码与完整许可](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-linux-amd64-v0.1.0-r3) · [安装／从 r2 升级](docs/real-device-qa/PROGRESS.md#linux-amd64-完整桌面-010)。默认离线 U²-Net + SAM 去背景、Hybrid Demucs 人声分离；Debian 13 / GXDE OS 25.5，Qt 6.8.2 起。
- **Windows x64 0.1.0 r2 精简版：** [下载便携 ZIP](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-windows-x64-v0.1.0-r2/GXDE-AIOS-0.1.0-r2-windows-x64-slim.zip) · [校验清单](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-windows-x64-v0.1.0-r2/SHA256SUMS) · [对应源码](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-windows-x64-v0.1.0-r2/GXDE-AIOS-0.1.0-r2-windows-x64-slim-sources.tar.gz) · [第三方许可](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-windows-x64-v0.1.0-r2/THIRD-PARTY-LICENSES-ADDENDUM.txt)。未签名，不含受管浏览器和电脑控制驱动。系统通知不可用，审批请求仍可在聊天中处理。[安装与实测范围](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-windows-x64-v0.1.0-r2)。
- **Windows x64 完整桌面 0.1.0：** **[下载便携 ZIP](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-windows-x64-v0.1.0/gxde-aios-desktop-0.1.0-windows-x64.zip)** · [SHA-256](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-windows-x64-v0.1.0/gxde-aios-desktop-0.1.0-windows-x64.zip.sha256) · [对应源码](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-windows-x64-v0.1.0/gxde-aios-desktop-0.1.0-windows-x64-source.tar.gz)（未签名，含聊天/传送门/待办与随包 Node/DSH 宿主，[实测与校验](docs/real-device-qa/PROGRESS.md#windows-x64-完整桌面-010) · [20 张实拍](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#windows-x64-完整桌面010)）
- **macOS arm64 0.1.0 r3 精简版：** [下载 ZIP](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-macos-arm64-v0.1.0-r3/GXDE-AIOS-0.1.0-r3-macos-arm64-slim.zip) · [校验清单](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-macos-arm64-v0.1.0-r3/SHA256SUMS) · [对应源码](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-macos-arm64-v0.1.0-r3/GXDE-AIOS-0.1.0-r3-macos-arm64-slim-sources.tar.gz) · [更正后的第三方许可](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-macos-arm64-v0.1.0-r3/THIRD-PARTY-LICENSES-ADDENDUM-CORRECTED.txt)（[单独校验](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-macos-arm64-v0.1.0-r3/THIRD-PARTY-LICENSES-ADDENDUM-CORRECTED.txt.sha256)）。不含受管浏览器和电脑控制驱动。应用仅本地签名，未经 Apple 公证。[安装与实测范围](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-macos-arm64-v0.1.0-r3)。
- **macOS arm64 0.1.0 r2：** [下载完整 ZIP](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-macos-arm64-v0.1.0-r2/GXDE-AIOS-0.1.0-r2-macos-arm64.zip) · [校验](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-macos-arm64-v0.1.0-r2/SHA256SUMS) · [对应源码](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-macos-arm64-v0.1.0-r2/GXDE-AIOS-0.1.0-r2-macos-arm64-sources.tar.gz) · [M5 实测范围](docs/real-device-qa/PROGRESS.md#macos-arm64-完整桌面-010)。部署目标 14.0，实测 macOS 27.2.1。本地签名，未经 Apple 公证。

以下 Windows 和 macOS 原图对应上述早期完整包，非 Linux r6 的跨平台对照。

| Windows 完整桌面：12 DIP 前台毛玻璃 | 同包离线回环：本地 DSH 助手回复 |
| --- | --- |
| ![Windows 完整桌面浅色前台毛玻璃](docs/real-device-qa/images/windows-desktop-chat-light-glass-before.png) | ![Windows 完整桌面回环收发](docs/real-device-qa/images/windows-desktop-chat-loopback-reply.png) |

| macOS 完整桌面：主聊天窗（Metal） | macOS 完整桌面：传送门（Metal） |
| --- | --- |
| ![macOS 完整桌面主聊天窗](docs/real-device-qa/images/macos-desktop-chat.png) | ![macOS 完整桌面传送门](docs/real-device-qa/images/macos-desktop-portal.png) |

## Windows 传送门

窗口跃迁不可用时，传送门会隐藏入口，把整栏留给暂存区。Windows x64 原机上，[保存一次](docs/real-device-qa/images/windows-portal-saved.png)后重开，暂存区仍只有原来的一项。[三张实机截图](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#windows-x64-传送门)

| 保存前 | 冷开后 |
| --- | --- |
| ![空暂存区，没有空置的跃迁栏](docs/real-device-qa/images/windows-portal-availability.png) | ![冷开读回原条目](docs/real-device-qa/images/windows-portal-cold-restart.png) |

## Windows 上的 GXTK7 外观窗口

**[下载 Windows x64 预览版 0.1.1](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gx7-window-windows-x64-v0.1.1/gx7-window-windows-x64.zip)** · [SHA-256](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gx7-window-windows-x64-v0.1.1/gx7-window-windows-x64.zip.sha256) · [对应源码](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gx7-window-windows-x64-v0.1.1/gx7-window-windows-0.1.1-source.tar.gz)

完整解压后运行 `bin/gx7-window.exe`。这是独立外观窗口，不含聊天和传送门。

**默认 12 DIP 和小圆角 8 DIP 都能使用前台毛玻璃。** 在所测 Windows 11 设备上，反转窗后的色带，窗内色彩随之交换，白色斜纹被模糊。关闭毛玻璃或将窗口切到后台时，背景恢复不透明。[前后台实拍](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#windows-x64-外观窗口) · [校验与运行](docs/real-device-qa/PROGRESS.md#windows-x64-外观窗口)

| 12 DIP，前台毛玻璃 | 同一窗口，反转底板色带 |
| --- | --- |
| ![前台毛玻璃，左青右紫](docs/real-device-qa/images/windows-gx7-foreground-requested-12.png) | ![底板换色后，左紫右青](docs/real-device-qa/images/windows-gx7-foreground-glass-12-after.png) |

## macOS 上的 GXTK7 外观窗口

**[下载 macOS arm64 预览版 0.1.0](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gx7-window-macos-arm64-v0.1.0/gx7-window-macos-arm64.zip)** · [SHA-256](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gx7-window-macos-arm64-v0.1.0/gx7-window-macos-arm64.zip.sha256) · [对应源码](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gx7-window-macos-arm64-v0.1.0/gx7-window-0.1.0-source.tar.gz)

这是独立外观窗口，不含聊天和传送门。使用本地临时签名，未经 Apple 公证。

打开毛玻璃后，背景色带透入窗口，细斜纹变得模糊。关闭开关或遇到遮罩冲突时，窗口恢复不透明。[八张实拍](docs/real-device-qa/GXDE-VISUAL-IMAGES.md#macos-arm64-外观窗口) · [独立窗口的打包与运行](docs/real-device-qa/PROGRESS.md#macos-arm64-外观窗口)

![Mac 上的独立 GXTK7 窗口，毛玻璃开启，圆角 12 DIP](docs/real-device-qa/images/macos-gx7-glass-12.png)

## 六个工作面

1. **风格与原版对照：** 首页、聊天、设置、待办和传送门按同一页面状态比较。[逐页验收记录](docs/real-device-qa/PROGRESS.md)区分已目检的画面与仍待同机复验的操作。
2. **桌面交互：** 原生菜单/页签、附件预览、托盘/窗口恢复、图表与面板回执已合入。本轮另合入历史阅读位置、通知生命周期、下载取消保原件、编辑冲突保稿、窄表逐行可读、窄窗可读的“问问小埃同学”及草稿投递、引擎归属和操作未提交提示、中英保存提示：回执未知保留原稿，刷新只读不重发、会话同步不再误报断线，已填回答须明确提交。 在 Linux/X11 的数据目录设置中，可以用 Ctrl+A、Ctrl+C 复制完整路径，包括启动时固定的目录。 私有 Linux/X11 中，聊天窗口正式发题一次，窗口和两种会话历史读法均得到同一份 60 字节回复。 归档正文翻页后，按 Tab 可读当前页的详情；回到列表仍选中原会话。 私有 Linux/X11 下，费用与余额可用键盘翻到末行；只有显式点击才查询，失败后不再显示旧金额。 关于页支持键盘翻阅、复制；滚到视口外的链接不会被空格误触。 朗读预览在浅、深色矮窗都能翻页和复制末行，关闭后可从原入口重开。 [F005 会话批删](https://github.com/jiwangyihao/gxde-aios-v3/commit/03a2bc8ff0d5d7887da139869da86c08cc5224a9)已在 Linux 服务器安装窗验证：空闲会话删除成功，活动会话被拒后仍可继续；原机批删另验。[F050 待办](https://github.com/jiwangyihao/gxde-aios-v3/commit/201455d5b31f6ba57505bf2087c822aa3b001ea1)在 Linux/X11 整项通过：另一端拿旧版本删除时，已勾选的条目仍保留完成态；新窗口读回同一条目和版本。许可长文可键盘翻页，附件预览关闭后返回原按钮。待办筛选展开后，中英两种界面都能从辅助接口读出三个选项及已选项；方向键只移高亮，确认才改变筛选。以上均在服务器私有 X11 验证。服务器私有 X11 的聊天窗口已验证：原版和编辑版正文都可按页阅读，复制全文或末行都保留原文，不带界面标签。冷启动后仍选中编辑版；阅读中有历史查询，但未生成新回复或创建分支。 [Linux 服务器实窗聊天](docs/real-device-qa/PROGRESS.md#服务器实窗聊天从发送到完整回复)：通过正式 DSH 发送一次，真实模型的完整短答已在同一窗口读回。 另一次 Linux 正式 Host 认证会话中，历史和等待接口读回了同一条完整回复。原机菜单、热插拔及关闭/重开仍缺复验。`140db40` 合并态 Todo 隔离旅程 **35/35**（11 POST：9 接受、2 业务拒绝），不晋升 F050 整行或原机通过。
3. **五批清理（已合入及残余）：**
   - [模型/账务：删重复路由、目录和账本；保留官方 DSH 与轻量余额，未配置不算零 · `126717f`](https://github.com/jiwangyihao/gxde-aios-v3/commit/126717f300869da9e2b1995569cadc1eb0a8c44e)。
   - [Qt 插件接口：保留三个实际子入口；生产插件六位置与隔离/降级仍待验 · `066dc0c`](https://github.com/jiwangyihao/gxde-aios-v3/commit/066dc0c09bbf31f941482d5c01f5f6819bc28d51)。
   - [搜索：删自建通道、保留官方抓取；旧缓存须用 -UGXDE\_TEST\_FETCH\_SOURCE\_HOST 重配 · `3c560b3`](https://github.com/jiwangyihao/gxde-aios-v3/commit/3c560b3e6fdd8b6943a1f83f43ce1cb71b404103)。
   - [Portal 窗口偏好：保留未知几何字段；原机工作区/热插拔仍待验 · `c8f8c69`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c8f8c69e6fba6dbbf9b19d6aedc3981bd8ce387e)。
   - [待办写源回归：只改测试；未提交草稿跨进程恢复未承诺 · `4c59615`](https://github.com/jiwangyihao/gxde-aios-v3/commit/4c596156a03ac4fbf0d1bc96dc4e3db04ce4c885)。
4. **三端打包：**
   - **Linux：** [正式安装包](docs/real-device-qa/PROGRESS.md#linux-amd64-完整桌面-010)使用独立电脑控制组件。已验普通用户启动随包宿主、三入口、合成收发、冷开读回与从菜单退出。卸载桌面后，单独安装的安全中心仍可使用。
   - **Windows：** [x64 便携包](docs/real-device-qa/PROGRESS.md#windows-x64-完整桌面-010)已验证随包宿主、聊天与冷读、传送门、待办和退出。[原生网格正向选择和激活](docs/real-device-qa/PROGRESS.md#windows-传送门与窗口跃迁)尚未实测。
   - **macOS：** [Apple 芯片完整桌面](docs/real-device-qa/PROGRESS.md#macos-原生首窗与完整桌面复验)在 M5 上能正常上屏，原生命中测试及三入口转发通过。前台真实点按、Developer ID 签名和公证待验。
5. **官方 DSH + 浏览器：** 模型、账号、会话、审批与代理任务交给官方 DSH；个人 Todo 仍由专用插件单写。`dsh-base` 与两个官方浏览器插件均为 **0.2.2-rc.1**，Playwright MCP **0.0.80**；浏览器默认关闭、显式启用隔离无头 Chromium，不接管已有浏览器，导航/快照不逐次弹审批。F111 取消的是独立浏览器子代理，不是官方工具。
6. **8 项新增能力（N01–N08，不计入上表）：**

| 能力 | 已做 / 当前验收层级 | 剩余 / 结论边界 |
| --- | --- | --- |
| N01 · 纯 Qt 6/QML，不依赖 WebEngine 的轻量主窗 | [同机冷启动与 RSS](docs/real-device-qa/N01-COLD-START.md)：新版减少主窗内存，首帧仍慢于旧版。按需加载设置的候选进一步减少首帧耗时，但首次打开设置变慢。Ctrl+, 打开设置后可返回原草稿继续输入。 | 复测限于 Linux 候选，未覆盖其他系统或后续修正版的性能。 |
| N02 · 多会话并发与断线恢复 | [双宿主断网](docs/real-device-qa/PROGRESS.md#双宿主断网与恢复)和[分别重启](docs/real-device-qa/PROGRESS.md#双宿主分别重启)已在 GXDE OS 实测。重连保留各自的审批和草稿；重启恢复历史，不重发、不重复结算。 | 未决操作按中断处理，不自动续跑；其他平台另验。 |
| N03 · 无损多模态与本地/模型能力标识 | **通过（限定范围）**：隔离 Linux/X11 原图跨窗、重开、草稿与显式发送；接收字节、类型、次序和来源已核对。 | 既定本地图文范围已通过；公网模型、其他 OS、通用 OCR/文档解析不在此结论内。 |
| N04 · 内置远端配对、会话接续、双端审批 | [桌面宿主恢复及自身授权撤销](docs/real-device-qa/PROGRESS.md#手机配对与撤销的验证范围)已验。两个测试客户端竞争时，同一事件只结算一次。 | 官方最小 Server 不支持扫码接口，仍缺真实手机配对、接续和关系撤销。 |
| N05 · 声明式 UI、六位置和可选隔离扩展 | [六个生产扩展位](docs/real-device-qa/PROGRESS.md#六个原生扩展位)在 GXDE OS 实测通过。顶栏、输入区、设置、侧栏、悬浮面板可交互，消息尾注只读。已验会话隔离、停用和断线撤回、重连恢复、旧修订拒绝。 | 不外推任意社区插件、独立网页隔离或其他平台。 |
| N06 · Computer Use 本地确认、有限租约、撤销和物理急停 | [Linux 1.1.0](https://github.com/jiwangyihao/dsh-computer-use-gxde/releases/tag/v1.1.0) 已验 X11 组合键、KWin 急停、Wayland 单窗授权与撤销、AT-SPI 读写及拒绝。Windows 复用 DSH 官方后端，在[本地保护接入层](workspace/gxde-aios-platform/windows-consent/)校验明确同意、限时限窗租约、到期/主动撤销拒绝和在途急停。 | Windows 不要求 OS grant/revoke；旧会话拒绝、调用成功或终止进程均不是急停证据。本地人作同意与物理急停仍须原机验真；M5 的辅助功能和录屏授权另验。 |
| N07 · 独立平台层与三端一致性 | [三端完整桌面](#跨平台完整桌面010)均有安装件、源码及校验文件。Linux 已验三入口和普通用户冷开，Windows 已验 12 DIP 前台材质和回退，Mac 已验三入口、宿主回环及原生窗口命中。 | Windows 网格正向选窗、M5 真实点按和三端同状态视觉对照仍待验。 |
| N08 · 可插拔静态形象、逐作品署名、关闭和缺包 | [GXDE OS 实机通过](docs/real-device-qa/PROGRESS.md#星小火选装包)。星小火按需安装，随配色切换作品和署名；支持复制许可、隐藏并记住选择。缺少署名时不显示，同版本覆盖后可恢复。卸载保留用户设置和其他形象包。 | 仅限[已列明的两幅作品](workspace/mascot-packs/spark.sparky/licenses/ATTRIBUTION.txt)。其他作品及 Windows、macOS 选装实测不在本次范围。 |
N03 公开源码核对点：[真实模型接收端的字节/来源断言](https://github.com/jiwangyihao/gxde-aios-v3/blob/9cc6a1bbb724191f61f4a6ad367418df08e4140c/workspace/gxde-aios-desktop/tests/attachments/verify.py#L78-L113)、[仅本机预览提示](https://github.com/jiwangyihao/gxde-aios-v3/blob/9cc6a1bbb724191f61f4a6ad367418df08e4140c/workspace/gxde-aios-desktop/qml/AttachmentPreviewDialog.qml#L58-L64)、[明确发送边界](https://github.com/jiwangyihao/gxde-aios-v3/blob/9cc6a1bbb724191f61f4a6ad367418df08e4140c/workspace/gxde-aios-desktop/qml/ChatComposer.qml#L193-L197)。源码可审计，不公开私有原始收件或截图。

[查看 main 最新合入记录](https://github.com/jiwangyihao/gxde-aios-v3/commits/main/)

## 发布前 TODO
- 优先完成 GXDE OS 本土控件清单，逐页核对菜单、长文、反馈、文件确认和焦点；用同版真机实拍验收。
- 按[当前实拍与待补状态](docs/real-device-qa/GXDE-VISUAL-IMAGES.md)补拍改版后的同状态原窗；另按[缺陷与功能记录](docs/real-device-qa/PROGRESS.md)复验设置页签截断（W9-LNX-005）、传送门首图出屏（W9-LNX-006）和原生菜单。
- 补齐断线和宿主重启后的会话恢复、手机配对与撤销、非 Linux 官方电脑控制后端的系统授权实测。
- 完成三端升级卸载与安装器，补 macOS Developer ID 签名、公证及设备所有人前台点击复验。

## 文件导航

- [历史逐项验收矩阵](workspace/contracts/COVERAGE_MATRIX.json)：架构归属、合入/隔离/真机层级、剩余项及历史证据，不代表本轮复核进度。
- [原机照片与缺陷](docs/real-device-qa/PROGRESS.md)：实际操作、平台和候选版本的边界。
- [共享契约](workspace/contracts/) · [桌面交互](workspace/gxde-aios-desktop/) · [功能插件](workspace/gxde-aios-plugins/) · [平台适配](workspace/gxde-aios-platform/)。

## 官方 DSH 发行入口

从仓库根目录开始，需要 Bun；构建桌面还需 Qt 6 开发环境与 CMake。下列命令安装锁定依赖、编译运行时插件，再启动官方 DSH `web` profile。最后一条命令常驻，安装桌面时请另开终端。

```sh
cd workspace/gxde-aios-plugins
bun install --frozen-lockfile
export PATH="$PWD/node_modules/node/bin:$PATH"
node scripts/prepare-contracts.mjs
node node_modules/typescript/bin/tsc -b packages/plugin-kit packages/workspace packages/portal packages/todo packages/balance
node scripts/start-host.mjs web --no-open --host 127.0.0.1 --port 0
```

将宿主返回的启动链接填入 Qt 连接设置；链接含原生 DSH 认证，按凭据保管，不公开粘贴。开发构建可配置受信任的绝对路径 `GXDE_DSH_NODE`、`GXDE_DSH_CLI`；受管安装只使用安装件内的引擎，缺依赖不回退到环境变量或 PATH。需要的扩展在 Qt 设置中启用，再打开对应面板。

**迁移本机配置**：在上述插件源码目录运行 `node scripts/legacy-migrate.mjs profile import profiles.json`。例如 `{"profiles":[{"name":"reader","sandbox":"read-only"},{"name":"writer","sandbox":"workspace-write"}]}`。省略 `sandbox` 时使用部署默认值。若本机不能落实要求，跳过该项而不降低隔离级别；同名配置不覆盖。部分完成时退出码为 `3`，逐项原因见 `skipped`。

**可选 A2A 纯文本插件（默认关闭）**：将 [a2a-text](workspace/gxde-aios-plugins/optional/a2a-text/) 放在宿主安装目录外的固定位置，在该目录运行 `npm ci --ignore-scripts --workspaces=false`。用已配置 pnpm 的 DSH 插件管理器安装该目录的绝对路径。选择组合包不会自动启动监听；需另行启用其中的 `gxde-a2a-text` 条目。启动宿主前设置 `GXDE_A2A_PORT`（1024–65535）、已配置的 `GXDE_A2A_PROVIDER` 和 `GXDE_A2A_MODEL`，并通过环境私下提供独立的 `GXDE_A2A_TOKEN`（24–256 位 URL 安全字符）。

仅监听 `127.0.0.1`。在插件目录运行 `node client.mjs card http://127.0.0.1:$GXDE_A2A_PORT 'GXDE A2A Text'` 查看名片；把 `card` 换成 `send`，从标准输入送入纯文本，客户端需持有同一对端令牌。每个身份同时只接受一笔任务，不提供工具调用或跨重启任务存储。停用条目可停止监听；不再使用时从插件管理器移除组合包，再清理外部目录。若宿主提示需要重启，以重启后的实际状态为准。

需要在会话中委派文本时，另启用默认关闭的 `gxde-a2a-client`。在 `GXDE_A2A_REMOTES` 中按别名配置本机对端地址 `origin`、名称 `agentName`、令牌环境变量名 `tokenEnv` 和允许使用的会话编号 `sessionIds`。每次调用独立授权，取消只影响选定任务。

**QwenCloud Standard（显式配置）**：在 `workspace/gxde-aios-plugins` 运行 `node examples/qwencloud-standard/configure.mjs cn-qianwenai > standard.patch.json`（国际区用 `intl-qwencloud`），再用 `node scripts/start-host.mjs web --no-open --host 127.0.0.1 --port 0 --patch standard.patch.json` 加载。生成文件只声明普通区域端点、模型和凭据引用，不含密钥。通过宿主凭据设置单独配置 `QWENCLOUD_API_KEY`；Token Plan 使用自己的端点和凭据。Standard 不是随包内置预设，声明的模型不代表账号权益。只核对两区生成结果、不启动宿主：`node --test examples/qwencloud-standard/configure.test.mjs`。

Standard 的 `qwen3.7-plus` 以实际请求端点、派发时间及单次完整输入量匹配[中国区原价](https://platform.qianwenai.com/docs/developer-guides/getting-started/model-prices)或[新加坡原价](https://docs.qwencloud.com/developer-guides/getting-started/model-prices)。新加坡同一地址可对应两种工作区；仅在已确认账户范围时，在 `providers["qwencloud-standard"]` 中设置 `qwencloudWorkspaceScope` 为 `international` 或 `global`，换账户时须同时更新或清除。这个字段只用于估价，不会更改端点、权限或工作区。参考价按每百万 tokens 记原币，不换汇；没有可适用的价、范围或完整用量时不估算。2026-12-11 核对的原价仅用于核对时刻至当天 UTC 结束的普通实时推理估算，不推定供应商生效日、促销、免费额度或实付。宿主在同一会话用量记录中分别保存估价与源方实报金额；缓存创建总数与时长分项矛盾、缺失必要总数或涉及未核价时长时，不写估价。冷读不按现价改写原记录。

**配置模型 API 账号：** 以宿主所有者身份连接，在「工作台设置 → 模型请求 → 模型账号」添加 OpenAI 兼容服务的名称、地址、模型标识和 API 密钥。编辑时留空密钥会保留原值；更换服务地址需重新输入密钥。仅选中账号不会改变路由；「设为默认」用于新会话，已有会话保留原来的账号。只能删除非默认账号，删除不会清除聊天记录。

「导出账号配置」生成 DSH 可用 `--patch` 加载的账号路由文件：保留服务地址、模型标识和凭据引用，不含密钥；目标宿主需要自行配置凭据。文件仍包含账号名称和服务地址，请按私有配置保管。「撤销凭据」只撤销当前宿主上所选账号的凭据，不删除账号或聊天，也不吊销供应商端的密钥。

固定运行时为 `@deepseek-ai/dsh-base@0.2.2-rc.1`。浏览器默认关闭；显式运行 `node scripts/start-host.mjs web --browser-use` 才装载 `@deepseek-ai/dsh-browser-use` 与 `@deepseek-ai/dsh-experimental-browser-use-playwright-mcp`（均为 `0.2.2-rc.1`，MCP 为 `0.0.80`）。它只启动隔离无头 Chromium，不接管已有浏览器；可用原生 `--patch <文件>` 配置路径，缺件报错、不换后端。该固定后端的导航/快照不逐次弹审批；启用前须接受官方宿主认证及工具权限边界，不能把启用当作某次操作获批。

百炼预设的[来源与本地改编说明](workspace/gxde-aios-plugins/packages/workspace/NOTICE-alibaba-presets.txt)、[原始 Apache-2.0 许可证](workspace/gxde-aios-plugins/packages/workspace/LICENSE-alibaba-presets.txt)和[原始上游 NOTICE](workspace/gxde-aios-plugins/packages/workspace/NOTICE-alibaba-presets-upstream.txt)随源码、桌面安装件及宿主包一同提供。

### 安装受管运行时（Linux）

先完成上面的依赖安装和插件编译。在使用正版聊天窗的 Linux 构建上，Qt 还需能找到 `qml6-module-qtquick-controls-gxde` 和 `libgxde-bernese-qt6-0`。使用源码构建的 SDK 时，`QML_IMPORT_PATH` 指向含 `QtQuick/Controls/Gxde` 的目录，动态加载器须能找到同一前缀的 Bernese 库。确认依赖后另开终端，选择新建或空的目录安装。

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

运行安装件时可将 `--chat` 换为 `--portal` 或 `--todo`。`PREFIX`/`DESTDIR` 可定制；运行时位于相对的 `libexec/gxde-aios/host`，随整个前缀搬移。安装件仍需要本平台 Qt 系统运行库。省略 `--browser-cache` 可准备无 Chromium 的宿主，但显式启用浏览器会因缺件失败。

同一安装前缀的 `bin/gxde-aios-cli tui` 使用随包的 [dsh-TUI](https://github.com/ccch1mneyyy/dsh-TUI) 和独立的 `gxde-aios-tui` 配置。输入和输出都须连接终端，输入 `/quit` 退出。以短横线开头的正文放在 `--` 后；管道或单次任务使用 `bin/gxde-aios-cli headless`，参数和退出码遵循 DSH。原创素材清单和许可位于宿主的 `node_modules/@deepseek-harness-tui/dsh-tui/terminal-art.json` 和同目录的 `assets/terminal-art/LICENSE`。

Qt 中先勾选“本次启用隔离浏览器工具”，再启动桌面管理的本机引擎；运行中不能改选，主动重启沿用选择，重启桌面后默认为关闭。“停止本机引擎”只释放本桌面创建的宿主资源。聊天的“停止”仅取消当前任务：保留草稿，等待取消确认后才能明确发送下一条；不会撤销已完成的工具动作或删除已有结果。

### Linux x64 受限命令扩展

需要此功能时，把 `--restricted-commands` 加到上面的 `package-host.mjs` 打包命令。普通安装件和其他平台默认不编译、不安装该解释器。在支持的受管 Host 目录中使用 `node_modules/node/bin/node`（下文记作 `node`），运行 `node scripts/start-host.mjs web --restricted-extensions`；省略启动开关时不恢复受限命令，也不开管理入口。这不会启用 pnpm、市场安装、MCP 或第三方 JavaScript。原有受信 Cordis 插件不在此权限边界内。

只接受 `gxde.restricted-command.v1` JSON 文件。例如将以下内容保存为 `notes.json`：

```json
{"format":"gxde.restricted-command.v1","id":"org.example.notes","version":"1.0.0","commands":[{"name":"read-note","op":"read","resource":"note"}]}
```

在同一用户、同一 `DSH_HOME` 的另一个终端运行 `node scripts/start-host.mjs extension install notes.json`。安装时不激活、不授予权限；从回执复制完整 `digest`。管理套接字默认在该专用状态目录内；路径过长时，宿主与 CLI 必须使用同一已存在、仅当前用户可访问的短 `XDG_RUNTIME_DIR`。示例：

```sh
node scripts/start-host.mjs extension enable org.example.notes "$digest"
scratch=$(mktemp -d /dev/shm/gxde-notes-XXXXXXXX)  # 新建属于当前用户的 0700 目录
printf '%s\n' '待阅读的便笺' > "$scratch/note.txt"
node scripts/start-host.mjs extension grant org.example.notes "$digest" read note "$scratch/note.txt"
node scripts/start-host.mjs extension revoke org.example.notes "$digest" read note
node scripts/start-host.mjs extension disable org.example.notes "$digest"
```

包声明的命令始终以 `/gxext-` 前缀出现：`read-note` 实际是 `/gxext-read-note`；一个包声明 `model` 得到 `/gxext-model`，不会替换客户端自己的 `/model`。两个受限包声明同名时，后启用的一方失败，其已注册的名字全部回滚。写命令在菜单里只选入输入框，必须输入非空文本并提交才写文件；不接受附件，也不会因为只选菜单或提交空参数而清空文件。

`text` 返回声明的 `value`；`read`/`write` 作用于明确授权的已有普通文件；`get` 只访问获准的完整 HTTP(S) 数值 IP URL，不跟随跳转。未授权返回 `F107_DENIED`。管理命令 `list` 列出启用状态、摘要和权限；`remove ID SHA256` 卸载。修改包内容或重新安装后须重新启用、授权。

文件授权只接受经内核验证的独立 `tmpfs`：在 `/dev/shm` 或 `/tmp` 的真实 tmpfs 根下，由当前用户的私有目录保存的已有普通文件，不跨挂载或符号链接。磁盘上的普通 `/tmp`、ext4、overlay、FUSE、NFS 和不能确认的后端均不按文件权限处理，授予时返回 `F107_BACKEND`。`tmpfs` 是文件授权的存储边界，不是所有 I/O 必在若干秒内完成的保证。

旧版本已保存的文件授权缺少启动标识和挂载身份，升级时只清除这类授权，不按旧路径重新授予；包、启用状态和 URL 授权保留。请核对文件后重新 `grant`。同一主机进程重启可复用仍匹配的文件授权；系统重启、挂载或文件身份改变后须重新授权。

撤销先禁止该包继续访问，再等待已发出的操作实际结束。收到成功回执才表示该次撤销已处理完毕；客户端超时或断线不是成功。等待期间不排队自动重新启用，同包并发管理返回 `F107_BUSY`。其他包的管理不必为此等待。

不同会话、不同包写入同一获准文件时，通过系统 `flock` 按实际文件身份协调读写。写操作持锁直至全部字节写入且截断完成；排队期间被撤权的操作在获锁后不能写。锁工具缺失或无法确认时拒绝文件操作。这里不承诺磁盘故障或进程崩溃时回滚，也不能约束不使用这些锁的其他应用。

干净停机后只恢复同一内容版本仍有效的启用状态及授权；若上次未完成安全落盘或异常退出，保守清除启用和授权，须由本机用户重新授权、启用。相同命令名仍由 DSH 原生注册表裁决，冲突不会替换已有命令。

管理通道只供本机账户使用，不是模型工具。解释器是安装件固定的静态 ELF，只在普通用户的独立进程中运行。它在接触包数据前关闭额外描述符、禁止提权，安装只允许标准输入读取、标准输出写入及退出的 Linux seccomp 过滤器。宿主验证进程身份和过滤生效后才交付命令；缺能力、身份不符或验证失败时不激活，也没有宿主进程内后备路径。运行端不需要编译器。

启用该功能的安装件在 `scripts/restricted-worker-build/` 附带解释器的源文件、唯一链接目标文件、链接映射、`provenance.json`、`LEGAL.json` 和 `REBUILD.txt`。可以在副本中从目标文件重链接，也可以用记录的工具和参数从源文件重建，分别与清单中的 SHA-256 比较。这组材料只说明该解释器，不替代 Host 其余依赖的通知或发行授权。

## 开发与验收

从 `main` 开分支，按功能或修复提交。开发分支不改仓根 README 和覆盖矩阵。合并负责人用 `git merge` 合入已验收的分支，按管理台账更新 `workspace/contracts/progress_readme.py` 中的本轮快照，运行一次 `python3 workspace/contracts/progress_readme.py` 同步进度，再推送 `main`。[历史矩阵](workspace/contracts/COVERAGE_MATRIX.json)仅用于生成历史验收表。

实拍标注受测版本。公开仓不收凭据、私有日志、运行产物或未获再发行许可的素材。
