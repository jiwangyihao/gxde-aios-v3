# 实机与视觉验收进度

| 功能验收口径 | 通过项 | [F132 跨屏拖放](#跨屏拖放账号撤销和文件恢复) |
| --- | --- | --- |
| 实体设备 | **143/144** | 尚未在两台物理显示器的扩展模式下验证同一次拖动跨屏重排并收件。 |
| 含嵌套双输出 | **144/144** | 使用带补丁的合成器，在私有 Wayland 会话的两个嵌套输出上通过。 |

两种口径只在 F132 上有差异。F111 已取消，不计入分母。原版视觉对照另计，通过 4/4 组。[逐项矩阵](../../workspace/contracts/COVERAGE_MATRIX.json) · [四组目检表](GXDE-VISUAL-BASELINE.md) · [实机图库](GXDE-VISUAL-IMAGES.md)。

**当前图库收录 256 张截图（GXDE OS 137 张、Windows 39 张、macOS 11 张、Debian 13 隔离桌面 48 张、Ubuntu 26.04 私有 X11 13 张、Qt 离屏 8 张）。** [数据目录反馈（隔离）](GXDE-VISUAL-IMAGES.md#设置数据目录反馈隔离) · [聊天输入框（隔离）](GXDE-VISUAL-IMAGES.md#聊天输入框隔离) · [冷启动和设置窗口](GXDE-VISUAL-IMAGES.md#聊天冷启动与设置窗口) · r2 中文聊天思考展开（[浅色](GXDE-VISUAL-IMAGES.md#普通聊天浅色无壁纸思考展开) / [深色](GXDE-VISUAL-IMAGES.md#普通聊天深色无壁纸思考展开)） · [r2 更多菜单与 Code 折叠态](GXDE-VISUAL-IMAGES.md#首页主聊天与菜单) · [r2 Code 提问卡：已选待提交](GXDE-VISUAL-IMAGES.md#code-提问卡已选待提交) · [后台审批与窗口跃迁通知（隔离）](GXDE-VISUAL-IMAGES.md#后台审批与窗口跃迁通知) · [Windows 双版通知说明](GXDE-VISUAL-IMAGES.md#windows-x64-桌面集成通知说明) · [macOS 完整版通知说明](GXDE-VISUAL-IMAGES.md#macos-arm64-桌面集成通知说明) · [本机引擎两项工具（隔离）](GXDE-VISUAL-IMAGES.md#设置本机引擎的两项工具) · [r2 简体中文引擎连接](GXDE-VISUAL-IMAGES.md#设置引擎连接简体中文) · [简体中文桌面集成](GXDE-VISUAL-IMAGES.md#设置桌面集成简体中文) · [简体中文社区扩展](GXDE-VISUAL-IMAGES.md#设置社区扩展简体中文) · [浅色模型账号列表及待补状态](GXDE-VISUAL-IMAGES.md#设置模型账号列表与待补状态) · [浅深色搜索授权（合成预置）](GXDE-VISUAL-IMAGES.md#设置搜索授权合成预置) · [离线媒体新同包候选](GXDE-VISUAL-IMAGES.md#离线媒体新同包候选) · [Windows 本地限窗同意窗与结论边界](GXDE-VISUAL-IMAGES.md#windows-本地限窗同意窗)。

Linux `0.1.0-r2`（`c6029449`）的这 12 张 GXDE OS 私有 X11 原图包括六张聊天与菜单图、六张设置图。浅深色聊天均为无壁纸的合成历史，思考展开，工具卡收起，未打开分支菜单，未发起新推理或执行工具。更多菜单只展示左下位置与五项动作；Code 首卡内部“状态未知”、两卡头仍进行中，不等于业务完成、工具结算或真实授权。Code 提问卡仅点选一次合成单选题的「自然观察」，状态为「待提交」，未提交答案、未授权。

r2 引擎连接原窗显示已登录 DSH、本机引擎已连接。[新版的两项工具](#本机引擎的两项工具)另作隔离验证。桌面集成使用独立数据目录，未登录本机 DSH。社区扩展未连接服务器，网页扩展和形象显示均关闭。后两场均未启动 Host，未操作开关。三张中文原窗不覆盖其他设置分区、`fr_CA` 回退或窄窗。浅色账号列表只展示两条合成账号已读取。浅深色搜索授权原窗中的「搜索密钥已保存」均来自合成预置，不是实际保存或授权的结果。沿用、未配置、移除确认和实际保存反馈仍缺图；重试和批删等缺态不变，不新增功能实机通过。

## 跨平台完整桌面（0.1.0）

以下为包含聊天、传送门、待办和随包 Node/DSH 宿主的完整桌面包（基于正版 GXTK7/Bernese），与下方仅含单窗的 `gx7-window` SDK 示例分开交付。

### Linux amd64 完整桌面 0.1.0

**当前正式发行 r3，桌面包内版本 `0.1.0+r129.mediajoin1`。** 随包提供音视频转写、U²-Net + SAM 纹理图去背景和 Hybrid Demucs v3 人声分离，替代 r2 的边色与居中算法；人声支持单声道或非居中录音。权重和 Demucs CPU wheel 随包提供，处理不联网、首次启动不下载。暂存区单选文件，展开「内容工厂 → 更多操作」并逐文件确认；结果另存、保留原件，取消或超限不保存未完成结果。分割仍可能留有边缘，分离可能漏音或失真，请预览结果。

Debian 13 / GXDE OS 25.5，Qt 6.8.2 起，CPython 3.13、ONNX Runtime 1.21.0（Debian API 显示 `1.21`）。在空目录中下载[桌面包](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0-r3/gxde-aios-desktop_0.1.0%2Br129.mediajoin1_amd64.deb)、[独立控制包](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0-r3/gxde-computer-use_1.1.0_amd64.deb)、[GXTK7](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0-r3/qml6-module-qtquick-controls-gxde_0.1.4-4_amd64.deb)、[Bernese](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0-r3/libgxde-bernese-qt6-0_1.0.3-gxde6_amd64.deb)，以及[发布页](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-linux-amd64-v0.1.0-r3)对应的四个 `.deb.sha256`。对应源码、完整许可和模型／wheel 溯源同页提供，全部附件的摘要见 [SHA256SUMS](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0-r3/SHA256SUMS)。

```sh
sha256sum -c --strict ./*.deb.sha256
sudo apt install --no-install-recommends ./*.deb
```

已有 r2 可用同一 APT 命令直接升级，无需卸载或清除配置；实际 Debian 版本 `0.1.0+r129.mediajoin1` 高于 `0.1.0-r2`，[r2 原发行](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-linux-amd64-v0.1.0-r2)保持不变。安装目录不要混放旧桌面包，也不要降级已有更新的配套依赖。APT 须能取得 `Depends` 指定的系统包；离线安装前需备齐这些系统包，不能把「离线处理」误作无需安装依赖。图像 CPU 推理建议至少有 6 GiB 可用内存；具体格式和上限见[媒体处理说明](../../workspace/gxde-aios-desktop/packaging/linux/README.md#portal-本地媒体处理组件)。

本发行对应[源码 `a61c5e98`](https://github.com/jiwangyihao/gxde-aios-v3/commit/a61c5e983db0befe0ff2449136c548859eb0110f)。已从公开链接重新下载全部附件并核同摘要，在私有 Debian 13 用真 APT 从 r2 直升。普通用户断网的五个实装 Portal 场景使用测试宿主，核对纹理图去背景、非居中人声分离、音视频转写，以及原件保留、取消和超限拒绝；这组窗口与处理器证据不替代真实 Host 验收。

另从空配置经正式桌面界面启动真实随包 Node/DSH Host，在同一公开下载件的安装上，以普通用户、断网的正式 Portal 实际完成纹理图去背景和非居中人声分离。两项输出由真实 Host 持久化，并通过「复制原件」取回核同摘要；原件保留，桌面菜单退出后 Host 自然退出、监听释放。两组均为私有安装环境验真，不扩大为物理设备验收。

从应用菜单启动聊天、传送门或待办。在「设置 → 引擎连接」启动本机引擎。[r2 源码 `c6029449`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c60294494f940786fead149da3264699e2b98656) 对应的桌面包在 Debian 13 上由普通用户完成本地回环收发。首次发送分别产生聊天和会话标题请求，冷开读回没有重发。两轮从菜单退出，桌面和自启宿主均已退出，监听端口释放。[构建与卸载](../../workspace/gxde-aios-desktop/packaging/linux/README.md)。

安全中心由独立控制包提供，安装不等于授权。仅卸载桌面后，控制包的文件不变，仍可急停。星小火为[可选数据包](#星小火选装包)，不在上面四个安装包内。

### Windows x64 完整桌面 0.1.0

下载 [Windows x64 完整桌面 0.1.0 ZIP](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-windows-x64-v0.1.0/gxde-aios-desktop-0.1.0-windows-x64.zip) 与[同名校验文件](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-windows-x64-v0.1.0/gxde-aios-desktop-0.1.0-windows-x64.zip.sha256)（未签名便携包，[对应源码包](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-windows-x64-v0.1.0/gxde-aios-desktop-0.1.0-windows-x64-source.tar.gz)）。核对 SHA-256 后完整解压到短路径新目录，运行 `chat.cmd`、`portal.cmd` 或 `todo.cmd`。

[实测版本 `9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9) 在 Windows 11 x64（175% 缩放、168 DPI）原机编译并从全新解压目录脱离开发机 PATH 验通：三个入口共享主实例，自动拉起随包 Node 24.12.0 + DSH 0.2.2-rc.1 宿主；外部链接启动时不拉起第二宿主；主聊天窗在 12 DIP 下浅色/深色前台毛玻璃随底板反转跟色、关闭或失焦均回退不透明；合成回环发题与 SSE 回复、待办保存、独立 Win32 桌面传送门保存及冷启动读回均通过，从菜单退出后主进程与宿主均退出 0、残留为 0。[20 张实机截图](GXDE-VISUAL-IMAGES.md#windows-x64-完整桌面010)。Windows Computer Use 沿用 DSH 官方后端。

后续[完整版与精简版的通知说明](#windows-完整版与精简版的通知说明)另按受测安装包记录，不属于上述 `0.1.0` 的 20 张截图。

### macOS arm64 完整桌面 0.1.0

下载 [macOS arm64 0.1.0 r2 ZIP](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-macos-arm64-v0.1.0-r2/GXDE-AIOS-0.1.0-r2-macos-arm64.zip)、[校验清单](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-macos-arm64-v0.1.0-r2/SHA256SUMS)、[对应源码](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-macos-arm64-v0.1.0-r2/GXDE-AIOS-0.1.0-r2-macos-arm64-sources.tar.gz)和[第三方许可](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-macos-arm64-v0.1.0-r2/THIRD-PARTY-LICENSES-ADDENDUM.txt)。本地 ad hoc 签名，未经 Developer ID 签名或 Apple 公证。解压后请保留完整的 `.app`。

[r2](https://github.com/jiwangyihao/gxde-aios-v3/commit/eee2733e6fdd01d836ad2bdaa60f92593dc19c69) 从公开源码重编随包宿主的原生加载模块，修复旧版该模块要求 macOS 15 的问题。主程序部署目标为 14.0，120 个 arm64 镜像的最低版本均不高于 14.0。实机为 Apple M5、macOS 27.2.1，未在 macOS 14 设备上运行。搬移后深度签名校验通过。三入口、单实例转发及退出已验；随包宿主回环写入一次，另一进程冷读时零重发，17 条事件的摘要一致。系统点按和采屏未获授权，不以原生命中或[应用自身渲染图](GXDE-VISUAL-IMAGES.md#macos-arm64-完整桌面010)代替。

后续[完整版的桌面集成通知说明](#macos-完整版的通知说明)仅为自有窗口取景，不是上述 r2 的操作复验。

### Linux Computer Use 独立社区版 v1.1.0

独立社区仓 [`dsh-computer-use-gxde v1.1.0`](https://github.com/jiwangyihao/dsh-computer-use-gxde/releases/tag/v1.1.0)（[`2aedf3c1`](https://github.com/jiwangyihao/dsh-computer-use-gxde/commit/2aedf3c1f334a6f729a8fdeacec370a2f63bec94)，MPL-2.0）已随 Release 交付校验通过的 Debian 13 / GXDE amd64 预编译包 `gxde-computer-use_1.1.0_amd64.deb` 与可发布 npm 包 `gxde-dsh-computer-use-1.1.0.tgz`（附 `.sha256`）。自研后端限定 Linux，macOS 与 Windows 仅路由至 DSH 官方后端。同一发布候选在 GXDE OS 实机完成验证：X11 逐次确认 `Ctrl+C`/`Ctrl+V`/`Alt+Tab`（切窗后旧租约立即失效）、默认 KWin 占用 `Ctrl+Alt+Escape` 时自动安全降级 `Ctrl+Alt+Shift+Escape` 并可急停、真实 KDE Wayland `ScreenCast` 单窗选择器授权/取消/托盘撤销后零取帧、AT-SPI 实机 GTK 点击/改值与 20 次预期拒绝零额外输入。

## GXTK7 外观窗口

[外观窗口](../../workspace/gxde-aios-platform/gxtk7-cross/gx7/README.md#build-install-and-consume)是独立的 SDK 示例。构建时启用 `GX7_BUILD_WINDOW`，安装后运行 `gx7-window`。可跟随系统或手选浅色、深色，也可在 12 和 8 DIP 圆角之间切换。

[Linux 安装态](https://github.com/jiwangyihao/gxde-aios-v3/commit/b8879e464e0adde5d55d8fbea3e729e042d2ea5c)在私有 X11 桌面完成控件清点和窗口操作。下图是测试窗口的客户区（Qt 6.10.2，560 × 340），不计入实机图库。

![Linux 隔离窗口：浅色外观](images/sdk-linux-appearance-light.png)
![Linux 隔离窗口：深色外观](images/sdk-linux-appearance-dark.png)

毛玻璃开关表示请求。窗口无法提交时使用不透明背景；在私有 KWin 会话中，[Wayland 测试](https://github.com/jiwangyihao/gxde-aios-v3/blob/b8879e464e0adde5d55d8fbea3e729e042d2ea5c/workspace/gxde-aios-platform/gxtk7-cross/gx7/tests/wayland_blur.cpp)验证了原生窗面丢失时回退、重建后恢复、关闭后重新绘为不透明。

### Windows x64 外观窗口

将 [0.1.1 预览版 ZIP](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gx7-window-windows-x64-v0.1.1/gx7-window-windows-x64.zip) 和[同名校验文件](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gx7-window-windows-x64-v0.1.1/gx7-window-windows-x64.zip.sha256)放在一起，在该目录打开 PowerShell。校验通过后，完整解压到新目录，不要单独移动 EXE：

```powershell
$zip = 'gx7-window-windows-x64.zip'
$expected = ((Get-Content -Raw "$zip.sha256") -split '\s+')[0]
if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $expected) { throw 'SHA-256 mismatch' }
Expand-Archive -LiteralPath $zip -DestinationPath .\gx7-demo
& .\gx7-demo\bin\gx7-window.exe
```

[实测版本 `d585949d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d585949dd4b022102ec4255700edf515088a90ff) 在 Windows x64（系统版本 10.0.26340、Qt 6.10.2、175% 缩放）从解压目录加载 Qt、GXTK7 和 Bernese。窗口为 980 × 595 像素，可切换明暗和 12/8 DIP 圆角。此预览版只包含独立窗口。

**默认 12 DIP 无需切换“小圆角”即可使用毛玻璃。** 在 175% 缩放下，同一窗口从 12 DIP 切到 8 DIP 再切回，实测圆角半径依次为 21、14、21 像素。浅色和深色下均未见旧版蓝灰色外框或切换后残留的灰边。

**前台与后台。** 前台开启毛玻璃时，反转底板色带，窗内左、右两处从青、紫交换为紫、青，白色斜纹被模糊。关闭毛玻璃或将窗口切到后台，浅色背景不再随色带变化；深色模式切到后台同样恢复不透明。[明暗与前后台实拍](GXDE-VISUAL-IMAGES.md#windows-x64-外观窗口)。

[对应源码包](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gx7-window-windows-x64-v0.1.1/gx7-window-windows-0.1.1-source.tar.gz)包含[窗口源码与补丁](https://github.com/jiwangyihao/gxde-aios-v3/tree/d585949dd4b022102ec4255700edf515088a90ff/workspace/gxde-aios-platform/gxtk7-cross/gx7)、[打包脚本](https://github.com/jiwangyihao/gxde-aios-v3/blob/d585949dd4b022102ec4255700edf515088a90ff/workspace/gxde-aios-desktop/packaging/windows/package_gx7_window.py)、固定版本的上游构建源码和运行库声明。许可和署名见解压后的 `share/doc/`。

### macOS arm64 外观窗口

[下载独立窗口 0.1.0](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gx7-window-macos-arm64-v0.1.0/gx7-window-macos-arm64.zip) 和[同名校验文件](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gx7-window-macos-arm64-v0.1.0/gx7-window-macos-arm64.zip.sha256)，将两者放在同一目录。此预览版在 Apple M5、macOS 27.2.1 和 Qt 6.10.3 上实测，使用本地临时签名，未经 Developer ID 签名或 Apple 公证。校验通过后再解包运行：

```sh
shasum -a 256 -c gx7-window-macos-arm64.zip.sha256
ditto -x -k gx7-window-macos-arm64.zip ./gx7-demo
./gx7-demo/gx7-window.app/Contents/MacOS/gx7-window
```

[对应源码包](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gx7-window-macos-arm64-v0.1.0/gx7-window-0.1.0-source.tar.gz)包含[窗口源码和补丁](https://github.com/jiwangyihao/gxde-aios-v3/tree/39542691bf30fd6dd92440eefa9e715c8b8ad936/workspace/gxde-aios-platform/gxtk7-cross/gx7)、[打包脚本](https://github.com/jiwangyihao/gxde-aios-v3/blob/39542691bf30fd6dd92440eefa9e715c8b8ad936/workspace/gxde-aios-desktop/packaging/macos/deploy_window.py)及固定版本的 GXTK7、Bernese 和 QWindowKit 构建源码。许可和署名见 `gx7-window.app/Contents/Resources/share/doc/gxde-gxtk7-cross/`。

[同窗实拍](GXDE-VISUAL-IMAGES.md#macos-arm64-外观窗口)显示了色带反转、深色外观、12 与 8 DIP 圆角，以及遮罩冲突时的不透明回退。移除冲突后，毛玻璃恢复。测试通过包外 Qt 工具操作自有窗口，关窗后应用正常退出。正式聊天窗的[前台交互](#macos-原生首窗与完整桌面复验)仍待验证。

## 回执丢失与跨会话重连

**F010 · 重复发题已修复。** GXDE OS 实机使用安装件 [`4f1b6ae9`](https://github.com/jiwangyihao/gxde-aios-v3/commit/4f1b6ae9fb96d6f6ef1900aad7d19b3feee5ad78) 和[跨会话用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f7f2feba88a2ed63124ed71654e8d5fd7555f98)。宿主收到 A 的问题并写入历史，但成功回执没有发出任何字节。断线后，桌面重新跟随原请求，宿主仍只收到一次发题，模型只调用一次。

用户在 B 中明确发送一次后，宿主总计收到两次发题。B 先完成，[A 的回复晚到时，B 的草稿不变](images/current-chat-reconnect-bravo.png)。[切回 A](images/current-chat-reconnect-alpha.png) 后仍能看到 A 自己的回复和草稿。桌面和宿主都重启后，两份历史逐项一致，两个输入框为空，没有重新发题、调用模型或创建会话。

## 触摸取消后重新拖动

**F133 · GXDE OS 实机通过。** 在私有嵌套 Wayland 会话中，KWin 6.6.7 同时取消触摸和数据源。[虚拟触摸用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/7244fe832408555367f7b302a78a6d3dd77da50c)中，取消 A 后目标没有读取或接收内容，暂存区仍保留两项。A 返回后，用另一次触摸起拖 B。松手前目标没有读取，松手后只读到一次 41 字节的 `text/plain`，正文与 B 完全一致。

26 项协议检查均通过，没有用鼠标替代触摸。源端、目标端、父会话、D-Bus 和外层均正常退出；收件与检查完成后，测具终止 KWin，退出记录为 15。本场未使用物理触屏，也未单独测试只取消触摸的情况。

## VS Code 工作区编辑

**F121 · GXDE OS 实机通过，VS Code 1.151.0。** [可选扩展](https://github.com/jiwangyihao/gxde-aios-v3/commit/5eea797a4bbecd2ec9b7137d86829115e06d1827)使用已安装的 GXDE AIOS Host 和随包 Node，通过 ACP 在选定文件夹内启动会话。回环模型提供合成请求，编辑和审批由实际编辑器与宿主完成。

同一个窗口中，两个文件夹都有 `note.txt`。先在 [Orchid-A 拒绝](images/linux-vscode-reject-preview.png)，再在 [Cedar-B 仅允许一次](images/linux-vscode-accepted-preview.png)，[回到 Orchid-A](images/linux-vscode-return-preview.png) 时仍需重新审批。三次差异标题、确认框路径和宿主工作目录均指向所选文件夹。审批前两份文件都未变，最后 A 仍为 `A-original`，B 为 `B-accepted`。编辑器正常退出。[定向用例](../../workspace/gxde-aios-plugins/test/f121-companion.sh)

每轮提案可见时，状态栏仍显示“GXDE AIOS 正在处理提问”，对应的 ACP 进程仍在运行。最终回复出现后，命令解锁，原进程退出，才进入下一轮。用 `Ctrl+Q` 退出编辑器后再次核对文件，仍只有 B 被修改。[三张实机预览](GXDE-VISUAL-IMAGES.md#vs-code-工作区编辑)

**旧版实机记录。** [`a0d4610f`](https://github.com/jiwangyihao/gxde-aios-v3/commit/a0d4610f7d866e2904a7ed12b11975d1b5864f97) 在 Orchid-A 拒绝编辑后，两份 `note.txt` 都保留原文。第二次调用时，驱动等待工作区选择器显示 Cedar-B，11 秒后超时，返回 1。该场没有进入 B 的审批、返回 A 或执行编辑器退出检查。

## 登录后保活与托盘退出

**F056 · 只管理当前用户自行启动的引擎。** 在 GXDE OS 实机上，用 [`b4a47a03`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b4a47a03798d76771e354899950d74446ead2d5d) 重建的桌面安装件和 K9 2.0.0 创建三个独立的普通用户 Openbox/X11 会话，未切换实际登录用户。

- 默认不自动启动。勾选“登录后保活桌面与本机引擎”后，关窗再开没有重复启动。首场由测具发送 SIGTERM 收尾，桌面返回 −15，自有引擎返回 0。
- 第二次会话只自动启动一次，[保活设置仍勾选](images/current-k9-enabled.png)。从[主托盘退出](images/current-k9-quit-menu.png)后，桌面和自有引擎均正常退出。
- 第三次会话没有自动启动。连接独立运行的外接引擎时，停止、重启和保活按钮都不可用。三个会话前后，外接引擎的进程和启动时间不变，始终可连接。

## 原生窗口投递与语音输入

- **F030 · 原生窗口跃迁。** [选中目标时](images/current-portal-native-selection.png)尚未投递。松手后目标只读到一次 41 字节原文。服务拒绝时没有改走其他窗口网格，目标零收件。两场暂存原文和修订均不变。
- **F144 · 本地语音输入。** 取消录音不改草稿，也不启动识别。用合成音源转写一次，[原草稿末尾追加识别文本](images/current-voice-transcribed-draft.png)。两场均在手动发送后收到一次消息，音轨与录音器正常停止。设备不可用、权限被拒和退出安装引导时均可继续输入文字。

## 本地媒体与自动化任务

### 旧版实机基线

传送门 [`896b2ad8`](https://github.com/jiwangyihao/gxde-aios-v3/commit/896b2ad8a7bc4af762eea4b095854f41331a1c7a) 在 GXDE OS 实机用合成文件完成六场操作，均未发出模型请求。桌面、宿主、驱动和启动器均正常退出。以下保留当时的能力与结论，不当作新同包候选的实机复验：

- **F127 · 音视频转写。** WAV 和 MP4 音轨转写为同一句话。取消、运行中停止和预览都不改暂存区，点“保存到暂存区”才新增一条文本。
- **F128 · 去除纯色背景。** 未装处理器时隐藏入口。确认后只移除与边缘连通的纯色区域，保留前景和封闭区域，另存透明 PNG。
- **F129 · 提取居中人声。** 从 16 位 PCM 立体声 WAV 中提取居中信号并另存。文件大小为 8,388,652 字节时，窗口显示实际大小和 8,388,608 字节上限，处理器返回 75，暂存区不变。

### 新同包候选：Debian 13 私有 X11

[`a61c5e98`](https://github.com/jiwangyihao/gxde-aios-v3/commit/a61c5e983db0befe0ff2449136c548859eb0110f) / `0.1.0+r129.mediajoin1` 仅在 Debian 13 私有 X11 以普通用户实际安装复验，**不是公开 r2，也不是 GXDE OS 实机通过**。桌面包 SHA-256 为 `93fb07e7719ea2e3538c6c395783d4e02f545d88245ef9e99a4faf825414e675`；六场均运行安装态同一 ELF，摘要为 `6d0d3a4f497930c2fc523462a4279b6370ecbd2a0b836d6cd9729128da9c766c`。功能实机 144/144、历史视觉对照 4/4 和公开下载入口均不变。

- **F128 · [离线模型去背景](images/mediajoin-background-menu.png)。** 菜单与确认已改为识别主体，不沿用旧版纯色/边缘连通结论。[逐文件确认](images/mediajoin-background-confirm.png)后[另存透明 PNG，原图和 note 仍在](images/mediajoin-background-result.png)。[缺图像模型时只隐藏入口](images/mediajoin-background-missing.png)，预览、复制等仍可见，不能把它称为缺模型报错弹窗。原输出有边缘残留和小碎片，不声称精细光学抠图。
- **F129 · [离线 Demucs 人声分离](images/mediajoin-vocals-confirm.png)。** 确认框说明单/双声道 WAV、最长 120 秒及残留或失真风险；[另存人声 WAV 并保留原混音](images/mediajoin-vocals-result.png)。[8,388,652 字节超过 8,388,608 字节上限](images/mediajoin-vocals-byte-limit.png)时入口隐藏，处理器返回 75、暂存区不变。不把该图当作时长上限、音频属性读取完成或主观听音评分。
- **F127 · [同包音视频转写](images/mediajoin-transcript-preview.png)。** WAV 菜单与人声入口并存，MP4 只提供转写。两种输入均逐文件确认并识别同一句合成语音，保存前预览不改暂存区，保存后新增文本且保留原件；两张预览 SHA 相同，共用一个公开 PNG。

实装记录中 image、vocals、audio、video、image-missing 和 budget 六场通过；四种正向场景均完成确认后取消再处理，音频另验运行中取消。六场模型请求为 0，驱动、桌面、宿主和启动器均退出 0。私有容器监督哨兵在验收和产品退出后另行停止，退出 137，不计为产品退出失败。

图库逐张目审 16 次媒体窗口取景，入库 15 张未经改像素的安全原窗；旧三图从当前展示和图片目录撤下，历史版本仍可回溯。**仅隔离安装态通过、未新增实机通过**。人声模型缺失/损坏/不兼容、去背景推理依赖不可用/未识别主体、WAV 格式错误及其他大小/时长/像素限制仍缺同态 UI 图；CLI 检查不补齐这些缺态。[完整菜单、确认、结果和逐图 SHA](GXDE-VISUAL-IMAGES.md#离线媒体新同包候选)。

### 自动化任务

- **F138 · [删除任务](images/linux-schedule-delete.png)。** GXDE OS 实机在普通宿主上加载 [`6a1c5c7a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/6a1c5c7a02991e6508d7857cfc80cfe87bce6125) 的调度、工具和网页增量。暂停、删除或到期时，排队的三条消息均未发给模型，在途的三条请求只中止对应轮次。[普通对话和相邻任务的两条回复仍在](images/current-schedule-retained.png)，会话没有被整体取消。

## 工作区、回调与代理任务

- **F096、F145。** 两个工作区的同名文件分别读取第 37、61 行，越界读取被拒。过期预览不能覆盖已更新的文件；选定文件从 10 字节恢复到 17 字节一次，区外回执和两份会话历史不变。
- **F102、F108。** 缺少所需沙箱时只迁移普通配置，不降低另外两项的隔离要求。四轮回调中，抛错、异步拒绝或挂起都没有阻止其他观察者和后续对话。
- **F110、F118。** 在正式插件管理器安装可选 A2A 插件后，两种身份只能使用各自获准的工具。按编号取消一项，另一项继续完成；停用、卸载和重开后均无监听。
- **F112、F120。** 分类器不可用时明确回退普通模型，手动选择仍生效。关闭并重开会话查看器未重发消息，事件、流式子行与选中详情一致，未见合成敏感标记。

## 暂存区键盘重排

**F137 已在 GXDE OS 实机通过。** 会话列表和传送门沿用现有 Qt 列表，取消额外引入 `DReorderListWidget` 的计划，不增加空的适配组件。[会话拖排与冲突处理](#会话拖排遇到并发修改)已有实测。本次在 KWin X11 下使用[传送门 `89469232`](https://github.com/jiwangyihao/gxde-aios-v3/commit/89469232f6221b20bcf07a2ee74a42795b2b6d48)，按键盘操作后的条目 ID 对照界面和宿主保存的顺序。

| 操作 | 从上到下 | 修订号 |
| --- | --- | ---: |
| 依次添加 Alpha、Bravo、Charlie | Charlie、Bravo、Alpha | 3 |
| 固定 Bravo，查看首项的“上移” | Charlie、Bravo、Alpha | 4 |
| [把 Bravo 上移到首位](images/current-portal-order-pinned-to-head.png) | Bravo、Charlie、Alpha | 5 |
| 把 Bravo 下移一位，查看末项的“下移” | Charlie、Bravo、Alpha | 6 |
| 把 Alpha 上移一位 | Charlie、Alpha、Bravo | 7 |
| [隐藏后重新打开面板](images/current-portal-order-reopened.png) | Charlie、Alpha、Bravo | 7 |

首项的“上移”和末项的“下移”均不可用，尝试操作后顺序和修订号都没变。固定标记始终跟随 Bravo。同一进程重开面板后，逐条预览的原文与输入一致，包括 Alpha 的连续空格和 Bravo 的 `<&>`、`[brackets]`。

## 原生文件选择器与同名附件

**F136 已在 GXDE OS 实机通过。** 在 KWin X11 下，用[安装版 `89469232`](https://github.com/jiwangyihao/gxde-aios-v3/commit/89469232f6221b20bcf07a2ee74a42795b2b6d48)从聊天输入栏的“＋”进入“添加文件”，分场核对了键盘焦点和本地草稿。

- **取消与重开。** 选定文件后，用 `Tab` 聚焦“取消”再按 `Esc`。焦点自动回到同一个“＋”按钮，原草稿文字不变，附件仍为零。不再按 `Tab`，直接按空格即可重开选择器。
- **明确添加。** 从两个目录各选一份 `Notes.txt`，分别聚焦“打开”并按空格。两份文件按选择顺序进入草稿，无障碍名称分别标出“第 1 项”和“第 2 项”。两次预览的正文与各自原文件一致。
- **移除与回焦。** 移除第一份后，焦点回到原消息草稿。剩余按钮恢复为单个文件名，再次预览仍是第二份原文。三次关闭预览后，焦点都回到对应的预览按钮。全程未勾选上传原件，也没有发送草稿。

首场直接在文件名框按 `Esc`，未观察到主窗回焦。第二场完成取消和重开，随后在确认首个文件后读取无障碍控件树超时。第三场只延长选件返回后首次读取的等待时间，测得两次读取分别为 1,657.69 毫秒和 1 毫秒，没有重复提交选件，最后从菜单正常退出。

其他窗口沿用对应版本的实测：[设置与账号 `c8586447`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c8586447048a60af1ee0413bd121836a43389560)的八个导航项均能选中并持焦，账号编辑按钮可从取消切到保存再返回，键盘取消不写入；[待办 `61cb7276`](#待办重开与撤屏恢复)能从原行打开菜单，编辑框获得焦点，保存后重启仍读到同一事项的新内容。

## 文本拖拽预览与收件

**F135 已在 GXDE OS 实机通过。** 在 KWin X11、1× 缩放下，从[传送门 `61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be)的[条目右侧拖柄](images/current-portal-text-drag-source.png)拖出两行文本，移到另一个进程的接收窗口。

按住鼠标移动时，指针从 (683, 112) 到 (788, 161)，同一个 [146×60 预览窗](images/current-portal-text-drag-preview.png)的左上角从 (691, 120) 到 (796, 169)。两次预览都在指针右侧 8 像素、下方 8 像素，两行文字完整可见。

松手后，接收窗口只收到一次 `text/plain`。把接收端的原始字节与输入框读回的原文比对，50 字节 UTF-8 完全一致，中文、换行和连续空格都保留了。

## 全屏时隐藏传送门

**F052 已在 GXDE OS 实机通过。** 在 KWin X11 下固定[传送门 `61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be)，通过设置打开和关闭全屏隐藏。两次设置都已保存，控件状态与保存值一致。

| 全屏隐藏 | 前台窗口操作 | 固定传送门 |
| --- | --- | --- |
| 开 | 普通窗口、最大化 | 均显示 |
| 开 | 进入全屏 | 隐藏 |
| 开 | 切到另一普通窗口，原窗口仍为全屏 | 恢复显示 |
| 开 | 切回全屏窗口 | 再次隐藏 |
| 开 | 退出全屏，回到最大化 | 恢复显示 |
| 关 | 进入全屏、退出全屏 | 均显示 |

八个状态下，焦点都留在当前前台窗口。每步前后，两条会话的任务和审批记录均未变化。后台任务只启动一次，随后自然完成一次，结果匹配，没有取消或重发。另一会话的同一条读取请求始终待批，没有产生审批决定或文件读取。通过菜单退出后，两条记录仍保持不变。

### 全屏后恢复传送门位置

旧版首次切到另一普通窗口时，固定面板从左上角跳到了右上角，横坐标从 0 变为 1180。[修复版 `89469232`](https://github.com/jiwangyihao/gxde-aios-v3/commit/89469232f6221b20bcf07a2ee74a42795b2b6d48)在同一台 GXDE OS 设备上复验通过。

| 位置（像素） | 隐藏前 | 切到另一窗口 | 切回并退出全屏 |
| --- | --- | --- | --- |
| 默认 | 0, 0 | 0, 0 | 0, 0 |
| 手动拖放 | 403, 220 | 403, 220 | 403, 220 |

两组都恢复了[原来的固定面板](images/current-portal-fullscreen-restored.png)，键盘焦点留在前台窗口。默认组没有写入位置偏好。该组退出全屏时，首次读到的 KWin 外框为 1×1，客户区为 420×184，随后外框稳定为 420×184，左上角未变。

再次拖到 (633, 368) 后手动隐藏，四次切换前台和全屏状态都没有自动打开面板。主动重开后，面板仍在新位置。

**工作区变化。** 把面板拖到 (514, 300)，在全屏期间将可用工作区缩至 1220×830，左上角移至 (240, 185)。面板恢复时位于 (754, 485)，与工作区左上角的距离不变。撤销预留后，面板回到 (514, 300)，保存的位置偏好没有被改写，键盘焦点仍在前台窗口。

## 聊天配色和背景恢复

**F054 已在 GXDE OS 实机通过。** 在 KWin 开启和关闭桌面合成两种环境中，使用[同一安装版 `61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be)的聊天窗，分别验证了以下操作。

- **配色。** 选择“跟随系统”，窗口随外观设置从浅色切到深色再切回浅色。手选深色或浅色后，即使系统配色相反，窗口也保持手选状态，菜单只勾选当前项。
- **背景。** 用文件选择器更换橙色和蓝色图片，再关闭背景并移走两张源图。重启后仍是[深色、背景关闭](images/current-chat-theme-background-off.png)，重新启用即[恢复保存的橙色背景](images/current-chat-theme-background-on.png)。改回跟随系统后再次重启，同一张背景下能从[浅色](images/current-chat-theme-follow-light.png)切到[深色](images/current-chat-theme-follow-dark.png)。
- **不透明回退。** 关闭桌面合成后，分别在浅色无图、深色无图和深色恢复背景三种状态下改变窗外底色。三组对照中，每组的两张应用原窗逐字节一致。标题、侧栏、正文和输入框均清晰可读。

两组各三次从菜单正常退出。[查看四张原尺寸截图](GXDE-VISUAL-IMAGES.md#聊天配色与背景)。

## 待办重开与撤屏恢复

**F051 已在 GXDE OS 实机通过。** 旧版把待办拖至副屏后，隐藏再打开会跳到副屏左上角 (1600, 0)，并覆盖原位置。[修复版 `61cb7276`](https://github.com/jiwangyihao/gxde-aios-v3/commit/61cb7276991238dba84687c4eaed063467aac6be)在 KWin 下保留手调位置。复验使用 Xorg 的两个 RandR 输出，窗口大小为 320×136。

| 操作 | 窗口左上角（像素） | 保存结果 |
| --- | --- | --- |
| 在副屏隐藏后重开 | 1980, 302 | 50.54 毫秒时首次可见，首样后 1,223 毫秒仍在原位，偏好文件未被改写 |
| 再次拖动 | 2220, 482 | 新位置写入成功 |
| 拖回并重新启动 | 1980, 302 | 双屏布局下恢复原位 |
| 隐藏时移除副屏，再打开 | 1280, 302 | [窗口完整回到主屏](images/current-todo-recovered.png)，重启后仍在此处 |

回到主屏后，[编辑原事项](images/current-todo-edit-unsaved.png)并按 `Ctrl+Enter` 保存。修订从 1 变为 2，[重新启动](images/current-todo-cold.png)后仍为 2，新内容和未完成状态都保留。副屏和主屏上，待办均保持置顶，普通窗口仍能保持焦点并接收按键。三次菜单退出均正常。

## 手动传送门的置顶提示

**F055 已在 GXDE OS 的 X11 环境通过。** 旧版手动打开传送门时，即使系统不能保证窗口置顶，也只提示“暂时无法切换窗口”。[修复版](https://github.com/jiwangyihao/gxde-aios-v3/commit/babf5a2e2c9bf99fe924c85078e6ed5339656cb5)把这两种情况分开说明。

- [没有窗口管理器](images/current-portal-above-warning.png)时，新开的普通窗口盖住了面板。遮挡前后，面板底部和无障碍接口均提示“当前环境无法保证置顶，面板可能被其他窗口遮挡。”
- [KWin 支持置顶](images/current-portal-above-kwin.png)时，传送门保持在普通窗口上方，不显示这条警告。两种环境中，前台普通窗口都收到测试按键并保持焦点。

把面板缩至 368×184 后，固定和取消固定都有效。添加文本时能读回输入内容，按 `Esc` 后焦点回到面板，点击隐藏后面板消失。无窗口管理器时分场核对了这些操作，KWin 下同场完成。

## 传送门换倍率后恢复位置和大小

**F053 已在 GXDE OS 实机通过。** 在 KWin 的 2560×1552 工作区里，先手动移动并缩放[传送门 `80628f3d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/80628f3df08b23607cd59998475747a8edbe9009)，再用同一份测试资料切换 Qt 进程倍率，分别退出后重新打开。

| 操作 | 外框左上角（像素） | 外框尺寸（像素） | 距工作区底边（像素） |
| --- | --- | --- | ---: |
| 1× 手调 | 548, 381 | 520×368 | 803 |
| 1.75× 冷开 | 959, 667 | 910×644 | 241 |
| 切回 1× 冷开 | 548, 381 | 520×368 | 803 |

两次冷开的外框位置和尺寸都与预期一致。回切后的窗口截图与手调时逐字节相同。每次启动后，聊天窗都由当次传送门进程打开。三个主进程均从菜单正常退出，保存的位置和尺寸始终不变。本次只切换应用倍率，未更换或拔插物理显示器。

## 窗口网格降级与切换

### 手动传送门拖入时展开网格

**F031 · Labwc / Wayland，仅服务端隔离验证。** 手动打开传送门，按住鼠标把 FeatherPad 选中的文本拖入跃迁区。修复前，面板仍保持原高度，窗口卡片被裁切。[`83880400`](https://github.com/jiwangyihao/gxde-aios-v3/commit/838804009eaadd54aa8ff208605a24a683a42cb5) 在拖动期间就按展开网格增高面板，不必先松手。[展开、悬停和松手原图](GXDE-VISUAL-IMAGES.md#手动传送门拖入时展开网格)。

悬停在 `Target.txt` 卡片上，移入目标编辑器再松手。两组都收到合成文本；能看到目标窗口不等于它拿到了键盘焦点。

| Labwc 焦点策略 | 松手后的键盘焦点 | 直接按 `Ctrl+S` |
| --- | --- | --- |
| 默认 | 焦点仍在 `Source.txt`，传送门提示未确认目标获焦 | 目标仍标为已修改，磁盘上的 `Target.txt` 为 0 字节 |
| `followMouse` | 目标收到投递后，收到 `wl_keyboard.enter` | 目标保存了 22 字节，与源文件的 SHA-256 相同 |

这次修复只调整手动面板高度，不改变合成器的焦点策略。以下 KWin 历史结果不变，不新增实机通过项。

### 投递后谁收到保存快捷键

**F031 · 仅隔离验证，不新增实机通过项。** 在 rina 的私有 headless Wayland 会话中，用同一版 Portal（[`abb0e8d7`](https://github.com/jiwangyihao/gxde-aios-v3/commit/abb0e8d7adb458b670728a66fc6adba273edc245)）分别搭配原版 Labwc 和 `gxde-labwc 0.8.3-1+gxde3`。这不是默认桌面，Portal 未连接 Host，结果只覆盖原生拖放与键盘焦点，不覆盖暂存或发送。[查看投递对照原图](GXDE-VISUAL-IMAGES.md#投递后谁收到保存快捷键)。

从 FeatherPad 的 `Source.txt` 拖出选中文本，经传送门选中 `Target.txt`，移入编辑器松手。两组都完成了 `text/plain` 投递。随后不点窗口，直接按 `Ctrl+S`：

| 合成器 | 松手后的键盘焦点 | 磁盘上的 `Target.txt` |
| --- | --- | --- |
| 原版 Labwc | 目标虽已显示文本，焦点仍在源窗口 | 0 字节，目标仍标为已修改 |
| gxde3 | 收到 `wl_data_offer.finish` 后，键盘离开源窗口，目标收到 `wl_keyboard.enter` | 22 字节，与源文件逐字节相同 |

旧版 `gxde2` 有迟到的完成事件抢走焦点的风险。为检验 `gxde3`，在松手前暂停目标进程，分别让等待超时或取消选窗，再恢复目标：

- **超时**：从 `pending` 到 `ended` 为 12 秒。约 5.1 秒后才收到 `finish`，目标没有获焦。
- **取消**：点击传送门取消选窗后，`ended` 先于 `finish`，目标没有抢回焦点。取消的是焦点请求，不会撤回已经交给接收端的数据。

两次恢复后，目标编辑器里都能看到文本，直接按 `Ctrl+S` 后目标文件均为 0 字节。

### KWin X11 历史验证

**F031 在 GXDE OS 的两个独立 KWin 会话中通过。** [`f17c6042`](https://github.com/jiwangyihao/gxde-aios-v3/commit/f17c60422aefcf31df21b247e5d7cedf3e22b7ce) 在无托盘的私有 X11 桌面上，用同一份文件连续取消一次、选中一次。两次运行都只操作测试窗口。

| 操作 | 实际结果 |
| --- | --- |
| 拖入[窗口跃迁区](images/current-portal-kwin-grid.png)，按 `Esc` | [网格收起](images/current-portal-kwin-cancel.png)，键盘焦点回到拖源，文件未投递。 |
| 保持按住并停留在目标卡片上 | 目标窗口获焦，传送门隐藏。 |
| 移到没有接收端的桌面空白处松手 | 目标继续持焦，收到 0 次投递；拖源返回未接收，原文件未变。 |

再次运行 `--portal`，[原窗口重新打开](images/current-portal-kwin-reopened.png)，暂存区仍为空。两次转发进程（PID 1118、1126）都已退出，`Ctrl+W` 实际送达的是各自原进程的传送门窗口。原进程 PID 201、199 分别在 **91.6 毫秒、96.1 毫秒**后退出，退出码均为 0。两次均沿用 8 秒上限，拖源、目标、测试程序和私有 KWin 会话均正常退出。常驻模式下，`Ctrl+W` 与窗口关闭动作相同，只隐藏传送门。

**无导航后端的旧版实测：** [受测版本 `3d9d5cbc`](https://github.com/jiwangyihao/gxde-aios-v3/commit/3d9d5cbcab0beffc452f8be00951116ec9ee86c7)在没有窗口导航后端的 X11 环境中，两次进入跃迁区均显示“暂时无法切换窗口”，没有列出不存在的窗口。

## 窗口导航不可用时继续聊天

**F058 已在 GXDE OS 实机通过。** 在没有窗口导航服务的 X11 环境里，两次把内容拖入跃迁区只收到一次不支持提示。仍可暂存文本、整理空白并放入指定会话的草稿，暂存原文未变。

旧版首次发送曾报 Qt 网络错误 205。[修复版 `25560df7`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25560df748409a4b38323d1dfdea3873ae20befc)为本机聊天提交单独建立连接。使用新会话复验，发送前没有发出请求。按一次 `Ctrl+Return` 后，宿主收到一笔请求、提交一条用户消息，回环模型接收一次，上传零次，回复在原会话中可见。

另在服务器模拟宿主已接收消息、但回执丢失的情况。草稿完整保留，客户端没有自动重发。只有用户再次明确发送相同内容，宿主才收到第二笔请求。

新版[窗口跃迁系统提醒与应用内提示](#两种通知后端的隔离对照)只在 Linux 隔离环境对照，未重做上述拖放与发送。

## 会话拖排遇到并发修改

**F124 已在 GXDE OS 实机通过。** [聊天窗 `8f0172c1`](https://github.com/jiwangyihao/gxde-aios-v3/commit/8f0172c1d188bdfdbc5e13c0d1b70e3e10976b3e)把 `elm` 拖到 `pine` 前，另一个客户端同时把 `birch` 移到 `fir` 前。两笔请求基于同一修订。[宿主 `e5d372b0`](https://github.com/jiwangyihao/gxde-aios-v3/commit/e5d372b075f58249a3db1070147c1efd3f04c2a3)先保存了另一端的顺序。聊天窗收到 `workspace/order-conflict` 后刷新列表，仍选中 `pine`，没有自动重试。

重新按住 `elm` 时没有新请求，松手后才按新修订提交。最终顺序为 `elm → pine → cedar → birch → fir`，两端的调整都保留下来。全程三笔排序请求、两次写入；冷开后顺序和选中项不变，没有新增排序请求或写入。

**冲突提示已改用会话标题。** [修复版 `0efccb0e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0efccb0eefe7a1641f965aee72f4bfaf8634be55)在 GXDE OS 实机上复验时，当前选中的是 `pine`，拖动的是 `elm`。侧栏提示「F124 Revision elm」的顺序已更新，不再显示内部编号。重拖后两端的调整都保留，冷开顺序不变。菜单提示和无标题时显示“未命名会话”的行为由 QML 测试覆盖。

[![会话排序冲突：pine 仍选中，左下角提示重新拖动 elm](images/f124-order-notice.png)](images/f124-order-notice.png)

## 本机引擎的两项工具

**仅隔离安装态通过。** [六张引擎连接原窗](GXDE-VISUAL-IMAGES.md#设置本机引擎的两项工具)来自 Debian 13 私有 X11（Qt 6.8.2，普通用户，仅本机回环）。桌面改动为 `7ba46dd0cee96489f46faebc167da1f1885885be`。完整安装取联合源码，精简安装用联合前的 Host（DSH `0.2.2-rc.1`、Node `24.12.0`）；两者不是同一安装件，也不是正式发行包。

| 安装 | Host 源码基线 | 桌面程序 SHA-256 | Host 清单 SHA-256 |
| --- | --- | --- | --- |
| 完整 | `0b81a328b35e7ecc05372599c8d30cf2c8ddfc27` | `28d365f9b13f4d4f29b6a6b367cde0585917d0751b740fa01595159f8692c333` | `5ca277c070096af9ed1f9dfd1745b72da246ad2b66297d2967d68f11a7636f18` |
| 精简 | `f9ce69889ec9d9de33f74f6332174371233ab203` | `64c549496b5f09d6c90d315580ad946fa00fa380824582ac2a0265e7eb85f05d` | `17f59c18a99243e6f5565fa29fc09265b40064872b4419000a74537a9f7d5960` |

- 完整安装：[默认两项均未选](images/R133-engine-full-default.png)，启动和重启均不带工具选项。停机后[勾选两项](images/R133-engine-full-both-selected.png)，启动和[重启](images/R133-engine-full-both-restart.png)均带两项；重启时原进程已退出，新进程已连接，两个复选框锁定。
- 缺件：[移走隔离浏览器](images/R133-engine-full-missing-browser.png)后重启只保留电脑控制；另一次只选浏览器后再移走它，启动和重启都不带工具选项。[移走电脑控制组件](images/R133-engine-full-missing-provider.png)后启动和重启只保留浏览器。两张缺件图均为停机状态，运行结果依据同场进程记录。
- [精简安装](images/R133-engine-slim-default.png)：两项均禁用，普通引擎仍可启动、重启和停止。

两场功能、桌面自然退出、清理的退出码均为 0。工具选项只决定本次启动配置，不能代替本机授权；未据此验收工具执行或增加 GXDE OS 实机通过数。

## 本机工具配置与聊天调用

**F115 已在 GXDE OS 实机通过。** 在安装件 `62246436` 的「MCP stdio」设置中保存、启用两项服务，重新打开设置后配置仍在。一项服务在探测和启动时都退出 42，界面只在该项下显示故障提示。发送一条消息后，健康工具被调用一次，故障工具没有收到业务请求。

[聊天用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/d703b5d33f0b4e03af273305d03400d366819973)中，展开的工具卡、服务回复、持久会话和回环模型收到的工具结果一致，回合正常完成。八个界面阶段、桌面标准输出和错误、两份应用日志、会话及两段回环请求中均未发现合成命令、参数或环境变量标记。

## 后台审批通知

**F021 已在 GXDE OS 实机通过。** [受测版本 `3d9d5cbc`](https://github.com/jiwangyihao/gxde-aios-v3/commit/3d9d5cbcab0beffc452f8be00951116ec9ee86c7)使用 Dunst 1.12.2 显示后台审批横幅。两条请求都有效时，分别点击两条横幅，桌面各自返回对应的审批请求，没有自动批准或执行工具。

另一次在两条审批都待处理时，先在聊天窗拒绝第一条，再点击它仍显示的旧横幅。连续三次检查，前台窗口都没变，第二条仍待处理。点击第二条横幅才回到第二条审批。最终只有一次手动拒绝，零批准、零工具执行。

### 两种通知后端的隔离对照

**本次仅在 Linux 私有 X11 验证。** [13 张中英文原图](GXDE-VISUAL-IMAGES.md#后台审批与窗口跃迁通知)的受测源码是 [`25a8c9ac`](https://github.com/jiwangyihao/gxde-aios-v3/commit/25a8c9ac08ceca3dda33c56aa753971a98436b03)，已合入基线 `e810edbd`，不是在合入后重拍。两版均使用 Ubuntu 26.04、Qt 6.10.2、GXTK7、独立 D-Bus 会话和 Xvfb（1360×900，96 DPI）。对照构建只把通知后端换为 `unsupported.cpp`，保留 Linux 传送门和窗口库。不是 Windows 或 macOS 原机验收，也不替代上面的 GXDE OS 实测。

| 同场记录（中文、英文分别验证） | `freedesktop.cpp` | `unsupported.cpp` |
| --- | --- | --- |
| 桌面程序 SHA-256 | `0e826da7eb5a3711c2b249cc679e415208165d0eaf4b2cf2cccf593423429231` | `50d4d3d8c22609d0d9feadf9d80dc49fa4310be12525a861c09d3b5b9bcd39fc` |
| [桌面集成](GXDE-VISUAL-IMAGES.md#桌面集成中的通知说明) | 说明会尝试发送通知，点击只定位原请求 | 明示此构建不支持系统通知，仍可在聊天中处理 |
| [后台审批](GXDE-VISUAL-IMAGES.md#待审批横幅与聊天定位) | Dunst 显示横幅；点击后导航 1 次，原请求仍待处理 | 直接尝试发布也没有横幅，导航 0 次；手动重开后仍待处理 |
| [守护模式检查窗口跃迁](GXDE-VISUAL-IMAGES.md#窗口跃迁提醒与悬停提示) | 检测并刷新后，Dunst 显示 1 条普通提醒 | 同样检测到不可用，Dunst 显示 0 条 |

设置取自桌面程序的独立配置。审批使用应用的聊天窗口和本机回环测试端，最小化后重复送入同一合成请求；四场均只保留 1 项，允许、拒绝和转交均未触发。两版托盘均可用，关闭时均设为隐藏。守护检查用 Qt 离屏平台触发任务窗口协议缺失，Dunst 运行在 X11。另拍的英文传送门悬停提示来自无 EWMH 窗口管理器的会话，不能用它证明系统通知送达。

每个构建的通知、设置说明及主窗专项测试分别为 7、5、5 项通过（含初始化和清理），均无失败或跳过。无会话总线时，支持发布的版本报告服务不可用，对照版仍报告构建不支持。设置专项核了中文、英文及英式英语回退的说明可见性与无障碍名称，未另拍回退图。独立的设置分组导航测试仍有 4 项失败（中文及加拿大法语的宽、窄窗），不据此宣称全部设置导航通过。

### Windows 完整版与精简版的通知说明

[两张首开原窗](GXDE-VISUAL-IMAGES.md#windows-x64-桌面集成通知说明)来自 [`e810edbd`](https://github.com/jiwangyihao/gxde-aios-v3/commit/e810edbdfd347e8855810f0a04d209f4c80f9841) 的 R134 Windows x64 测试包，不是已发布的 `0.1.0` 便携包。两个版本都提示**此版本不支持系统通知，仍可在聊天中查看和处理审批请求**。

| Windows x64 测试包 | ZIP 的 SHA-256 | 首开原图（物理像素） |
| --- | --- | --- |
| 完整版（full） | `c32008641f7923a577f7144d78756db7f1def80cf128a633718227633af200d9` | [1470×1120](images/R134-notice-windows-x64-full-zh_CN-desktop-integration-first.png) |
| 精简版（slim） | `b2541cfe4ee642300b4458823cdb737c9487fd72f18c84030331a280e510e27f` | [1470×1120](images/R134-notice-windows-x64-slim-zh_CN-desktop-integration-first.png) |

两版各用独立合成配置，未切换到私有桌面。通过 `UIA.Invoke` 依次打开「设置」「桌面集成」，核对窗口所属进程后，用 `PrintWindow` 获取首次打开的设置整窗（168 DPI，175% 缩放）。两版均从菜单退出，应用、随包 Host 和观察器的退出码均为 0。

此次只验证首开时的提示，未操作审批、未验证系统通知送达，不代表本人授权，不增加功能实机通过项。

### macOS 完整版的通知说明

[Apple M5 完整版设置原窗](GXDE-VISUAL-IMAGES.md#macos-arm64-桌面集成通知说明)取自 [`e810edbd`](https://github.com/jiwangyihao/gxde-aios-v3/commit/e810edbdfd347e8855810f0a04d209f4c80f9841) 的 macOS arm64 完整包（ZIP SHA-256：`cfdd36d07427a31ef0249b8730daedfa65ca715debf805d706c36139936e046e`），与上面 13 张 Linux 对照图分列。私有 Cocoa 会话中，程序调用 `openSettings("desktop")`，确认「桌面集成」已选中，再用 `QQuickWindow::grabWindow()` 取得 Metal 渲染的自有窗口。取景与清理退出码均为 0。

画面说明此构建不支持系统通知，审批仍可在聊天中处理。窗口列表访问被拒绝，系统托盘可用。未使用本人输入，未获系统点按或采屏授权，也未处理审批；仅记录该版窗口显示，不计作原机交互签收。

## 传送门多格式复制

**F041 已在 GXDE OS 实机通过。** [修复版 `9a76c281`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9a76c2813569c98c20234c54c93acbf59a57a4d9)在同一窗口完成了以下五次复制。独立读取器逐次核对系统剪贴板，每次复制前后的选中项一致。

- **[链接名称和 Markdown](images/current-portal-link-name.png)**：复制名称得到 `Blue Notes.pdf`。复制 Markdown 得到 `[Blue Notes.pdf](<https://papers.invalid/Blue%20Notes.pdf?item=A%2FB#Leaf>)`，目标保留原来的转义、查询和片段。
- **[图片路径和原件](images/current-portal-image-original.png)**：复制文件路径得到所选源图的路径，复制原件得到保留副本的文件地址和 PNG 数据。移走源图后再次复制原件，两次读到的 92 字节都与原图相同。

此前在 [R28](https://github.com/jiwangyihao/gxde-aios-v3/commit/a19840981b9abb95d926d324908aec7906f7a995) 上已核对勾选、反选、清空、结果选文与全文，以及普通文件、链接原文和包装地址。清空选区或无法解码时，原剪贴板内容保持不变。

**[主线 `71b9b51f`](https://github.com/jiwangyihao/gxde-aios-v3/commit/71b9b51f6dbee8e792268cb91080c15e7007850c) 在 GXDE OS 上复验通过。** 这一版保留原有的聊天转发逻辑，退出时[先关传送门，再关聊天窗](https://github.com/jiwangyihao/gxde-aios-v3/commit/e10c16d7fa5f2e940aa53a3a6e974bc8a4107e1e)。用 Qt 6.8.2 分两场验证：一场只勾选 `demo.txt` 并展开[内容工厂](images/visual-005-actions.png)，不复制；另一场完成上述五项复制，移走源图后仍读到相同的 92 字节 PNG。

两场都从同一数据目录打开聊天。转发进程返回 0，原进程中可见聊天草稿，传送门和聊天窗均保持显示。点击菜单中的“退出”后，两次主进程均自然返回 0。

此前候选版 `baa694f4` 有三次正常退出，另一次在点击“退出”前失去焦点，测试驱动终止进程（`-15`）。候选版结果与主线两场分开记录。

## 传送门批量菜单

在 GXDE OS 上拖入一张图片，再粘贴并勾选一条文本。指针停在「暂存区批量操作」按钮上，等提示出现后打开菜单，保持指针不动。[修复后](https://github.com/jiwangyihao/gxde-aios-v3/commit/26876a7585090fae398234c7e99504cd67dd4ab3)，提示随菜单打开而收起，[首项「粘贴原始图片、文件或文本」完整可见](images/current-portal-batch.png)。关闭菜单后重新悬停，提示恢复。

## 账号被替换时的保护与传送门服务提示

以下两项均在 GXDE OS 实机的独立显示中验证，未使用日用桌面或真实账号。

- **F059 · 编辑或删除不会误改同名新账号。** [账号设置](https://github.com/jiwangyihao/gxde-aios-v3/commit/c8586447048a60af1ee0413bd121836a43389560)中，取消编辑和取消删除均不写入。正常保存只改了选中的账号，确认删除只删了指定账号。若操作期间另一端已用同名新账号替换原账号，保存和确认删除各只向旧账号提交一次，收到 409 后不重试。重启后，新账号、默认账号及其他账号均未受影响。
- **F126 · 本地服务缺席时明确提示。** [传送门](https://github.com/jiwangyihao/gxde-aios-v3/commit/80628f3df08b23607cd59998475747a8edbe9009)在 175% 缩放下拖入一张图片，不勾选。展开内容工厂、收起再展开，都能看清 OCR、语音和翻译不可用的提示。操作前后三项服务都未运行且不能激活。这里只验证缺席提示，不代表三项服务已经接通。取证后按 Alt+F4，进程在 10 秒内未退出，定向结束返回 143，不计正常退出。

## 批量删除、粘贴和模型设置

以下五项使用[同一桌面版本](https://github.com/jiwangyihao/gxde-aios-v3/commit/1c1e77985923bea225fcee6f3e20773416d1804b)，在 GXDE OS 实机的独立显示中操作。会话、剪贴板和两个测试账号均与日用环境隔离。

- **F005 · 批量删除。** 同时选中空闲和运行中的会话，确认框默认选中“取消”。确认后，空闲会话删除成功，运行中的会话提示不能删除，结束后还能继续对话。重启后它和未选中的会话都还在。
- **F017、F139 · 粘贴。** Ctrl+V 粘贴两行中英文，换行保留在草稿中。换成一张 PNG，通过“添加 → 粘贴”只添加一个可移除的附件，正文为空。两种操作都没有自动发送或上传。
- **F078 · 模型目录。** 两个账号各发现并保存一次。重启后，容量、输出上限、输入类型和报价说明均未改变；只有编号的模型没有被补上猜测值。旧版本和账号不匹配的保存请求均被拒绝。
- **F083 · 计价单位。** 将一个账号的分母从 250 调到 1250，同用量的新估算从 0.144 降为 0.0288 美元。旧估算不变，另一账号的分母仍是 400。小数分母 1.5 被拒绝，重启后四笔历史均未改变。数值来自测试服务，不是实际扣款。

## 切换搜索服务会重发当前问题吗？

**F095 · 不会。** 在 GXDE OS 实机上，[从设置切换搜索服务](https://github.com/jiwangyihao/gxde-aios-v3/commit/0f4f3c03f1256502c6fa4c5b552bbf2e5690ad88)时，正在进行的搜索由原服务完成。下一次手动提问才使用新服务，两边各收到一次搜索。

选中的服务返回 503 时，桌面显示失败，没有把问题转给另一家。撤销另一家的授权后再试，结果相同。三场重启都保留了选择和历史，没有重发或写入。测试只使用独立显示和本机模拟的服务端，未访问商业服务。

## 在终端中止后，还能接着原会话问吗？

**F113 · 可以。** [修复前](https://github.com/jiwangyihao/gxde-aios-v3/commit/2d3b721965c7836726c45ab1e89f1eaa8903ac5e)，中止无头命令时，程序可能先关闭会话文件，再尝试写入最后一条记录。[修复后](https://github.com/jiwangyihao/gxde-aios-v3/commit/fdaf9958f91fb50643160afbc45e0986cab8fb1e)，程序等待同一次写入或关闭完成。这次中止返回明确的中止结果，退出码为 130，不再误报写入失败。

在 GXDE OS 实机的独立伪终端和无头进程中，两种入口中止后都能沿用原会话。无头命令中止时退出 130，只返回一条正文为空的中止结果。文件不可写时，正常结束和中止分别退出 1、130，均明确报告权限错误，没有给出最终结果。[中止与续问用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/34b4d1cd8c689d17bb8274813b08c3a963a9aec5)

## 命令行恢复时，为什么还要核对会话编号？

**F114 · 随包 CLI 按工作区和编号恢复。** GXDE OS 实机建立两个同名会话，从同一工作区的目录别名执行 `gxde-aios-cli acp --resume <编号>`，只恢复指定会话的历史。恢复不会发题；明确续问一次才产生一次新请求。

未知编号和其他工作区都被拒绝。外部 acpx 0.23.0 的同名缓存可能返回另一条记录，不能只看退出码。

## 用量为零和未报告有什么区别？

**F068 · [DeepSeek 用量修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/d39868dd863dea913e37f1d225c5bd53cfd2034b)。** 服务明确报零时，桌面显示 0。只收到输入 7、没收到输出时，保留输入 7，输出和总量都显示“未报告”。另一笔起始用量为空对象、最后一段没有用量，也没有补成零。

GXDE OS 实机正式宿主向回环服务发出 11 次请求，覆盖 off、low、high、max 四档。五笔 Pro 用量依次为 14、0、未报告、未报告、18。重开后没有新请求，事件、持久文件和投影摘要相同。

**换来源后，估价不会跟着型号走。** 在隔离宿主中，同一型号有三个来源。两处原生来源没有报告金额，也没有套用其他来源的价格。单独定价的对照来源记下两笔估价，分别为 0.000146 元和 0.000073 元。缺少缓存写入单价时不估价。改价和重启都没有改写五笔历史，未核实商业扣款。

## 换一轮搜索，引用和次数会串到上一轮吗？

GXDE OS 实机使用正式网页和本机回环服务完成七轮搜索，共七张工具卡、七项工具结果、21 次请求。重开保留七张卡，未重发模型或搜索请求。

- **F090 · 引用。** 同一网址改名、编号从 2 变成 1，或同一标题改用另一个网址，工具卡都显示本轮来源。第三轮没有返回来源，卡片报错，没有沿用旧链接。
- **F091 · 次数。** 第四轮百炼返回两个完成项，报告搜索 3 次，只记一笔 3 次。第五轮报告 4 次但没有来源，卡片报错，不记次数。第六轮改用外部搜索，上限 2 条、实际返回 1 条，均不计为百炼用量。
- **F093、F094 · 来源点击。** Exa 的引用、空结果和限流均通过，Perplexity 的答复与来源分开显示。首次在会话列表就绪前选行失败。等待工作区展开后按编号选行，两家各点击两次，四次均到达对应来源。

## 切换账号、套餐和搜索服务

实机用合成账号和本机回环服务核对套餐、模型与授权。以下分别标注使用桌面或宿主的操作。

r2 的[浅色](images/current-settings-model-search-saved-light-r2.png)和[深色](images/current-settings-model-search-saved-dark-r2.png)搜索授权原窗仅展示合成预置的独立授权已配置状态。两场均未写入凭据或发出模型请求，不作为下列操作的证明。

- **F059 · 账号被替换时不会改到同名新账号。** [编辑与删除](https://github.com/jiwangyihao/gxde-aios-v3/commit/33674544e491b85f8ddd2877cdf77f2e7b747dff)按账号标识和版本核对。取消旧草稿不写入；保存只提交一次旧账号的修改。删除冲突、回执丢失和重读失败后，冷开仍与宿主一致。
- **F065、F066、F067 · 百炼套餐与地区。** 实机在中国区和新加坡区各发送八次请求，套餐交叉使用时各有两次预期 401，未换端点重发。Standard 四地的模型目录和请求端点分别匹配。Token Plan 两区各七次请求，切换模型和地区再切回，重开仍保留选择。
- **查看地区不改变默认账号。** [新版设置窗](https://github.com/jiwangyihao/gxde-aios-v3/commit/4f1b6ae9fb96d6f6ef1900aad7d19b3feee5ad78)中，按顺序查看北京、新加坡、弗吉尼亚和香港的 Standard 账号，地址和模型随选择切换，新会话默认账号仍为北京。另用北京、新加坡的 Token Plan 账号分别打开设置，两地都显示本区地址和 `qwen3.7-plus`。六次按 Esc 都回到打开设置的按钮，没有写设置或发出模型请求。
- **F069 · Idealab。** 发现错误保留配置。显式移除后立即和重开均不可调用，普通账号仍可用。
- **F089 · 导出设置不转移搜索授权。** 实机两个独立宿主的导出文件均为 161 字节，不含合成凭据。目标端导入后未授权时不会发出搜索请求，单独授权后实收一次；撤销后不再外发，源端仍可用。

**读取失败后，点击与键盘恢复分开验证。** [旧版](https://github.com/jiwangyihao/gxde-aios-v3/commit/6946361a4950507ae19d9e19473f030b5e8d1ebd)的账号列表初读遇到 502，点击能恢复，Tab 却跳过了重读按钮。初读、编辑、删除及两种写后核对场景，均由测试端在宿主返回 200 后替换一次响应。初读没有写入，四种变更各只提交一次。另在浅色、深色下分别验证了目录发现成功和失败后手动重试，740×520 窗口内焦点和完整提示同屏可见。

[键盘修复版](https://github.com/jiwangyihao/gxde-aios-v3/commit/6a86cb603d0ed6f033b000c2e803439c8ac40c0b)里，浅色和深色下首个 Tab 都到达“重新读取账号”。按空格才补发一次读取；恢复后焦点仍在按钮，返回分区再按 Tab 才进入账号选择框。正常加载、延迟加载、切页和断开另作对照，六场均未写入账号。切页时原请求被取消，不代表已收到迟到的回复。

## 上一轮的回调报错，会打断后面的聊天吗？

**F108：这次没有。** 在隔离 Linux 上，同一个 Qt 聊天窗连续发送三问。第一轮的结束回调暂不返回，等第二轮完成且回复已显示后才让它报错。宿主只记录一次告警，报错前后的 25 条历史事件完全一致。随后发送的第三问正常完成。三个问题各调用一次模型，另一个订阅者按顺序收到了三个回合的完成事件。

本场使用[普通发行宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/05a52b9d46f43d428bfa8e9c484cde02943e9c70)和独立的 Qt 测试版 `4a62c8ec`。只验证人为推迟的回调失败，不代表逐个回调都有自动超时机制，也不是主线桌面或实机验收。

## 在网页里查看会话事件

**F120：普通网页默认不显示会话日志。** 在隔离 Linux 的[受测安装版](https://github.com/jiwangyihao/gxde-aios-v3/commit/05a52b9d46f43d428bfa8e9c484cde02943e9c70)中，通过宿主的配置补丁单独启用随包的 `@deepseek-ai/dsh-experimental-session-inspector` 后，右栏出现 `Session log → Raw log`。首次默认场取图失败，虽退出 0，仍不计通过；默认状态以另一次完整测试为准。

同一个会话在初始、等待用户回答和完成时，分别有 5、17、23 条原生事件。按序号和类型逐条核对，网页与宿主全部吻合。查看详情没有改变事件顺序。测试用的合成鉴权值和响应头标记均未出现在这三次历史快照、可见页面、表格和所选详情中。这不保证任意消息或原始事件都会自动脱敏，也不是实机验收。

## 确认删除前，账号已被替换怎么办？

如果另一端已把待删除的账号换成同名账号，旧确认不会删除替代账号。[修复后](https://github.com/jiwangyihao/gxde-aios-v3/commit/2bb9e8b5e98747fdf2d74a8ac84e4677342a263f)，设置窗会说明删除未获确认，不会自动重试，也不再提示用户去编辑账号。

浅色和深色各测一次。两个账号的名称、型号和编号末六位都相同。桌面只向原账号提交一次删除，收到冲突（HTTP 409）后重新读取一次列表，焦点回到“重新读取账号”。重启后替代账号、默认账号和其他两项都保留，没有新增写入。

同一 Linux 安装版还验证了三种情况：

- **另一端只删掉原账号。** 旧窗口仍收到 409，因为宿主先检查列表版本。独立调用方用最新版本请求删除同一个已不存在的账号，才收到 404。旧窗口没有收到 404。
- **删除成功，但回执没有送达。** 宿主已经删除原账号。桌面提示结果尚未确认，不会自动重试；之后加入的同名账号没有被误删。
- **冲突后暂时读不到账号列表。** 自动重读返回 503，账号选择和六个操作按钮全部停用。服务恢复后，按空格键激活“重新读取账号”，请求返回 200，列表恢复可用。

三场都只提交了一次桌面删除请求。关窗重开后，替代账号、默认账号和其他两项均保留，桌面只读一次、没有写入。这些是隔离环境中的安装窗测试，不计入实机通过数。

## 手动打开传送门后，把文字拖到其他窗口

[本次修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/c67b5897484d4a6d63983796bd9aa89520d2e9b6)让手动打开的传送门也能调出系统选窗网格。拖动中如果系统服务重新注册，旧操作不会取消新操作，也不会把新操作的结果当成自己的。系统拒绝后，按住鼠标再次经过入口不会改走备用网格。松手结束后，下一次拖动会重新判断服务是否可用。

在隔离的单屏 GXDE Wayland 桌面上，选中目标后，悬停时没有读取内容，松手后目标只收到一次，全部 41 字节与原文一致。另一场中，服务仍在运行，但消息总线拒绝了请求。桌面提示权限不足，没有重试或改走备用网格，目标没有收到内容。两场都没有更改暂存原文。这不是多屏或实机验收，也没有验证首次拖入图片时窗口是否越界。

**[未打补丁的合成器限制](#跨屏拖放账号撤销和文件恢复)。** 另在隔离的 1× 和 2× 双输出环境中测试。在 2× 屏打开网格，目标窗口收到一次 43 字节的原文；另一次选中后取消，目标没有收到内容。但从 1× 屏打开网格再移到 2× 屏时，系统窗口列表中有目标，网格里却没有，最终取消。次屏内收件成功不代表跨屏送达。

## 终端遇到错误参数会执行任务吗？

**F113 已在 GXDE OS 实机通过。** 用[新版完整安装包](https://github.com/jiwangyihao/gxde-aios-v3/commit/4f1b6ae9fb96d6f6ef1900aad7d19b3feee5ad78)验证交互终端和无头入口。缺少路径、重复指定配置和混用标准输入与正文等 10 组错误参数在两个入口均被拒绝。20 次都明确报错并退出 1，没有写入会话或调用模型。合法的标准输入只请求一次，返回一条完成结果并退出 0。

参数用例退出 0；外层检查将 6 条插件挂载记录误判为任务派发，退出 2。按[原用例判据](https://github.com/jiwangyihao/gxde-aios-v3/blob/3d179e4268f0b4017a01fc068f8ec816f2bb6b66/workspace/gxde-aios-plugins/test/f113-arguments.py#L97-L101)复核同场记录，这些事件都来自对应进程，未启动会话、模型流或请求。没有重跑或改写退出码。

## 同名账号替换后，列表读取失败怎么办？

[修复前](https://github.com/jiwangyihao/gxde-aios-v3/commit/a9925266599505d250efc6e783a15530ba723e7e)，另一端把账号 A 换成同名、同型号的 B。如果取消编辑时读取账号列表失败，再手动重读，列表里只有 B，模型下拉框却仍指向 A，旧草稿也能点保存。这次没有写入 B。

[修复后](https://github.com/jiwangyihao/gxde-aios-v3/commit/c0c3f54979fa11f78f431248c5b62eec9dfd94dd)，读取失败不再被当成账号删除。重读成功后，已删除的 A 和旧草稿一起撤下。即使只剩 B，也不会自动选择；手动选中后才能编辑。

在隔离的 Linux 安装窗中，取消编辑、主动刷新、保存冲突后三种情形都经历了读取成功、临时失败（HTTP 503）、再次成功。前两场没有写入，第三场只向旧 A 提交了一次，收到冲突（HTTP 409）后没有重发。三场均未写入模型设置。

[手动换号的提示也已修正](https://github.com/jiwangyihao/gxde-aios-v3/commit/6d957ed2fa202d818f1487544a10981e6930c913)。在 740 × 520 的设置窗中，取消编辑或保存发生冲突后，手动选择同名、同型号的新账号 B，模型设置读取成功，界面不再要求重新选择。另一场中，模型设置读取失败（HTTP 503），错误提示仍可见，选择框不可用。三场都没有向 B 写入设置。

该项尚未在实机验证。12 月 13 日 22:57（北京时间），另一项子任务测试因两扇用户窗口可见，在启动前让行并归还设备。当前图库没有上述换号状态，未用隔离截图替代。

## 消息发出后断线，切换对话会重复发送吗？

[双会话测试](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f7f2feba88a2ed63124ed71654e8d5fd7555f98)中，第一条消息已由服务端保存，桌面没有收到回执。重新连接时，桌面用原请求编号继续接收结果，没有补发。此时切到第二段对话发问，第二段先答完，第一段的回答随后只出现在第一段对话里。切回去时，两边各自的草稿也没有串到对方。

两段对话各发问一次，各调用一次模型。关闭并重新打开程序后，两段历史各有 16 条记录，逐条与关闭前一致，没有重新发问或调用模型。两个输入框重开后均为空，草稿只在切换对话时保留。这是隔离环境中的安装版测试，没有改动产品，也不增加实机通过数。

## 传送门尺寸与联网搜索

以下结果来自隔离的 Linux 安装环境，不增加实机通过数。12 月 13 日 21:22 和 21:58（北京时间），两次实机检查均发现可见的用户窗口。子任务和终端测试分别在启动前让行，设备已归还。

**传送门移出再返回。** 旧版偶尔把已经恢复的窗口从 420×260 撑到 420×286。[修复后](https://github.com/jiwangyihao/gxde-aios-v3/commit/cc79f1998c75509f16873129ae59e909a745e753)，浅色和深色下，拖入未勾选的 PNG 后移出窗口，再把指针移回，尺寸从 420×260 缩到 320×116，再恢复为 420×260。直接展开和返回后展开都已验证。[图库](GXDE-VISUAL-IMAGES.md#传送门内容工厂与结果窗)的首次进入图和移出图只展示各自的状态，不是返回后的实拍。

**跨倍率调整大小。** 先在 1.25 倍下拖动边框，保存为 502×302 逻辑像素。换到 1.5 倍重开，窗口管理器将实际尺寸对齐到 501×301，原偏好仍是 502×302。[修复后](https://github.com/jiwangyihao/gxde-aios-v3/commit/383f6cb48db69b4356ab824c349df8067f2e1c41)，再次拖到 544×344 只保存一次，移出再返回、关闭窗口后读回的都是新值。带系统顶框的实机首次拖入图片后是否仍越过屏底，尚未复验。

**Google 搜索的引用归属。** [同一会话连续两轮](https://github.com/jiwangyihao/gxde-aios-v3/commit/b04a65fddf45dd14d73e9a45b5365c9c11467dcd)各自编号，后一次缺少来源时不会借用前一次的引用。[一次提交两条查询](https://github.com/jiwangyihao/gxde-aios-v3/commit/46104267e82bb229599574a76df1a67e4db4e9a9)时，即使第二条先返回，结果仍按输入顺序显示。其中一条缺少来源时，整次调用报错，错误卡不展示另一条的引用。

**百炼和外部搜索分别计数。** [三场测试](https://github.com/jiwangyihao/gxde-aios-v3/commit/840ce5b4acaf354bcd2fe5b685066e93418cabb4)均先用百炼，下一轮再切换到外部搜索。百炼明确报告 3 次时记 3 次；未报告时按去重后的两个完成项记 2 次；虽报告 3 次却没有可核对的来源时，工具报错、次数留空。外部搜索的返回条数上限不计入次数。网页每轮显示的是一次工具调用，包括失败尝试。

七场搜索都用本地受控响应，重开会话后没有重发请求。没有访问商业服务，也没有测量实际扣费。

## 编辑账号、键盘操作与任务恢复

以下四项在隔离的 Linux 安装环境验证，不增加实机通过数。12 月 13 日 20:17（北京时间），实机仍有可见的用户窗口，子任务测试在启动前让行，没有改跑终端或拍摄界面。

**F059：编辑中遇到同名换号，取消后不再显示旧账号。** 另一端删除原账号、用相同名称新建账号后，旧版取消编辑只清草稿，重开才显示新账号。[修复后](https://github.com/jiwangyihao/gxde-aios-v3/commit/f72c0db01532397aad5d217a40d09a76f6cf6ac6)，取消不提交修改，列表自动重读一次。若改为保存，旧版本仅提交一次，收到冲突后也会刷新。两场都能用键盘继续编辑新账号，重新打开仍显示新账号。新提示待实机补拍。

**F136：辅助技术可以读到“桌面菜单”按钮的名称。** [修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/21c9ab8f091044f0c73a900f02e69eae39ecc34f)没有改动按钮外观。窄窗用快捷键进入设置，按 Esc 回到消息草稿；从菜单进入，按 Alt+F4 回到原按钮。两种方式都保留未发送的文字。宽窄窗在 1 倍和 1.75 倍下都能用键盘遍历八节设置。未测试读屏语音。

**F109：取消本轮，不影响上一轮还在运行的子任务。** [本地委派测试](https://github.com/jiwangyihao/gxde-aios-v3/commit/a3f8f2f05af744f247fa6a7f51fed8ac20422719)中，本轮已完成的结果保留，只有仍在执行的子任务中止，上一轮的子任务继续并完成。另一个进程重开同一父会话，三份子任务日志和原有 62 条父事件一致。只追加一条会话标记，没有调用模型或重新派发任务。

**F113：退出终端再续问，只发送新一问。** [无头入口测试](https://github.com/jiwangyihao/gxde-aios-v3/commit/16e905430d1cfbab30150fc48945e9c8c0254660)中，第二个进程读取原会话，旧问答作为上下文随新问题发送一次。实机首次提问、重开续问、指定不存在的会话依次退出 0、0、1，本机接收端分别收到 1、1、0 次请求。

## 搜索配置刷新与语音输入

**F095：断网时移除搜索配置，已打开的设置页也会更新。** 原先浏览器报告离线后，网页连本机服务的通知也停了，页面一直显示“已配置”。[修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/05a52b9d46f43d428bfa8e9c484cde02943e9c70)只针对使用默认连接方式、直连本机回环地址的网页。复验时，页面收到一次通知，重新查询后显示未配置。

移除 Messages 的配置后，在同一网页会话中连续提问两次。第一问没有提供搜索工具；第二问模型仍要求搜索，页面显示工具不可用。两个搜索来源均未收到请求。手动切回 Search API 后再问，只有它收到一次请求，返回 200。重启后保留了原选择和三轮历史，没有重发。[撤配与切回用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/322971b9984c7e8b1559201a783e3d3b612074ee)

**F095：选中的搜索来源连续两次报错，没有自动切回原来源。** 在同一会话中，用官方网页的开关从 Search API 切到默认的 Messages，保持原选项再问一次，最后手动切回 Search API。四轮提问由宿主接口提交，两个搜索来源均已就绪。[搜索切换用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/32f03409a236b0382088f86679d746b91c73f4e0)

每轮只有选中的来源收到一次请求，依次返回 200、503、503、200。两张错误卡展开后分别显示当轮的 HTTP 503，不是空搜索结果。重启宿主后，四轮历史和最后的选择都保留，没有重发请求。

**F144：录音中取消、浏览器拒绝麦克风权限，或取消语音安装引导，原草稿都能继续编辑。** 在正式安装的网页端，用 Chromium 合成音源开始录音。波形出现后点击取消，音频上下文从运行变为关闭，释放了一条音轨，没有启动转写。另一场中，浏览器拒绝麦克风权限，页面提示如何重新授权，没有取得音轨。[录音取消和拒权用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/11dc08b008f5424989a655a113bfbabbc242070c)

本地模型未准备好时，取消[安装引导](https://github.com/jiwangyihao/gxde-aios-v3/commit/e91d33dff5931078b3f3e18b93c4642f3cb196c6)没有启动录音。三场中，取消或关闭提示并续写都没有发出消息。手动点发送后，原会话均只提交一次，接收端收到一次，页面显示回复。

**F144：点“停止并转写”后，文字先进入草稿，不会自动发送。** 首次合成语音中的 “a test” 被识别为 “aest”，测试在发送前失败。换用另一条合成声线朗读同一句话，保留逐词检查。本地 SenseVoice 返回 “Hello world, this is a test.”，录音结束、音轨释放，识别原文追加到原草稿。手动点击发送后，原会话收到一次提交并完成回复。[转写用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/75553b3d6093a680add4bd99c503d19e4405b6bf)

以上为隔离 Linux 的合成语音用例。GXDE OS 的[实机复验](#原生窗口投递与语音输入)使用固定合成音频，取消和转写两场均正常退出。

## 传送门离屏底 76 像素时接收首张图片

**F053：现版无框传送门接住第一张图后没有越界。** 在隔离 KWin、Qt 6.8.2、1.75 倍缩放下，向[受测桌面](https://github.com/jiwangyihao/gxde-aios-v3/commit/4f1b6ae9fb96d6f6ef1900aad7d19b3feee5ad78)拖入与原机相同的 590 字节 PNG。[宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/6000703f2c92e375fede751094ccbf4c81ecca79)只保存了一份。首次显示“1 项”时窗口仍为 734×322 像素，随后上移 63 像素、增高 132 像素。从松手到稳定记录的五帧都在工作区内，离工作区底边至少 3 像素，离屏底至少 7 像素。

滚动后能看到完整底栏，两个开关均能切换并恢复。自动增高没有写入手调尺寸；手动调整后，隐藏、重开和退出都保留了 499×299 逻辑像素的偏好。旧版原机在带系统标题栏时曾超出屏底 173 像素。[手动打开时已移除系统标题栏](https://github.com/jiwangyihao/gxde-aios-v3/commit/5a7fb73ccbaf88651f97fbd6d0b49a5aafe0f0ea)，仍须在原机核对实际外框和工作区。

## 同名附件与跨账号费用

**F136：两份同名附件的操作现在能按位置区分。** 在隔离的 Linux 聊天窗里加入两份同名、等长、内容不同的 `report.txt`。预览、移除和允许上传原件这三种操作的无障碍名称都带有草稿中的位置，屏幕上显示的文件名不变。[附件修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/08b23d45a165cb6cf941b27f79ff035659bf117f)

用无障碍接口打开第一份，用键盘打开第二份。移除第一份后，焦点回到编辑器，草稿可继续输入。剩余附件恢复原名称，预览仍是第二份原文。三次按 Esc 都回到对应按钮。没有授权上传或发送消息，未测试读屏语音。

**F068 / F083：上游报零和未报告金额分开显示。** 两个合成来源使用相同模型，每笔都是 8 个输入、2 个输出 token。只改 B 的输入单价，计价分母仍为 250。以下是隔离安装件费用窗口的读数，不是商业账单。[费用对照用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/411083310d977b42f489b26455b0ba32062bc76e)

| 请求 | 来源 | 上游实报 | 本地估价 |
|---|---|---:|---:|
| 14 | A | 0.125 CAD | 0.075 CAD |
| 26 | B | 0 USD | 0.144 USD |
| 34 | B | 未报告 | 0.144 USD |
| 42 | B 改价后 | 0.375 CAD | 0.208 USD |

切回 A 后没有发新消息。重启后，最近一次请求仍属于 B，下次请求选用 A。历史费用没有重算，实报按币种分别合计为 0.5 CAD 和 0 USD。以上两组结果均不增加实机或视觉通过数。

**F068 / F083：Messages 费用页区分“未报告”和本地估价为零。** 用相同输入和型号发出四笔请求，每笔 12 个 token。原生来源没有实报或估价。另一来源的金额扩展依次返回零、缺项、0.125，但没有提供币种，因此三笔均未形成带币种的上游实报。

后一个来源的前两笔本地估价都是 0.04 CAD。将每千个输入 token 的单价从 5 CAD 改为零后，历史记录不变，下一笔估价才变为 0 CAD。切回原生来源并重启，费用页仍显示最近一笔请求，四笔历史均未重算，也没有发出新请求或查询余额。[四笔请求和八次窗口读数](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5ddfefa30ead5d521e1134f3704da39fae88d3c)仅为隔离验证，不是商业账单。

## 跨屏拖放、账号撤销和文件恢复

**F132 · 嵌套双输出已通过，实体双屏待验。** 在 GXDE OS 的私有 Wayland 会话中使用带补丁的合成器，按住文本，在 1× 主屏打开网格，保持同一次拖动移到副屏。原生网格改为显示副屏窗口。1×→2× 两场各收到 120 字节，1×→1× 一场收到 114 字节；每场只授权一次、读取一次，收到的原文与拖源逐字节一致。

**如何复验。** 在 [gxde-wlcom 2.3.9-gxde3 对应源码](https://github.com/GXDE-OS/gxde-wlcom/tree/1c3d0b77c0ac49c6c76f51b7a8cb97f72315bea8)根目录应用[跨屏补丁](../../workspace/gxde-aios-platform/portal-backend/linux/patches/gxde-wlcom-2.3.9-portal-output.patch)，按上游方式编译并在独立会话运行该合成器。仅升级客户端不会生效。用[原生拖放测试](../../workspace/gxde-aios-platform/tests/f132/gxde/)先在主屏打开网格，移到副屏，选择不与普通窗口重叠的缩略图区域。[实拍](GXDE-VISUAL-IMAGES.md#原生网格跨屏)中，选点横坐标为 1705，已超过普通窗口右边界 1650，仍在缩略图内。松手前接收窗没有读取内容。

**对照。** 同一批拖源、接收窗和平台客户端，在原版及同源码未打补丁版上先开网格再跨屏，副屏目标都没有出现在网格中，均未收件。打补丁后跨屏选中再取消，目标收到一次拖入，零次读取、零次投递。另在没有 Portal 服务的等倍率与混合倍率双输出上，均未调用 Portal 或误切目标；这两场不含拖放。

**此前的原版对照。** 在隔离 Wayland 双屏环境中，[受测安装件 `c67b5897`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c67b5897484d4a6d63983796bd9aa89520d2e9b6) 使用 gxde-wlcom 2.3.9-gxde3。两次都先在 1× 主屏打开网格，再按住拖到 2× 副屏。目标窗口已在副屏显示，`ListWindows` 也能列出它，但跨屏后两次各取的 11 个 `GetLayout` 样本都没有它。目标没有收到拖入事件，也没有读取或接收文本。取消后暂存内容和修订不变。

在原版等倍率和混合倍率的接口对照中，同一调用方把保留区域移到副屏后再次请求 `BeginPortal`，虽然返回 `true`，现有卡片和位置都没有改变。补丁让合成器在同一次拖动中随指针跨屏更新布局和命中区域。桌面不会取消后重新申请授权，也不会用本地网格接管这次拖动。

直接在副屏打开网格时，选中的目标收到一次完整的 43 字节原文，另一次选中后取消没有投递。以下 X11 对照验证的是其他操作路径。

- **F132：取消拖放后，目标窗口能立即收到按键。** 在 1× 和 1.5× 两个 X11 输出间拖动，先在主屏选定目标。按住 Esc 取消并松开鼠标后，不必先松开 Esc 就能继续输入。快捷键已被占用时，拖放安全取消，没有抢走焦点。[跨屏取消修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/f787475e74e9dbf44914cdc87fbfb61c4641f69e)

  两场取消均未投递，暂存内容不变。用同一窗口把原来的纯文本再拖到另一目标，只有新目标收到一次，19 字节与原文一致。

  **先跨屏再选目标，结果取决于窗口位置。** 手动把传送门摆在两屏交界，指针从主屏进入副屏后再选目标，只有选中的窗口收到一次完整的 20 字节纯文本。相同布局下，未选目标就取消，两端都没收到内容。

  对照场把窗口手动调到 550×380，完全放在主屏。两个副屏目标都能列出，但指针离开选择区时网格就收起了。继续拖到副屏再取消，暂存项仍在。这不证明网格会自动跨屏，也不代表 Wayland 或物理双屏通过。旧版网格测试的 29 项失败未在此版本重跑。

- **F080：撤销账号后，另一个窗口的旧草稿也不能用它发送。** 不刷新、不重开，直接发送已备好的草稿。两个窗口在重启前后共四次提示缺少凭据，两个接收端都没有收到新连接或请求。另一账号仍可正常使用。只验本地文件存储，不代表系统钥匙串或供应商端吊销。[双窗用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/b8d335d3a61e3e84a747b076125281970bb217c4)

  GXDE OS 实机使用 [`6a1c5c7a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/6a1c5c7a02991e6508d7857cfc80cfe87bce6125) 的账号模块与本地文件后端。导出文件不含两份凭据；取消导出或取消撤销都不写入。确认撤销 A 后，另一窗口的旧草稿和原会话均在建立连接前被拦截，重开仍然生效，B 可继续使用。目标端导入后须独立配置，只给 B 配置不会使 A 可用，源端与会话历史保持不变。
- **F145：只恢复选中工作区的同名文件。** 在隔离的 Linux [桌面安装版](https://github.com/jiwangyihao/gxde-aios-v3/commit/99fbc160b102d20467eda129cf3f221b74824f36)中，连接[受测宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/05a52b9d46f43d428bfa8e9c484cde02943e9c70)，预览工作区 A 的 `note.txt` 后按一次“恢复此文件”。只发出一次恢复请求，文件从 10 字节恢复为原来的 17 字节，换行格式也一致。工作区 B 的同名文件和区外回执没有变化。

  自动刷新、手动刷新和重开后都没有旧恢复按钮。两份会话历史保持不变，重开时没有再次恢复。这次没有重放旧请求，也不计为实机验收。

  [另一次宿主测试](https://github.com/jiwangyihao/gxde-aios-v3/commit/c7e10491f9d72e28c0a28d67036f154aab303fa6)在重启后再次提交旧请求，虽然 HTTP 返回 200，应用明确拒绝，文件未再改写。

## 终端与媒体能力

**F113：新版安装件保留交互终端和无头入口。** 重新生成的 283 项素材及许可记录已核对。服务器上已验证字符和图像显示、指针交互、首次启动与重开。仅输入或输出一端连接终端时，交互入口拒绝启动。无头入口的 3 个正常输入、9 个错误输入均符合预期。同一输入分别走两种入口，各发一次本机请求，回复一致。[源码与安装用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/9af375dccbb310102b2c956a714d271fb82aab5f)

12 月 13 日和 14 日上午的实机检查均在启动应用前让行。此后用新安装包在独立进程中完成终端验收，没有访问日用桌面或沿用旧包成绩。

**F127 / F128：未安装文件处理组件时隐藏入口。** [宿主测试](https://github.com/jiwangyihao/gxde-aios-v3/commit/8d7cb0ed809edc6f36e1bcc07d6a278eb792409d)确认启用后重启仍生效，停用后旧请求失效。传送门拒绝了 WAV 和带音轨 MP4 的转写请求，也拒绝了 PNG 去背景请求。

重启后，语音包已启用但本地模型未准备好。在桌面窗口逐项查看这三种文件的内容工厂、更多操作和行菜单，都没有误显示可执行的转写或去背景动作。浏览期间没有发出模型或语音请求，原件和暂存修订不变。安装本地处理组件后，见[逐文件确认、取消与保存的实机结果](#本地媒体与自动化任务)。

## 百炼搜索：结束响应只重复第二条时仍保留两条引用

**F091：[修复前](https://github.com/jiwangyihao/gxde-aios-v3/commit/d05865f03b6080ae80a98dd34a9b6bef78f5ea92)正文正确，但第一条引用丢失。** 隔离测试只发了一次百炼请求。回环服务先后返回两条已完成的搜索，结束响应只重复第二条。旧版只保留了第二条的标识和引用，该场失败，未做冷启动复验。

[修复后](https://github.com/jiwangyihao/gxde-aios-v3/commit/e2b3b30e705a1ae6ffb42a965611d8cc792f25b7)，两个标识和两条引用均保留，正文没有重复。保持两个标识不变，服务上报 2 次就记 2 次，上报 3 次就记 3 次；未上报时按两个已完成项记录并注明来源。重启后历史一致，没有再次发出请求。这是搜索用量，不是扣款金额。

## 隔离安装件：批量删除、模型目录、历史估价和附件键盘操作

下列结果来自隔离 Linux，使用与[受测版本](https://github.com/jiwangyihao/gxde-aios-v3/commit/3d9d5cbcab0beffc452f8be00951116ec9ee86c7)生产代码一致的已安装桌面和宿主。前三项通过各自的隔离验收，附件只记子项。没有增加实机通过数或视觉签收。

- **F005：批量删除后只重试失败项。** 首批逐项显示空闲会话已删除、运行中的会话被拒。等该轮正常结束后，用户用键盘重新多选，只确认删除之前失败的那一项。成功项未重删，两项未选会话没有收到删除请求，冷开后都还在，其中一项可继续对话。
- **F078：同一模型标识下的两份目录互不覆盖。** 两个账号各发现并保存一次。编辑后，名称、上下文容量、输出上限、输入类型和价格说明分别读回，只有标识的条目没有多出猜测值。独立调用方保持账号 B 不变，只改请求里的主体标识，宿主拒绝写入；两次提交过期版本也均被拒。重启后两份目录不变。
- **F083：改计价单位不重算旧记录。** 同一会话每次输入 8、输出 2 个 token。B 的计价分母从 250 改为 1250 后，新估价从 0.144 美元变为 0.0288 美元。切回 A，估价仍是 0.075 加元。分母输入 1.5 时没有写入。改价前已有的两条记录不变，冷开后四条历史逐条一致。这是合成报价，不是实际扣款。[目录与计价交叉用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/ba0e7fb62066bae676e2f16e0d3488ec5e3fced6)
- **F136：移除附件后仍可用键盘操作。** 用键盘添加两个附件并预览第二个，按 Esc 回到原按钮。移除第一个后，焦点回到草稿框，可接着输入。再预览剩下的附件，正文仍一致。操作期间仅三次只读状态查询，没有上传或发送；启动时另有两次包元数据请求尝试。不代表读屏语音或其他窗口已验。

## 搜索来源与调用次数：单查询隔离验证

以下各用一条合成查询，只连接本机接收端。结果不代表商业服务、真实收费、多查询或实机验收，不增加整行通过数。

- **F095：搜索服务报错后没有换用另一个端点。** 两个来源都已就绪。选中的搜索端点返回 503，原会话收到工具错误并继续回答；未选端点没有收到请求。重启后历史一致，没有再发请求。[会话用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/cec821da594c48fb165fbbeef7af8a4ce23aa602)
- **F090 / F091：另装可选搜索插件后验证。** Google 回答中两个分段的 UTF-8 引用范围分别对应原文和来源。百炼的同一搜索标识在分项结束和最终响应中各出现一次，按用量字段只计一次，没有再调用独立搜索。两场都沿用宿主的搜索入口，冷开没有新增请求。[可选插件和用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/d05865f03b6080ae80a98dd34a9b6bef78f5ea92)

## 后台作业和本地子任务：GXDE OS 实机验证

**F099：取消作业不等于撤销它已经写入的内容。** 在隔离 Linux 上，[正式宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/3fd13b2e55022cb0a210b1f99b8b8b1abba5da9d)按所属会话取消目标作业；重复取消返回“已结束”。已写入的 56 字节在宿主退出后仍是同一个文件、相同内容。同一宿主内，该会话新建的另一项作业正常完成；本场没有再冷启第二个宿主。执行、外层等待及收件均退出 0，未遗留子进程。

**F099 已在 GXDE OS 实机通过。** 12 月 13 日的两次检查都在启动前让行。12 月 14 日改用独立进程实测，[停止作业](https://github.com/jiwangyihao/gxde-aios-v3/commit/57469bf69ef7d63b3d0f21ce41bcf79f9fe52759)后再次停止返回“已结束”。宿主退出后，原文件的标识和 56 字节内容均未改变。同一会话的新作业使用不同编号，退出 0。没有访问用户桌面。

**F109：取消一项委派不会停止邻会话的任务。** [安装件用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/8db6f6f9ad1e3a5fa9de3cc68645b13595ced27d)直接使用正式宿主，没有开发树依赖。显式启用取消扩展后，取消 A 使其子任务释放文件和执行资源；当时 B 仍在运行，随后正常完成，A 也能再次委派。该场退出 0。默认未启用时，A 的子任务在父任务结束后仍在运行，用例以 3 报告“未启用”；换错宿主在启动 Node 前退出 2。这是本地委派的隔离结果，不增加隔离整行数，也不代表远程委派或实机通过。

**F109 已在 GXDE OS 实机通过。** 12 月 14 日在独立进程中显式启用本地委派，使用[安装宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/3fd13b2e55022cb0a210b1f99b8b8b1abba5da9d)和[取消用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/8db6f6f9ad1e3a5fa9de3cc68645b13595ced27d)。取消父任务，子任务随即停止读取并关闭文件，没有再报告成功。两次跨会话操作均被拒绝；邻任务继续完成，原父会话也能再次委派。三个子任务均释放资源。未连接用户桌面，未发出 HTTP 请求；不代表默认启用或远程执行。

## F059：同名的新账号不会接收旧账号的修改

在八节设置的 Linux 候选安装件 `b917c5e9` 上，另一个获准客户端把正在编辑的 A 换成同名、不同 ID 的 B。取消 A 的草稿未发修改请求；保存只带 A 原来的 ID 和修订发一次请求，宿主返回 409。两场都自动刷新一次，重启后仍是 B，B 的资料和凭据引用没有改变。桌面和宿主在两场的热、冷阶段均正常退出。

这两场只测编辑草稿的取消与保存，不代替删除操作、GXDE OS 实机或新版设置页视觉验收。没有拿隔离安装窗的截图替换公开图库。

## F061：无可用凭据时拒选 Vertex，不改变默认模型

在[受测 Linux 宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/3fd13b2e55022cb0a210b1f99b8b8b1abba5da9d)中，选定的凭据引用不存在时，Google 和 Vertex 都会在切换前报不可用。但未指定引用、也没有可用 Vertex 凭据或项目配置时，宿主反而接受了 Vertex 模型，改写默认值；随后新建的会话继承了这个不可用的模型。原来已选 DeepSeek 的会话仍能用自己的合成凭据完成一次回环请求。

上述缺陷发生在选模型时，不是 Vertex 鉴权成功。修前未向 Vertex 发题。修复后的[正式 Linux 宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/d305c99e637c9abc1bf4624e234eff469034402a)在写入前检查本地来源。解包件实测 14 次拒选（Vertex 13 次，Google 1 次）：没有新增请求、会话事件或配置与凭据文件写入。原会话能续发，新会话及冷开仍用原来的普通模型。

未指定引用但确有合成 Cloud Key 或已存 API Key 时，两类正例各完成一次本机回环请求。ADC 和服务账号仅验证本地文件准入，未使用真实云身份或迁移旧 CodeAssist 授权。

[指定来源的三阶段复验](https://github.com/jiwangyihao/gxde-aios-v3/commit/b1cea9391eef97643b6e4f86c6af6bfefdaf84bb)在隔离 Linux 和 GXDE OS 实机上均通过。普通宿主加载两项来源选择增量，使用合成配置与本机回环服务。十次选模因来源缺失或不匹配被拒绝，没有新事件、配置写入或外发请求。两次缺少指定来源的直接调用也在本机被拦截。只恢复 Google 时，Vertex 仍不可用。分别恢复后，普通账号五笔、Google 和 Vertex 各两笔请求均收到对应回复。两次冷开原有历史不变，没有重发，默认值和新会话仍使用普通账号。

## F068：DeepSeek 推理档与费用来源

在 [GXDE OS 实机受测版](https://github.com/jiwangyihao/gxde-aios-v3/commit/44ceba8c8014e8c730adc21d1b80741f05fdd990)上，两个合成账号分别向本机接收端发送请求。关闭、低、最高、高四档的四笔请求都返回 HTTP 200；接收端只收到对应账号的凭据。四笔响应均未提供金额或币种，不能把 token 数当成账单。

另在[服务器受测版](https://github.com/jiwangyihao/gxde-aios-v3/commit/716ea878cbe3cd181a4208de9a329336c2c5e5f6)，七笔推理逐笔核对账号来源、推理档和用量；冷开后记录一致，没有新增推理、目录或账号请求。两次测试都没有使用商业账号；还不能核对某笔请求的供应商收费，F068 不计整行。

## 切换工作区后收到旧排序回包

在 A 拖动会话，马上切到 B。如果 A 的排序因版本冲突被拒，旧版会在刷新前把 B 的列表临时排回默认顺序；用户仍选中 B1，B 的宿主记录并没有改动。[修复后的安装件](https://github.com/jiwangyihao/gxde-aios-v3/commit/81ed0bab57d2f713a4dac29e39cd697d145d729b)在等待新排序时保留上次确认的显示顺序和置顶状态，不允许基于旧顺序继续写入。迟到成功和迟到冲突两场均正常退出；冲突场在刷新前两次均读到 B3、B1、B2，选中项和标题都是 B1。B 在观察期间没有排序请求或写入。

上述两场仅验证跨工作区排序，不是 GXDE OS 实机复验。该版本另有一项置顶菜单测试失败，原因和修复单列如下。

**另一客户端先置顶或取消置顶时，已打开的菜单会怎样？** 旧版会重建会话行，导致菜单提前消失，焦点没有回到原会话的操作按钮；没有观察到旧版反向写入。[侧栏菜单修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/78f03337fa7933614498638fb653c15888674259)保留打开菜单时的会话和操作意图。对端的变更生效后，旧菜单项仍可见，但已禁用；关闭后焦点回到同一会话的操作按钮，而不是要求原界面对象继续存在。

在隔离 Linux 上，两份正式 Qt 客户端连接同一宿主。对端置顶、取消置顶、取消菜单三个场次，以及变更已送达后再完整点击的两个场次均退出 0；旧菜单一侧没有发出过期请求或写入。五场是安装件验证，不是实机验收。图库中的侧栏底部「更多」不是会话行菜单，不能用来展示本次修复。

**F124 的早期隔离测试**覆盖了单窗竞争和冲突后重拖。两笔 HTTP 均返回 200，但只有一笔排序写入成功；聊天窗从业务响应识别冲突，等待用户重新拖动。后续已在 [GXDE OS 实机复验](#会话拖排遇到并发修改)。

## 本机工具启动失败与恢复

[F115 修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/7ffabfe0441ddeae0f4af4c66a6b5fe0a3db0031)让「引擎连接」和「MCP stdio」里的对应条目都能说明服务未启动，并提示如何恢复。隔离安装件测试了两种错误：子进程直接退出，以及先输出诊断再退出。两场都没有把失败的工具显示为已注册。用户修正同名配置后仍为零个工具，明确重启后才注册一个；这里检验的是注册，不是执行工具。

修前两场因缺提示而失败；修后两场通过。九个阶段的可见文字、桌面标准输出和错误、两份应用持久日志均未出现合成命令、参数或环境标记。没有检查宿主自己的输出、系统日志或转储，也没有用服务器图当实机图。

**F115 在隔离 Linux 上通过了本机工具配置的界面与日志验收。** 在上述安装件上，[聊天用例](https://github.com/jiwangyihao/gxde-aios-v3/commit/d703b5d33f0b4e03af273305d03400d366819973)从设置保存、启用两项服务，再从实际聊天窗发送一条消息。健康服务接单一次，启动失败的服务零次。工具卡、会话记录和模型收到的结果一致。故障服务在探测和启动时均退出 42，桌面和宿主正常退出。

这次检查覆盖 8 个界面采样点、桌面的标准输出和错误输出，以及隔离目录中的两份持久日志。5 次用来确认日志采集生效的对照均命中，未发现合成命令、参数和环境标记。未独立采集宿主私有输出、系统日志或转储；不是实机或视觉验收。

## 工作区文件读取与恢复

GXDE OS 实机已逐项核对普通宿主的 77,100 个安装条目，以及文件读取和恢复的测试包，校验退出 0。F096 启动器取得设备锁后，因桌面尚在占用而在读取前退出 2，随即释放设备。目录浏览、指定行读取和 F145 文件恢复仍待实机执行。[受测宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/ae11b39423ba23954bad405663edb064d41054d5)

**F096：切换工作区后，同名文件没有串读。** 在隔离 Linux 上使用[普通发行宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/05a52b9d46f43d428bfa8e9c484cde02943e9c70)。切换会话后，DSH 网页的文件树只显示对应目录的标记文件。打开 `notes/note.txt`，再从读工具卡进入预览，A 定位到第 37 行，B 定位到第 61 行。网页加载多行预览；另用官方 Remote 客户端按当前会话只取一行，五次都与页面定位的内容相符。A 的原始返回保留了行尾的回车符。

第一组按 A → B → A 切换通过，随后冷开时测具没有展开 B，外层退出 1。修正测具后，用另一套临时资料冷开，按 A → B 验证通过。两组浏览期间文件未改写，没有新增模型或工具调用。未验证 Qt 或实机。

## 传送门展开时的三项服务提示

在隔离的 Linux 桌面，拖入一张 PNG，保持图片未勾选并展开“更多”。传送门从 420×260 自然展开到 420×430，同一行完整显示 OCR、语音和翻译均不可用。展开前后暂存项及修订相同，服务激活与模型请求均为零。这一状态的实机图仍待补拍。[受测传送门](https://github.com/jiwangyihao/gxde-aios-v3/commit/1bd76ec659679fb2b01bb37817bcb909bf016bac)

## F107：扩展权限和同名命令冲突已在实机验证

在 GXDE OS 实机上用[受限扩展宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/eb2ad99096218cab15fa86aad92e4bcaf33e1d98)分别验证两个包。80 次命令调用中有 20 次被拒绝。分别在收到响应头之前和读到部分正文之后撤销权限，两次都阻止了目标包读完整个响应，另一包仍可正常读取。同名命令发生冲突后，原命令仍能使用，冲突包没有留下已注册命令。

[独立对照](https://github.com/jiwangyihao/gxde-aios-v3/commit/74b4d74152ed335c7b2232a093f0590a0a957e2f)中，隔离环境不可用时，11 次调用尝试均未找到可用命令，两个本地接收端均未收到请求。两场只计一项；不代表浏览器或升级流程通过。

## 计价单位和模型目录：服务器已验，实机未计分

在同一会话，把自定义计价单位从每 100 token 改为每 1000 token。两笔都是 8 个输入、2 个输出 token，分别估算为 0.24 和 0.024 美元，不是实际扣款。零分母没有写入；重启桌面和宿主后，两笔历史逐字段不变，没有新请求或设置写入。

另在[两个独立的设置窗口](https://github.com/jiwangyihao/gxde-aios-v3/commit/3182833b72c6d10a8bb200cf32bb010aa24676a2)，A 保存新分母后，B 的旧草稿在桌面端被拒绝；另场在 B 取消，同样没有发送写请求。两场的宿主各收到一次初始化写入和一次 A 的业务保存，B 均为零。原供应商估价 0.17 USD（每 200 token 的报价）保持不变，新记录使用自定义报价，估算 0.034 USD（每 1000 token）；另一模型的人民币报价未变。这不是宿主收到 B 请求后拒写，也不是实际扣费。

模型目录只有在明确保存后才保留来源给出的容量、输出上限和报价；只返回模型名时，未知值仍为空。保存、拒写和冷开均在[同一服务器版本](https://github.com/jiwangyihao/gxde-aios-v3/commit/38b6f15eb0b61f36e0715dc40fe8092b89f2f683)核实。两项均不新增整行通过数，设置页仍待 GXDE OS 原机实测和目检。

F078 新增的是**首窗识别**，不是另一次保存测试。在隔离 KWin 上，原查询加上已知窗口仍只找到 10 个；按窗口资源类型查询，两次取得相同的 11 个，前后总数一致。主窗确认后再次读取，仍确认属于本次应用。此场没有打开设置或读写目录；测试角色退出 0，Qt 被回收（−9），观察器退出 1，外层退出 2。没有因此放行设置子窗或实机操作。

后续隔离测试实际按了一次「设置」。新窗属于同一 Qt 进程，是直接依附于原主窗的模态对话框。但在切换期间，已有焦点记录不能区分正常开窗和另一测试窗短暂获得焦点，两种情形的记录相同。测试在操作子窗前停止；开窗、错窗和断开观察三场均未读写模型目录，不签关闭回焦或实机通过。

## 会话费用：估算和上游实报分开显示

在[受测安装版 `94cc9815`](https://github.com/jiwangyihao/gxde-aios-v3/commit/94cc9815894c80b8103e01a3d28977ccd7823e39)的费用页，两笔相同用量（8 个输入、2 个输出 token）按每 100 和每 1000 token 分别估算为 0.24 和 0.024 USD。修改费率没有重算第一笔；关闭再打开桌面与宿主，两条历史逐字节不变。上游明确报零时显示 0，未报告时不补零。

只上报总量 10 时，热、冷两次打开都显示 10，输入、输出和估价仍为未知。用 `XXX` 作测试计价单位时，0.3 XXX 的估算保留原分母和费率修订。上游实报 0.125 USD 和 0.625 XXX 分列，不换算、不相加。

这是隔离 Linux 安装件的功能测试，不是实际扣费或 GXDE OS 实机验收。十次显式请求只到合成模型服务，冷开未重发，未查询钱包。四个桌面进程、四个宿主和测试入口均正常退出。现有图库没有打开费用页或展开用量明细的同状态实拍，不用服务器裁图替代。

## F073 QwenCloud Standard 按所选区域和币种估价

GXDE OS 实机向本机接收端发了七笔请求，每笔 8 个输入、2 个输出 token。中国内地端点用人民币，新加坡端点在已知国际工作区用美元，两者均按每百万 token 计价。四笔按公开参考价估算，一笔按自定义费率估算，两笔因依据不足保留未知。重新启动宿主后，七笔历史逐笔一致，新增请求为零，热、冷宿主和整场均正常退出。七笔都没有上游实报扣款。[实机受测版本](https://github.com/jiwangyihao/gxde-aios-v3/commit/f6d5dd58d4ea2e6ab07dcd89a2cd5a2452b0c747)

另在服务器验了缓存明细修复后的八笔请求。两笔有足够依据估价，六笔保留未知，独立上报的零美元与 0.125 美元均保留。冷开没有新请求。该修复只涉及宿主计费数据，桌面费用页另验。[后继修复与测试](https://github.com/jiwangyihao/gxde-aios-v3/commit/452c03627914f29a301517da7789265a22e9e9c9)

## F092：搜索限流后，聊天仍用原账号

在 GXDE OS 实机上配置两个使用同名模型的合成账号。选定其中一个后，DeepSeek 搜索收到一次 HTTP 429，工具明确返回错误，没有把限流显示成空结果。失败前后和关闭、重新打开同一会话后，五次读取的账号选择均一致；实际四笔模型请求只到选中的账号，另一账号零请求。

[受测宿主 `716ea878`](https://github.com/jiwangyihao/gxde-aios-v3/commit/716ea878cbe3cd181a4208de9a329336c2c5e5f6)和[复验入口 `3ddcc16e`](https://github.com/jiwangyihao/gxde-aios-v3/blob/3ddcc16ecebd667f6c37f0cb67ad3d71aacc1083/workspace/gxde-aios-plugins/test/native-search-account/replay.py)只连接本机接收端。热、冷宿主和整场均正常退出。本项只签“搜索失败不更换模型账号”，不代表商业服务、实际费用、其他搜索商或界面验收。

## F074：切换到 QwenCloud Standard 后不再使用旧套餐账号

在 GXDE OS 实机上，中国区和国际区分别验证了 Token Plan 切到显式配置的 Standard。每区先用套餐账号成功调用一次；切换后以及关闭、重新打开同一会话后，新账号都各收到一次认证拒绝（401）和一次成功响应（200）。四次拒绝均没有重试，也没有把请求发回仍可用的旧账号。两区测试和整场均正常退出，只计一个功能项。

[公开配置生成器](https://github.com/jiwangyihao/gxde-aios-v3/blob/3c1c5246821e4ff88164ad79317b698de528f93d/workspace/gxde-aios-plugins/examples/qwencloud-standard/configure.mjs)与实机使用的文件逐字节一致。[受测宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/44ceba8c8014e8c730adc21d1b80741f05fdd990)沿用默认重试策略，测试仅使用独立的本机 HTTPS 接收端和合成账号。Standard 不是内置预设；本次不验证商业服务、订阅权益、实际扣款或桌面界面。

## F085：不把没有依据的费率写入历史

GXDE OS 实机上，同一笔 8 输入、2 输出 token 按历史峰谷价分别估为 0.000032 和 0.000016 CNY。实际请求在有据费率截止前一毫秒写入 0.000016 CNY；正好到截止时，以及之后的两个时点，都不写估算。另一次请求分别保留了自定义估算 0.038 CAD 和上游实报 0.125 USD，没有混算。

[受测宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/fdfe182e5d23390dd2cb5e78a09cff548441bacf)包含[费率截止修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/a7635361402d75c27593add39a592b7c4e5812ec)。五次写入后，冷开读回历史无变化，未再发出请求或产生新流；业务和整场均退出 0。测试只用本机服务，不更改系统时钟，不代表实际扣款。

## F116：三种 MCP 连接通过 GXDE OS 实机验收

在同一台 GXDE OS 机器上，stdio、Streamable HTTP 和旧式 SSE 都能发现并调用同一个只读工具。每种连接都另起一次延迟调用并取消；服务端收到对应的取消通知，此后直到退出都没有返回该次调用的成功结果。旧式 SSE 取消后还能在同一连接上再次调用。它需要显式启用插件，不是第三种内置传输。

三项测试及整场均正常退出。使用[同一验证入口](https://github.com/jiwangyihao/gxde-aios-v3/commit/285a32780a7c2ae74576c1a9e9ffd513f3388278)和[已核实版本的宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/716ea878cbe3cd181a4208de9a329336c2c5e5f6)，只连接本机服务。本项原先已计入隔离验收，此次只增加实机通过数，不涉及图形界面、远端鉴权或商业服务。

## F116：三种 MCP 连接的隔离验收

Linux 服务器上，三种连接分别发现并调用了同一个只读示例工具，返回了预期正文。每种连接都另起一次延迟调用并取消；直到服务退出，都没有收到这次调用的成功回复。以下不是 GXDE OS 原机结果。

| 连接方式 | 单独核对的行为 |
| --- | --- |
| stdio | 卸载工具后，协议协商进程和提供工具的子进程都正常退出。 |
| Streamable HTTP | 服务端收到与调用 ID 匹配的取消通知，未访问旧式 SSE 入口。客户端卸载后服务仍在监听，所有者关闭后才停止监听。 |
| 旧式 SSE（显式启用插件） | 使用一个事件流和同源 POST。取消后，在原连接上再次调用成功；卸载时连接关闭，服务由所有者关闭。它不是原生客户端的第三种传输选项。 |

[复验入口](https://github.com/jiwangyihao/gxde-aios-v3/commit/285a32780a7c2ae74576c1a9e9ffd513f3388278)使用公开基线 `7ec9da6f` 的示例和已安装的 `716ea878` 宿主。测试未连接公网服务，不代表远端认证、商业服务或桌面窗口已验收。

## F114：写入后丢失回包，恢复不会再写一次

在隔离 Linux 上，[正式 acpx 与 DSH 的两种断线测试](https://github.com/jiwangyihao/gxde-aios-v3/commit/760318517daa0b339ff51af50a02211d49a66896)均先允许一次向测试文件追加标记行，并确认写入已同步。第一场在宿主已经记录工具成功后丢失完成回包；第二场在同步之后、宿主记录工具结果之前中断。原调用方两次均报告失败，新进程恢复的都是原会话。两个测试文件各从 13 字节变为 50 字节；恢复后内容和摘要不变，新增标记各出现一次，没有重复写入。

两场的区别在于宿主能证明什么：第一场保留原成功结果和摘要；第二场标为 `TOOL_OUTCOME_UNKNOWN`，没有把磁盘上已写入的标记当成工具成功回执。被动恢复均未重发提问、审批或模型请求。`session/resume` 回复只含配置，不能单凭连接恢复推断上一操作成功；随后另一次明确发起的请求有独立审批。这不证明旧 `session/load` 或所有调用方已迁移，也不是实机验收。

### 取消回复后断开，再连接会怎样？

在隔离 Linux 上，用 acpx 0.23.0 连接[已安装的 DSH 0.2.2-rc.1 宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/05a52b9d46f43d428bfa8e9c484cde02943e9c70)。两个会话都在生成回复时，只取消其中一个。取消调用返回后，客户端仍收到了一段已生成的文字；原提问最终返回 `cancelled`，宿主记录为用户中止。另一个会话正常完成。

新进程用 `session/resume` 恢复原会话，响应只含配置，未重发旧问题，也没有调用模型、工具或审批。随后主动发出一个新问题，模型只收到一次请求，能沿用旧的读取结果。测试文件在取消前读取一次，恢复和新问期间均未再读取。另一会话的历史没有变化。本场不计为实机验收。

### 审批还没答复，客户端就断开了，会执行吗？

没有执行。在隔离 Linux 上，测试程序只终止了等待审批的客户端。[已安装的宿主](https://github.com/jiwangyihao/gxde-aios-v3/commit/6946361a4950507ae19d9e19473f030b5e8d1ebd)在连接关闭后将原申请记为取消，随后正常退出。新进程恢复原会话时保留了历史，没有重发旧问题、工具调用或审批，也没有请求模型。

恢复后，测试客户端明确拒绝了另一笔新申请。两次申请涉及的文件都没有被打开或改写。邻会话仍能读取自己的文件，原会话再提问时模型只收到一次请求。本场使用 acpx 0.23.0 和 DSH 0.2.2-rc.1，不计入实机验收。

## 同一插件在两个原生宿主上如何工作？

**F122 · 双原生宿主实机通过。** GXDE OS 上的 [GXDE Qt 桌面](https://github.com/jiwangyihao/gxde-aios-v3/commit/71b9b51f6dbee8e792268cb91080c15e7007850c)和 Windows x64 上的 [DSH Go 2.1.0](https://github.com/ccch1mneyyy/dsh-go/releases/tag/v2.1.0) 各自打开[工作区插件的会话置顶面板](../../workspace/gxde-aios-plugins/packages/workspace/src/panel.ts)。两端收到同一份 `gxde-plugin-workspace` 0.1.0 声明，`session-pin` 已就绪。两套原生界面各用一条测试会话，共用一套正式 Cordis 插件后端。

两端各按一次“置顶此会话”，面板变为“当前会话已置顶”，置顶列表只增加对应会话。再按“取消置顶”，面板与列表都恢复。第三次点击后，在请求到达插件前归档该会话，再放行原请求。两端均提示“请选择未归档的工作区会话。”，置顶列表保持为空。

Qt 端在独立 Xvfb 显示中操作并拍图；Windows 端在非活动桌面用原生辅助功能接口读回控件、按钮和提示，并核对同一进程的请求。Windows 截图是白帧，不作为成像证据。以下历史记录中的 Java、Node、Web 和 SDK 调用方不算第二个原生宿主。

**Windows 退出修复。** [DSH Go v2.1.0 原版](https://github.com/ccch1mneyyy/dsh-Go/tree/605d8742fd3441e8242e39ae1f65b8e4abe0f572)和未修改的重编版在非活动桌面关窗时都返回 `0xC000041D`。窗口销毁过程中，回调再次访问了正在释放的 Flutter 控制器。只更新 GXDE Qt 不会修复原版 DSH Go。

在同一台 Windows x64 设备上，除启动程序外，三个版本的 399 个文件逐一相同。修复版在引导页和会话置顶面板分别用标题栏关闭按钮与 `WM_CLOSE` 退出，四次应用自身的退出码均为 0，未留下应用窗口。面板两场分别完成置顶和取消置顶，状态与服务端读回一致。

**本地重编 Windows x64 启动程序。** 在本仓库根目录运行以下命令。第一步需要联网、Git 和 Python 3.11+；[构建脚本](../../workspace/gxde-aios-platform/third-party/dsh-go/build-windows.py)会获取固定版本的上游源码和编译依赖，自动应用[退出补丁](../../workspace/gxde-aios-platform/third-party/dsh-go/patches/v2.1.0-windows-close.patch)。第二步需要 Windows x64、Visual Studio 2022 的“使用 C++ 的桌面开发”工作负载和 Windows SDK。也可以把第一步生成的整个 `runner` 目录复制到编译机。

```powershell
python workspace/gxde-aios-platform/third-party/dsh-go/build-windows.py --prepare runner
.\runner\build.cmd
```

将[上游 Windows x64 2.1.0 压缩包](https://github.com/ccch1mneyyy/dsh-Go/releases/tag/v2.1.0)解压到新目录，仅在这份副本中用 `runner\dsh_go.exe` 替换同名文件。不要覆盖原安装或混用其他版本。上述两步生成的程序已在 Windows 实机打开欢迎页，收到 `WM_CLOSE` 后应用进程返回 0，未遗留窗口。此方法供本地自用，修改版再分发须遵守[上游品牌和素材条款](https://github.com/ccch1mneyyy/dsh-Go/blob/v2.1.0/ASSETS.md)。

## 第四批：旧 Java 客户端能连接，但部分方法不兼容

**F122 · GXDE OS 实机复验：取消后重开原会话。** 原版 Java 客户端连接[随包 DSH 宿主 `b4a47a03`](https://github.com/jiwangyihao/gxde-aios-v3/commit/b4a47a03798d76771e354899950d74446ead2d5d)，先显示中英文回复片段和工具失败记录。此时尝试重新加载会话返回 `-32602`。主动取消后，接收端读到连接关闭，原请求以 `cancelled` 结束。旧扩展 `setProvider` 仍返回 `-32601`。

重启客户端和宿主后，`session/load` 恢复了同一会话、原文和工具失败记录，没有新建会话或重发旧问题。手动续问后，第二轮正常完成。两轮共收到三次回环请求，接收错误为零。

**F122 · 独立 Node 调用方。** 在 GXDE OS 上，[命令行样例](https://github.com/jiwangyihao/gxde-aios-v3/commit/46722d32a7eadc7573e3236e301c3ee092f3f098)使用 Node 24.12.0 和 MCP SDK 2.2.0，通过私有 stdio 启动相邻的文本服务。`identity` 返回示例版本和来源，`limits` 返回只读限制。指定无效主题时退出 1，不传主题时打印用法并退出 2。

一次初始化中，`unknown` 返回 `-32602`。取消第 4 号请求后，服务端销毁 500 毫秒计时器，没有发出迟到回复。第 5 号请求在同一连接上读到 `limits` 正文，服务端正常退出，无待处理计时器。Java 和 Node 都是调用方；这两场不验证原生插件面板。

**早期版本的兼容性对照。** 在 GXDE OS 真机上，原 Java 客户端连接随包 DSH，完成握手并新建会话。此前测试重复创建隔离空间，在握手前被系统拒绝；[修正后的测试入口](https://github.com/jiwangyihao/gxde-aios-v3/commit/2460d87a51f412c3dde49d3512af4804db8c1215)复用已经核实的无外网环境，未改变设备权限。

| 原机操作 | 实际结果 |
| --- | --- |
| 握手、新建会话 | 返回协议版本 1 和新会话；回复 ID 均与请求一致。 |
| 切换会话模式、设置模型、列出认证提供方、读取当前提供方、载入旧会话 | 五次均返回 `-32601`（方法不存在）。客户端正常退出不代表这些操作成功。 |
| 在无模型服务的环境中提问 | 返回 `-32603`，原因为连接被拒；Java 退出 1，没有模型回答。 |

用同一份旧 Java 客户端，在隔离 Linux 服务器上连接[原版 GXDE AI Core 1.0.1-beta2](https://github.com/GXDE-OS/gxde-ai-core/releases/tag/1.0.1-beta2)，结果与上表不同：握手成功，账号列表返回 11 个预设、0 个账号，当前账号为空。没有活动账号时，认证和新建会话均返回 `-32000`；载入一个从未创建的会话返回 `-32603`。未发送模型请求，也未在没有会话的情况下试切模式或模型。原版只作旧客户端的协议对照，不是运行 DSH 插件的第二个宿主。

另在 Linux 服务器上，两种界面打开了同一会话：Qt 显示了插件面板，但收到的图片没有预览入口；官方 Web 能预览相同的 170 字节 PNG，却没有该包的面板。命令行和 SDK 也使用同一 DSH 内核。这场对照不验证双原生宿主。

**F122：插件面板能否读到正确会话的图片？** 在一个已安装的 DSH 宿主上，[可复跑的测试](../../workspace/contracts/protocol/attachment-panel/run-isolated.sh)提交与桌面测试相同的 4×3 PNG（170 字节）和 66 字节文本。接收端从实际输入算出图片面积 12、文本长度 66；面板按会话或消息读取，返回原 PNG 字节以及与会话事件一致的正文和答复。

同一宿主上的另一会话只收到自己的纯文本结果，用上一会话的消息编号也取不到图。未提交图片、会话不存在、匿名读取（HTTP 401）和损坏图片分别核验；损坏图片未产生聊天事件或模型请求。此项只验证一个宿主返回的面板内容，不代表界面已绘出该图，也不是第二个独立宿主或实机验收。

**同一正式宿主上的补充测试。** 隔离 Linux 上，原版 Java 客户端的正例在同一会话完成两轮回答。取消场中，回环端点写出了流片段，但取消前未观察到 Java 控制台显示片段；Java 发出取消后，同一会话正常续答。Java、Host 和转发器均退出 0。

两场仅连接一个正式 DSH ACP 宿主，不证明第二宿主或 F122 整行。外层端口过滤仍为 STOP：取证记录四次指向 `127.0.0.1:53` 的 UDP `connect()`，被两个模型端口的白名单排除。该观测只证明连接调用，不证明实际发送 DNS 查询；聚合 STOP 保留。测试使用 loopback 合成端点，不计实机或整行。[受测 Host `44ceba8c`](https://github.com/jiwangyihao/gxde-aios-v3/commit/44ceba8c8014e8c730adc21d1b80741f05fdd990)

**允许一次和拒绝一次，文件实际读了几次？** 在同一版 DSH 宿主的两个独立服务器场次，原版 Java 客户端用默认选项答复“允许一次”时，工具打开并读取了测试文件，返回了该文件的内容。加 `--deny-permissions` 后，工具返回“用户拒绝读取”；文件没有被打开或读取，内容未进入工具回复。两场审批请求都只发了一次，答复编号与原请求一致，文件未变。Java、宿主和转发器均正常退出。此处验的是旧客户端在一个宿主上的行为，不是第二宿主或实机验收，也不改变此前两轮对话和取消测试的外层结果。

## 第四批：用量缺报、报价来源与历史估价

本次增加三项。三项均在 GXDE OS 真机上使用随包宿主和自有回环服务验证；不代表商业服务可用、实际扣费或费用窗口通过。

- **F060 · Gemini 用量缺报。** [受测版 `7803215e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/7803215e0b77ed9dab0a3fbfb750af1d9fbb1385)能区分未报用量与明确报零。只报部分计数时不补总数，末尾空分片不覆盖已有计数，续答也不继承上笔用量。8 次受控请求包含图片和一次工具读取；冷开读回没有新请求、流或工具调用。
- **F064 · 同名模型的来源。** [受测版 `3fd13b2e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/3fd13b2e55022cb0a210b1f99b8b8b1abba5da9d)从两个来源取得同名模型：A 只报容量 16384，B 只报加元单价。实际请求和冷开后的历史均按各自来源保留字段；B 的估算为 0.000608 CAD，修改当前单价不改变旧记录。
- **F084 · 历史费率。** [受测版 `7df6a318`](https://github.com/jiwangyihao/gxde-aios-v3/commit/7df6a318be64a069218785e6421dc412d6456512)对同一笔 8 输入、2 输出 token，按两期 Mistral Large 4 费率分别估为 0.00001924 和 0.0000098 USD。记录包含来源、日期和计价单位；费率空档不估算，冷开结果不变。

[后续计费修复 `716ea878`](https://github.com/jiwangyihao/gxde-aios-v3/commit/716ea878cbe3cd181a4208de9a329336c2c5e5f6)在 Linux 服务器上验证了金额与单侧 token 分帧到达时的四种顺序：已知计数不丢，缺失侧不用于估算整笔费用，明报金额只计一次。这不是三项真机重测，也不计作 F085 修后实机通过。

## 第四批：模型目录为空时保留配置

**F071 · ModelScope。** 在 GXDE OS 真机上，`03dcb6e5` 从空配置启动后自行注册 ModelScope。保存有效模型后，自有接收端依次返回空目录和 HTTP 503，原配置都未被覆盖；冷启动后仍能用原模型完成一次请求。这项验证针对随包宿主，不代表上游服务发生过故障，也不签设置界面。

## 第四批：从工具结果分支，保留上游实报费用

- **F008 · 从消息分支。** 在 GXDE OS 上，从助手消息和已完成的工具结果各自打开“从此处分支”。工具卡修复版 `524515b7` 的子会话保留到工具结果（事件 16），不含后继助手消息（事件 19）。父历史未变，只新增一个分支，没有重发提问、调用模型或重跑工具。此处计功能通过；新菜单的截图另作视觉验收。
- **F082 · 实报费用。** 宿主 `2d3f3ad9` 在同一会话记录三笔相同的 8 入、2 出 token：上游分别报 `0 USD`、不报金额、报 `0.125 USD`。原生流、会话记录、汇总与冷启动读回均能区分三者；冷开未发模型请求。这是宿主记录验证，不是商业扣费或费用窗口验收。

## 第三批：MiniMax 工具流与 Z.AI 字段拒绝

与 F072 分列，本批比上次公开的 70 项增加 F070、F072、F075 三项，均用 GXDE OS 原机、正式安装件 `44ceba8c` 和自有回环接收端。

- **F070 · MiniMax。** 随包 `minimax/MiniMax-M2.7` 使用 Anthropic Messages。工具参数 JSON 分四段送达，含跨包 UTF-8 字符；参数还不完整或已经完整但尚未收到结束标志时，均未执行工具。结束后标准 `read` 只读取指定行一次。第二笔请求的工具调用 ID、参数、结果和最终应答均与宿主记录一致。HTTP 400 对照没有执行工具。
- **F075 · Z.AI。** 随包 `zai` 对 `zaiToolStream`、`qaUnsupportedField`、`forceAdaptiveThinking` 三项配置逐项返回 `settings/rejected`，并指出被拒字段。配置和修订不变，出站请求为零。实际携带 `tool_stream` 的请求被自有接收端以 HTTP 400 拒绝，会话报告 `INVALID_REQUEST` 并点名该字段，没有删字段或重发。前后两笔正常请求均完成。

两个专项的宿主子进程、驱动均退出 0。结果不证明商业服务、额度或回答质量；受控接收端的 400 也不是对公网 Z.AI 行为的判断。

## 第三批：Kimi 思考能力按声明选择

**F072 是第三批首个整行。** [正式安装件 `44ceba8c`](https://github.com/jiwangyihao/gxde-aios-v3/commit/44ceba8c8014e8c730adc21d1b80741f05fdd990)使用随包 DSH 的 `moonshotai` 适配器，在 GXDE OS 原机向自有回环接收端发送七笔请求。Kimi K2.6 选 `off`、`low` 时，`thinking.type` 分别为 `disabled`、`enabled`；K3 选 `low`、`high` 时，`reasoning_effort` 与所选值相同。

两种合成模型用来区分名称与声明：名称含 `thinking` 但明确不支持的模型不发送思考字段；名称中性但明确支持的模型发送所选强度。一次不支持的选择被拒绝，未发出请求。宿主和驱动均退出 0。此项不验证商业账号、服务可用性、回答质量或 Qt 设置界面。

同期三项未计整行：F008 的成功工具结果可读，但该卡自己的分支菜单不可达；F078 仅读回目录，没有获权保存及冷重开证据；F082 的上游明报零、缺报和明报正值在宿主流中均未保留金额，原缺陷仍在。

## 第二批封存：代理设置与 17 项结果

**F142 是本次唯一新增的整行。** 在 GXDE OS 25.5/X11 上，[正式桌面 `44ceba8c`](https://github.com/jiwangyihao/gxde-aios-v3/commit/44ceba8c8014e8c730adc21d1b80741f05fdd990)的十步均通过。直连 A、经代理 A 到 A、经代理 B 到 B 的登录、RPC 和实时握手均由对应 TCP 接收端确认。取消 B 的草稿后仍用 A。关闭再打开只保留三项非秘密路由设置；认证未恢复，代理返回 HTTP 407，未建立隧道。绑定 B 后尝试 A，界面明确拒绝，两个源站和两个代理都没有新增请求。未见凭据标记错投；两次桌面进程及驱动均正常退出。只验证自有 HTTPS 接收端和回环代理，不涵盖系统代理或商业账号。

| 17 项结果 | 条目 | 实机计数 |
|---|---|---|
| 整行通过 | F062、F063、F142 | 前两项已计，仅 F142 新增 |
| 部分验证 | F052、F055、F059 | F052 后续已实测[全屏时的显隐和后台授权](#全屏时隐藏传送门)；F055 后续已实测[置顶提示](#手动传送门的置顶提示)；F059 后续已实测[账号编辑与删除](#账号被替换时的保护与传送门服务提示) |
| 已报缺陷 | F126 | 第二批的文本与 PNG 内容工厂缺少本地媒体服务提示。后续先在[隔离桌面](#传送门展开时的三项服务提示)核对，再在[实机上复验图片展开状态](#账号被替换时的保护与传送门服务提示)。 |
| 缺前提 | F017、F030、F031、F041、F051、F053、F056、F133、F135、F139 | 当时缺少系统剪贴板、原生桌面服务或合成器、显示配置、独立登录或物理触摸。后续已实测 [F031 窗口网格降级与切换](#窗口网格降级与切换)、[F051 待办重开与撤屏恢复](#待办重开与撤屏恢复)、[F053 换倍率恢复](#传送门换倍率后恢复位置和大小)和 [F135 文本拖拽预览与收件](#文本拖拽预览与收件)。 |

## 第二批：两种流式协议

F062 和 F063 各新增一项。GXDE OS 25.5 原机运行[安装件 `44ceba8c`](https://github.com/jiwangyihao/gxde-aios-v3/commit/44ceba8c8014e8c730adc21d1b80741f05fdd990)所附的正式 DSH `0.2.2-rc.1` 和 Node `v24.12.0`，对照[矩阵基线 `0410479f`](https://github.com/jiwangyihao/gxde-aios-v3/blob/0410479fd8fe09f23d75b6d7002134603a6007dd/workspace/contracts/COVERAGE_MATRIX.json)测试。两项只使用隔离的本机回环接收端，专项进程和驱动均退出 0；未访问商业端点，不涉及 Qt 或已退役的自研账号实现。

- **F062 · OpenAI-compatible Chat Completions。** 成功场跨 UTF-8 分片接收参数；参数已齐但尚未收到 `finish_reason: tool_calls` 时，工具仍未执行。收到结束标志后，标准 `read` 只执行一次，结果以原调用 ID 回传。HTTP 400、401、429、503 分别映射为 `INVALID_REQUEST`、`AUTH`、`RATE_LIMIT`、`SERVER`；损坏流和提前 EOF 分别为 `MALFORMED_RESPONSE` 和 `TRANSPORT`，达到长度上限与用户取消分别以 `max-tokens` 和 `aborted` 结束。这八个异常或取消场景均未读取文件。
- **F063 · Anthropic Messages。** 两次真实 `POST /v1/messages` 均在私有回环内。第二次请求保留 `thinking → text → tool_use → tool_use` 的顺序和模拟签名字节。两个工具 ID 各自关联正确的 `tool_result`、错误标志和会话事件：一次读取成功，一次文件缺失，终态 `completed`。这验证协议回传，不验证签名真实性或模型质量。

第一批 18 项已有 10 项整行通过、7 项部分验证、1 项停测；这 10 项已包含在此前的 67 项中，不重复计数。

## F044 停止朗读与切换宿主

`44ceba8c` 的传送门分别朗读两条合成英文。两个独立 FFplay/Flite 子进程各读取对应原文并产生非静音 PCM。第一条点“停止”，第二条在播放中切到“聊天宿主 2”；两次都只停止了相应语音，另一个音频对照继续输出。两个原暂存项及修订均未改变。

测试使用私有 SDL 磁盘输出，未操作物理扬声器或系统剪贴板。Qt 和驱动退出 0；对照进程由测具停止，退出 123。图库中的[朗读预览](GXDE-VISUAL-IMAGES.md)展示界面，不用静态截图证明播放或停止。

## F100 网页抓取：成功和失败均显示最终来源

GXDE OS 25.5 的 `44ceba8c` 使用两个独立的 Qt 会话和两个本机测试来源。第一场经 302 跳转后，工具卡显示最终地址、HTTP 200 和服务器实际返回的正文。第二场经 307 跳转，最终 HTTP 响应也是 200；工具因不支持 `application/octet-stream` 报错，卡片同时显示失败原因和最终来源地址。

每场均只有 1 条用户消息、1 次工具调用和 1 个结果，不带账号凭据。驱动、同一个 Qt 进程和宿主均退出 0。早先一次因测试资料目录不符合隔离条件退出 1，没有发出网页请求，不计通过。[宿主专项入口](../../workspace/gxde-aios-plugins/test/web-fetch-origin-host.mjs)

## F004 手动标题与 F136 弹窗停点

在 GXDE OS 25.5 的 `44ceba8c` 上，先验证普通会话能产生自动标题，再验证用户改名遇到迟到结果时的行为。生成候选、用户命名、释放候选、流结束的事件顺序依次为 54、56、57、58。切回会话后仍显示用户输入的 `My river title`。Qt、宿主和驱动均退出 0，15:03:24.373756（北京时间）还锁，F004 整行通过。[会话标题入口](../../workspace/gxde-aios-desktop/qml/ChatNavigation.qml)

在 `44ceba8c` 上，F136 测具等待“添加文件”菜单项超时。后续已在原机完成[原生文件选择器与同名附件复验](#原生文件选择器与同名附件)。

**早期服务器对照。** 在[受测版本 `51035b71`](https://github.com/jiwangyihao/gxde-aios-v3/commit/51035b71ec792d9113cbe57e91df16e5f176ffe0)，键盘和鼠标都能从聊天输入框的“＋”打开“添加文件”。取消后焦点回到原按钮，不用另行移焦，按空格即可重开。两次确认后，本地草稿依次显示 `keyboard.txt`、`mouse.txt`；取消不增加附件，正文不变。

服务器 15 项界面检查均通过，Qt、驱动和宿主正常退出。操作期间只多了一次只读状态查询，没有上传、发送消息、修改宿主记录或调用模型和工具。

## 补充实测：分叉、拖排、通知、传送门和网页抓取

- F021：早期在专用原生接收器核对了两条通知的导航与过期处理。后续已在 [Dunst 实际横幅](#后台审批通知)上通过复验。
- F058：早期在 KWin 提供窗口列表时，原会话已能正常收发。后续已通过[窗口导航不可用时的实机复验](#窗口导航不可用时继续聊天)。
- F100：实际宿主的九个回环用例包含两跳 302→307→200、空结果、HTTP 503、传输失败与取消。被拒的跨源目标收到 0 次请求，取消后的下一次返回 200。此项已计通过，不重复计分。
- F008：正式窗口显示了原工具结果。在已鉴权的宿主接口上，助手消息（序号 19）和工具结果（序号 16）各分叉一次。两个子会话均保留正确的事件前缀，新增发题、模型和工具执行均为零，Qt、宿主与驱动均退出 0。两个 Qt 菜单入口未同时取证，故只算子项。
- F124：早期两窗先后拖排，宿主、事件流和磁盘均记录 ABCD → DABC → DBCA，Esc 和原地松手均零写入。后续已验证[两个客户端按同一修订并发修改](#会话拖排遇到并发修改)。

### F124 两窗同时拖排，只有一个顺序生效

在两个 Linux 安装窗中同时拖动同一份会话列表，两次 HTTP 响应都是 200。宿主只保存一次顺序，发出一次变更通知。另一窗收到 `workspace/order-conflict`，显示冲突并刷新列表。按 Esc 取消或在原位松手都没有写入。重启宿主和两个窗口后，两窗读到相同的顺序和修订，全程没有自动重试。[受测版本 `e5d372b0`](https://github.com/jiwangyihao/gxde-aios-v3/commit/e5d372b075f58249a3db1070147c1efd3f04c2a3)

另一项测试在拖排请求处理前删除了一个会话。宿主拒绝使用旧修订的请求，已删除的会话没有重新出现在列表中。这里使用服务器上的两个 Qt 窗口；[原机并发测试](#会话拖排遇到并发修改)使用一个 Qt 聊天窗和一个官方无界面客户端。

### F124 与 F136 在同一安装件上的复验

在合并后的 Linux 安装件上，使用同一个桌面程序和配套宿主，各跑一次双窗拖排和“添加文件”。[受测合并版本 `0e8e1b8d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0e8e1b8daf544a385bb5393cc8919ed5b04bf0f1)

- **双窗拖排。** 两窗从同一修订提交，共保存一次顺序、发出一次变更通知。另一窗收到冲突提示，只重新订阅了一次工作区。关闭后重新打开两个窗口，无须输入就读到相同的五项顺序和修订。取消、原位松手、自动重试与冷开各产生零笔排序写入。
- **添加文件。** 15 项检查全部通过。键盘和鼠标各取消一次，焦点都回到原来的“＋”，按空格即可重开。确认后，两个附件按选择顺序进入本地草稿。操作后只有两次只读状态查询，上传、发送消息和宿主写入均为零。另有两次包元数据 GET 尝试发生在启动时。

两项的桌面、宿主和测试进程均正常退出。此次仅补服务器功能记录，实机与视觉验收沿用各自的原始记录。

## F104 代理待办与用户待办

在 GXDE OS 25.5 的 `44ceba8c` 上，从真实待办窗口创建两条用户事项并勾选一条。标准 `todo_write` 连续写入代理待办两次，投影序号从 3 变为 4。每次从用户待办服务和 Qt 窗口读回的仍是相同两条，ID、修订、顺序和勾选状态都一致。[专项入口](../../workspace/gxde-aios-plugins/packages/todo/test/desktop-agent-todo.test.ts)

通过原生菜单退出后，在同一份私有资料与同一个宿主上启动第二个桌面进程，仍读到相同的两条用户事项。代理的两次写入均已持久化，模型请求为 0。驱动、两个 Qt 进程和宿主均退出 0。此前另一次 Alt+F4 收窗后等候进程退出超时，保留为失败记录。

## 写入结果、扩展授权与 SDK 会话恢复

三项均在 GXDE OS 25.5 上使用正式安装件 `44ceba8c` 验证，专项来源 `89ea04d4`。F098 经过桌面实窗，F117 与 F119 在正式宿主入口操作。

| 项目 | 实机结果 |
| --- | --- |
| [F098 文件编辑与写入](../../workspace/gxde-aios-plugins/packages/workspace/test/file-write-host.mjs) | 重新打开原会话，三张 Qt 卡片分别显示写入成功、冲突失败和拒写失败，正文与各自宿主回执一致。文件内容保持原结果，工具重放 0 次。驱动和宿主退出 0；采集完成后测具以 SIGTERM 结束 Qt（-15）。 |
| [F117 扩展示例](../../workspace/gxde-aios-plugins/packages/workspace/test/mcp-legacy-install-host.mjs) | 显式批准后离线安装；一次允许只执行 1 次，拒绝或撤回均执行 0 次。迟到的回复未恢复授权，卸载成功，专项退出 0。 |
| [F119 正式 SDK 会话](../../workspace/contracts/protocol/sdk-consumer/external.mjs) | 外部程序用正式 SDK 连接三代宿主，按 B、A 顺序恢复两个会话及各自工作目录，仅 A 继续操作。7 次拒绝检查通过，旧记录未被当作原生会话，模型请求 0 次，专项退出 0。 |

## 功能冲刺首批：文件搜索、项目记忆、同名技能

三项均在 GXDE OS 真机上运行 `44ceba8c` 所附的正式 DSH 宿主，使用临时合成项目和本机回环，不涉及真实账号，也不算作 Qt 窗口验证。

| 项目 | 实机实际观察 |
| --- | --- |
| [F097 文件搜索](../../workspace/gxde-aios-plugins/packages/workspace/test/file-search-host.mjs) | 搜索运行 9 次。恰好 100 个文件或 250 条命中时不截断；101 个文件或 251 条命中时可见结果截断，从完整结果仍能找回少显示的各 1 项。核对 106 份来源文件。 |
| [F105 项目记忆](../../workspace/gxde-aios-plugins/packages/workspace/test/project-memory-host.mjs) | 两个合成项目分别写入标记，切换后只显示本项目标记；换进程、开新会话后仍不串项。未调用模型。 |
| [F106 同名技能](../../workspace/gxde-aios-plugins/packages/workspace/test/skill-conflict-host.mjs) | 七种状态验证：同名时明确提示采用哪个来源；移除高优先级副本后，重新读到用户副本。只验发现与加载，不声称执行过技能。 |

首批时 F098 只有宿主结果，第二批才补齐同一批会话对应的三张正式 Qt 卡片。F096 首批实机记录了越界目录和无权限文件被拒。普通文件按工作区边界拒读已由服务器验证。[后续实机进度](#工作区文件读取与恢复)

## 分词和真实地址：签收的四张原窗

以下都是 `1b26f962` 在 GXDE OS 上的原窗，只使用示例文字和地址。左上是零选，右上是在同一窗口按住鼠标跨行选中 4 个词；末词 `notes` 完整可见。下排是在 420 像素宽的传送门点“查看地址”前后，地址没有打开或下载，关窗后焦点回到原按钮。

| 操作前 | 操作后 |
| --- | --- |
| ![分词初始未选](images/visual-001-words-default.png) | ![跨行滑过四个词后高亮，计数为四](images/visual-001-words-selected.png) |
| ![查看地址、复制地址、整理空白和起草待办均未折行](https://raw.githubusercontent.com/jiwangyihao/gxde-aios-v3/7d8a15e1e7a68c27494d391a2c1ee43a6fc0049a/docs/real-device-qa/images/visual-005-actions.png) | ![真实地址正文完整，底部为确定和复制](images/visual-005-address.png) |

新版传送门会把链接名称和原始地址分开显示。[查看新版实测](#传送门多格式复制)。

## 聊天输入框的隔离对照

[23 张候选原窗与逐图摘要](GXDE-VISUAL-IMAGES.md#聊天输入框隔离)覆盖首页 4 张、菜单 7 张、普通聊天 3 张、Code 3 张、双会话草稿 2 张和配色 4 张。仅作输入框外观对照，不增加实机通过项。历史提问卡出现时取代了聊天输入框，不在此次换图范围内。

- **程序。** 运行 [`e02b2e4d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/e02b2e4d381cdcec9571ea51124de3965a380cb9) 的 Release 桌面程序（ELF SHA-256 `1bb2e41069bff522331331e44cea776b5d8b3429d02bde5080c37e1fa0514643`），配用 `0.1.0+r135.linuxpack1` 完整安装的依赖与本机宿主（deb SHA-256 `8826849b31774fdcf6ad6efc882a203784284faee6e08bd531aea6623ac7bbe3`）。对照程序是该包原带的 `e810edbd`，不是候选。
- **环境。** Debian 13.8 x86-64，普通用户，断网容器内独立 Xvfb、D-Bus 和合成资料，Qt 6.8.2 / xcb 软件绘制，无桌面合成器。简体中文，96 DPI、1×，首选 Noto Sans CJK SC，实际字形与字号未测。12 场桌面均正常退出，10 场本机宿主也正常退出；两场配色未启动宿主。
- **同条件复拍。** 父版与候选各拍 4 张首页和 6 张标题菜单，900×620。逐张对照后核算整窗，两版变化限于输入框周边；摄影背景下浅、深色的 RGB 单通道最大差值分别为 3、4，无背景时分别为 1、5（满量程 255）。这不是与原版小埃或旧版 GXDE OS 实拍的像素比较。

## 联合版：用同一张摄影壁纸复查首页和菜单

`81409ecf` 的浅色首页、关闭壁纸和菜单已勾选三态通过了人工目检。深色八个状态中，每帧扫描 475,888 个内框像素，全透明点为 0；T 型接缝 4× 裁区内全部像素均不透明。外窗圆弧的抗锯齿不与内部接缝混计。以下两张保留同一签收版本、同一照片及各自的菜单状态。

| 深色首页，应用内已选实景照片 | 同一安装件的深色菜单，背景项已勾选 |
| --- | --- |
| ![深色首页，摄影背景已开启，菜单关闭](images/current-home-dark-photo.png) | ![同版深色标题菜单，窗口背景已勾选](images/current-menu-dark-background-on.png) |

摄影：[黄石国家公园大棱镜泉](https://commons.wikimedia.org/wiki/File:Grand_prismatic_spring.jpg)，Jim Peaco／美国国家公园管理局（PD-USGov-NPS）。

### 同一联合版的主聊天

`81409ecf` 的历史签收保留：浅色无壁纸下，展开和收起思考内容时表格均宽 527 像素，阅读列宽 530 像素。`524515b7` 改了成功工具卡的分享入口，三张旧聊天图随之撤下。历史浅色无壁纸的[思考收起态](images/current-chat-collapsed.png)来自 `34881735`，摄影壁纸展开态仍待拍。

另在 GXDE OS 实机私有 X11 中，分别点开 r2 合成会话「整理本机样例」的思考内容（[浅色](images/current-chat-reasoning-plain-light-r2.png) / [深色](images/current-chat-reasoning-plain-dark-r2.png)）。正文和两行清单可见，工具卡仍收起，无分支菜单，历史未改写，无新推理或工具调用。每场两种取样只收一张，不证明同窗切换主题，不扩大四组历史签收或功能、设备验收范围。

## 设置与空待办：已目检的页面

[七节版设置](https://github.com/jiwangyihao/gxde-aios-v3/blob/53b6d663831bdd7bf8886e256e9b4e7a880a8b48/docs/real-device-qa/GXDE-VISUAL-IMAGES.md#设置七节)的首节「引擎连接」、当时的末节「连接代理」和 004 空待办的画面已获认可。待办 `3c481966` 与原版为同一状态：自然打开，深色，320×136、1×。原窗可见「0 项」；同步状态由辅助功能描述及取景前后同一宿主的已认证空列表确认。43,308 个内框像素没有一个完全透明。

![已同步的空待办原机窗，左上显示零项](images/todo-empty-synchronized.png)

r2 八节版的[简体中文社区扩展原窗](images/current-settings-community-zh-r2.png)另列：未连接服务器，网页扩展和形象显示均关闭，形象包目录为临时空目录。只用键盘导航，未刷新、授权、启用扩展或打开浏览器，不替代旧版已连接的扩展列表或原机 `fr_CA` 页签复验。

## GXDE OS 首页与标题菜单：实景壁纸下复拍

`93e0e3a5`，900×620、1×，浅色和深色各取八帧。使用同一张应用内壁纸，分别打开、关闭背景并核对菜单勾选。每帧按窗口几何扫描 475,888 个内部像素，全透明像素均为 0；每帧另留原始 RGBA、品红衬底和 T 型接缝 4× 裁片。这是该版本在 KWin 下的结果，不是整组外观签收。

## 12 月 9 日 · GXDE OS 功能实机通过 57/144

### 桌面原生能力与会话验证

**F025 会话选模。** 两个测试账号都有同名模型。在正式选择器切换四次，选择本身没有发出请求；六次明确发送均到达相应账号和模型，对照会话不变。

**F077 发现新模型。** 正式宿主三次向两个测试目录发出请求并发现新 ID。已有配置和两个会话选用的模型都没变，没有推理请求。本项没有测试桌面发现按钮或保存新模型。目录请求和零写入另由宿主记录核对。

**F081 断线后的用量。** 原窗口重新订阅同一会话后，本次用量仍是 87 个 token：非缓存输入 72、缓存读取 11、输出 4。重新订阅没有再发题。

**F101 一次许可不跨工作区。** 两个工作区各有一个同名文件。在第一个窗口点「仅允许一次」，文件只读了一次；在第二个窗口拒绝，没有执行读取。两个原文件均未改变。

**未通过的三项。** F005 能多选会话，但宿主不支持永久删除，没有逐项删除回执。F078 没有已注册的模型目录保存接口，未能验证元数据保存后重开。F082 的两笔测试请求，一笔明确返回 USD 0，另一笔没有费用字段；正式宿主和窗口都显示「未报告」。这不是商业扣款测试。

**F103 任务依赖。** 在 GXDE OS 原机启用官方团队工具后，A 未完成时领取 B 返回 `TEAM_TASK_BLOCKED`；完成 A 后 B 才就绪，显式领取才开始。旧修订的修改被拒，五笔日志冷读一致。本项没有图形面板或模型调用。

**F140 生成参数设置。** 默认温度和 Top-p 均显示不能保存的原因，配置修订未变。将支持的输出上限改为 77，再冷开一个 Qt 进程，回环模型实际收到 77，没有温度和 Top-p 字段。

**F010 成功回执丢失（旧版 P2）。** `bf97cb9a` 的窗口只点击一次发送，但宿主收到了两笔 RPC ID 和请求 ID 均相同的发题。宿主去重后只留下一条用户消息和一次模型调用。[修复后的实机复验](#回执丢失与跨会话重连)同时核对了原始请求和历史记录。

### 历史、媒体草稿与桌面服务

**F028 托盘隐藏与退出。** 通过正式应用注册的托盘菜单事件隐藏与唤回同一个待办窗口。退出独立待办后，聊天草稿及暂存条目保留。随后全局退出，Qt 自然退出 0，外部自有 DSH 仍在。

**F086 余额请求失败。** 用测试资料启用余额扩展。受控 HTTPS 回环首笔返回 12.34 CNY；下一次 503 明确显示失败，清除旧金额，也没有把失败记为零。两次查询均未调用模型。

**F087 不支持的中转余额接口。** 只向测试中转站匿名查询元数据。端点返回 404 后，正式扩展显示「不支持此余额接口」，没有继续发送认证额度请求，也没有调用模型。

**F131 拖入音频后无需先勾选。** 旧版拖入 PCM 后有读取按钮，但点击失败，要先勾选。修复版 `99f629e9` 上，同一文件在两种状态下都显示 0.375 秒、576.0 kbit/s；暂存修订未变，也没有启动播放器。原来已验的格式读数不重复计分。

**F009 旧对话归档可逆。** 导入合成的旧 chat.json，在只读归档中查看原有的 read/denied 与审批 rejected 记录，恢复出的 307 字节文件逐字节匹配输入。冷开另一个 Qt 进程后仍是同一归档，打开及恢复期间没有创建会话、发题、上传或执行工具。

**F131 音频时长与码率。** 原机属性窗对 24 kHz、24 bit 的整数 PCM 显示时长 0.375 秒、码率 576.0 kbit/s。可变码率 MP3、格式块不完整的 WAVE 及截断 RIFF 都显示未知，并各自说明原因，没有打开音频设备或修改暂存项。

**F088 容量、费用与钱包分栏。** 切换两个真实会话后，分别看到容量、单次及累计用量、没有可核验费率时的不可估价，以及「尚未查询」的钱包。3 次显式模型请求完成，只翻页时余额查询次数为零。

**F047 模型图片描述草稿。** 纯文本模型明确提示不支持图片，保留文字与原图。切到支持图片的模型后明确再发，实际收到原 82 字节 PNG，摘要一致。两次显式尝试共触发一次模型调用。

**F143 切换数据目录。** 将桌面数据目录从旧位置切到新位置，之后选择只读目标收到 EROFS。定位文件的 inode、修改时间与 SHA-256 均未改变。三个不同 Qt 进程的窗口几何只写入当时的活动目录，非活动目录写事件为零。

**F079 上下文窗口覆盖。** 从原来的未知容量起，0、负数、小数及超出安全整数范围的值均被拒绝，配置修订未变。只对所选模型写入 88,000 后显示真实分母，清除覆盖后恢复未知。三笔请求的输出上限始终为 128。

**F076 推理强度。** 支持的测试模型选高强度后收到 reasoning_effort=high；在同一模型恢复默认后，下一次请求完全省略强度字段。不支持强度的文本模型没有该控件，也没有收到强度字段。三次接收记录均与宿主相符。

**F045 模型翻译草稿。** 同一正式 Chat 先显示原文、提示和中英翻译方向，加入目标草稿时上传、模型和发送计数均为零。明确点击发送后回环模型仅收到一次，文本与草稿一致。

**F046 图像文字提取草稿。** 原 PNG 加入指定会话后可在本机预览、关闭预览，期间无上传或模型调用。明确发送一次后，本机接收端才收到相同 MIME、长度和 SHA-256 的图片。

**F023 附加说明与消息来源。** 在 `bf97cb9a` 的正式聊天窗发问时，DSH 分别记录了直接输入、来自用户配置的附加说明和系统规则。受控模型以 `user` 角色收到前两者，以 `system` 角色收到系统规则。清除配置并冷启后，同一会话的下一条上下文快照不再包含旧说明，权限保持原值。两次宿主各有一次发送和一次模型调用。配置通过正式 DSH 用户资料加载。

**F123 消息版本树。** 在同一条消息上执行一次「编辑并分支」，版本窗中的原消息、编辑后的消息及分叉位置与宿主记录对应。点开删除政策只显示说明，没有删除请求。重启桌面和宿主后，原文和修改后的正文均能从版本窗读回，冷开没有新增模型请求。

### 暂存服务不可用时的聊天

在 GXDE OS 25.5 原机上，`bf97cb9a` 的暂存服务请求返回 HTTP 404，Portal 显示「暂存区只读」。切到同一桌面进程的 Chat，用户发送一次，同一 DSH 宿主下的受控回环模型回复一次，原会话正常完成。上传和暂存写入均为零。

后续已在无窗口导航服务的 GXDE OS 环境中完成 [F058 通知、暂存、内容工厂和聊天复验](#窗口导航不可用时继续聊天)。

### 聊天核心功能

聊天批次 16 项全部实机通过。受测版本 `bf97cb9a`，GXDE OS 25.5 上的正式 Qt 6.8.2 聊天窗、DSH 宿主和受控本机模型。每项有独立运行记录。

- **F001 新建、发送和取消。** 在窗口里只新建一个会话。第一笔回复完成，第二笔按停止后，原会话的结束原因记录为用户取消。两次发送对应两次模型调用。
- **F003 两个会话并发切换。** A、B 各发送一次，同时保有两条回复流。B 在前台时，A 的增量只进入 A。切回 A 可见续写，最终两份正文各归原会话。
- **F011 流式 Markdown。** 分片到达时，窗口已显示中文、加粗文字、行内代码和代码块；第一笔最终正文的 UTF-8 与源文逐字节相同。第二笔在窗口按停止后保留已收到的中文前缀。第三笔由本机模型返回 HTTP 422，原窗显示失败，历史仍能区分完成、用户取消和错误三种状态。
- **F014 关窗保活。** 收到第一段后关闭聊天窗。隐藏期间原回复继续生成，重开同一会话可读到中间增量与完整结尾，宿主只调用一次模型。
- **F006 重新生成可追溯。** 从消息气泡确认重新生成，正式宿主的分支回执关联原会话、子会话和分叉位置。两笔请求各有独立标识，子会话模型收到与原消息相同的文本。
- **F007 编辑期间旧回复的归属。** 原回复仍在生成时编辑并分支。子会话的模型收到编辑文本，随后释放旧流，晚到正文仅写入原会话，当前子会话保留编辑后的历史。
- **F015 取消文件选择。** 在正式文件选择器输入自有测试文件后点取消，返回后草稿没有附件。没有上传、提交消息或调用模型。
- **F016 多窗附件投递。** 两个独立窗口从真实拖源各接一个不同文件。每个窗口只出现自己目标会话的附件，切换再返回可恢复。两个文件摘要及两个进程、窗口身份已核对，上传和发送均为零。
- **F018 图文附件与缺文件。** 从正式多选窗口选取 UTF-8 文件和 PNG，明确发送一次。目标会话的本机模型收到完整的 36 字节文本（含中文、换行和 λ）以及 99 字节 `image/png`，图片 SHA-256 与原件一致。另选一张图，再移走原件，窗口提示文件名并保留草稿，没有新增上传、发送或模型调用。
- **F012 工具卡与思考显示。** 正式 `read` 成功、文件缺失和用户中止时，原窗的工具卡与宿主记录按调用 ID 对齐，切换会话仍各归其主。展开后能读到受控模型生成的测试文本。
- **F019 提问答复。** 前台提交沿原回合继续。超时后须明确选择「作为新回合发送回答」才产生第二回合，使用同一个调用 ID。前台取消与超时后本地忽略也各有独立回执。
- **F049 暂存区加入目标草稿。** 分两次加入文本和 PNG 时没有上传、发送或调用模型。另一会话没有这份草稿。目标会话明确发送后，模型只收到一次，文本和图片摘要与暂存原件一致。
- **F002 同名工作区按宿主归属。** 两个 DSH 宿主各有一个 `same-project`。从宿主选择器往返，只有所选宿主的会话出现在原窗，两个工作区和会话身份都不同。
- **F020 拒绝后切换权限模式。** 先在窗口拒绝文件读取，再从同一窗口切到只读模式。模式切换成功，原审批依然为拒绝，实际文件读取为零。
- **F022 中止后重启宿主。** 实际读取成功后在原窗口停止回合。从设置重启 Qt 直接管理的 DSH，旧子进程退出，新进程归同一 Qt。原会话和已提交工具结果自动恢复，重启前后均只有两次模型请求。
- **F024 容量未知的处理。** 同名模型的已知路由显示上限 1,000,000、上次输入 12,500 和 1.25%；未知路由显示已用 83、上限未知，没有百分比。选择未知路由后，保护性失败在实际派发前发生，原路由用量不变。

### 单实例与待办

在 GXDE OS 25.5 的 2560×1600 内屏上，从正式桌面项启动待办。以下三项使用同一安装件，进程实际加载了 Qt 6.8.2、GXTK7 `c69c9a0e` 和 Bernese `dd60c118`。

| 功能 | 原机结果 |
| --- | --- |
| F029 · 单实例与窗口唤醒 | 再次启动待办，原窗口保留草稿和事项。随后打开传送门、聊天、待办，始终是原桌面进程和同一个 DSH Host。四次再次启动均正常退出。 |
| F027 · 待办独立入口与离线状态 | 仅停测试 Host，待办提示同步已暂停，保留原事项，禁用添加。编辑后隐藏再唤回，草稿完整。Host 冷开读回同一事项的 ID、修订 1 和未完成状态，冷读没有写入。 |
| F050 · 待办增删、完成与持久化 | 同机两个独立 Qt 进程显示两个同名事项。一端勾选目标后，另一端按旧修订删除，服务明确拒绝。重新选择另一事项才删除成功。Host 和两窗冷开后均读到原目标，勾选、修订 2 保留，冷开零写入。 |

受测桌面为 `00db0074`、`e05ac6ee`、`0e31da21` 的组合，ELF SHA-256 为 `89e20218b5127b090566b13ffca99036970e130ba1496bba98445ba923d7cd25`。Host 源码为 `9cc6a1bb`。三项结论均对应这份安装件。

### 桌面批量实测

本批在同一台 GXDE OS 原机跑完 18 项，16 项通过，F026、F035 两项失败。加上前批三项，累计 19/144。通过项分别对应 `700d2c2d` 或 `bf97cb9a` 的真实安装窗和随包入口。

**F032 全局拖入与自动面板。** `bf97cb9a` 在关闭自动弹出时保持 Portal 隐藏；开启后持有真实拖拽，原本隐藏的面板在放下前映射，源窗保有焦点。取消零写入；明确投递仅新增一次暂存，无模型调用、上传或消息发送。

**F035 修前反例。** 在 `bf97cb9a` 上，固定项拖出后保留，按 Esc 取消时目标未收件。未固定项送给 XDND v5 目标时，目标实际收到 19 字节并发送肯定 Finished，源窗口仍提示保留，宿主未收到移除请求。当时据此重新打开该行。

**F035 修后通过。** Linux xcb 发行构建现在要求编入 XRecord 源端拖放回执观察器。在原设备、原 SDK 和同一 XDND v5 目标下，固定项交付后保留，取消时目标零收件。未固定项被确收后，宿主只移除原 ID 一次（修订 4→5），对照项保留。受测 ELF `8b591021`。[修复提交](https://github.com/jiwangyihao/gxde-aios-v3/commit/a9c5cbd6de85d7257aa83a1f3490406d6b2cb6ff)

**F013 首屏和会话切换。** `bf97cb9a` 在空首屏显示问候语。A→B→A 的普通动画双向各采到 16 级，减少动画时为一级。正式宿主仍只有原两个会话，切换没有新建、发送、上传或模型调用。

**F034 暂存排序与批删。** `bf97cb9a` 已按原 ID 排序。一个窗口开批删确认，另一窗新增后，旧确认保住全部四项；按新修订只删除两个原选项。

**F125 待办拖排冲突。** 同一原机两窗提交原始拖排请求，先到者生效，旧顺序修订收到 todo/stale-order。两窗及 Host 冷开后均显示胜方顺序，无自动重试或冷开写入。

**F141 会话置顶与普通排序。** 四次置顶与取消置顶有实际状态读回。在未置顶行拖动只改变普通顺序。Host 和两个独立用户资料冷开后都显示原置顶序与普通序。

**F026 离线暂存已修复。** 旧版 `bf97cb9a` 没有聊天宿主时只能读，不能添加。修复版 `e31df914` 从独立传送门冷开，一次保存产生一项；随后启动聊天宿主，读到同一条记录和修订 1，写者仍是原进程。并发修改只接受一笔，另一笔必须明确重试；暂存服务本身不可用时仍只读，不创建另一份索引。

**F038 打开、预览与播放。** `bf97cb9a` 对 TXT、PDF、WAV 的三种动作均向独立默认程序交接原件字节。无关联时分别提示相应 MIME，取消没有启动接收端。

**F040 下载取消及失败保留。** 在自有回环服务取消下载时无请求、无文件。64 KiB 私有目标写满时旧文件和暂存项均保留，换路径重试与原始字节相同。

**F036 暂存区去重与清理。** `bf97cb9a` 对同一文件重复拖入复用原 ID，同名不同内容分别保留。三项限额下第四项收到 413，原列表保持。已固定的失效引用不被清理，取消固定后只清除该 ID。

**F057 关于窗口显示独立版本。** 对已安装的 `bf97cb9a`，中文已连接窗口分别显示应用 0.1.0 和扩展桥 0.4.0；英文离线窗口仍显示应用 0.1.0，扩展桥显示 Unknown。两种语言均从正式标题栏菜单进入。

**F033 多类型暂存。** 桌面与 Host 都重新启动后，文本、链接、文件引用和 PNG 四个原 ID、顺序、类型、正文及文件摘要保持一致。

**F042 中文分词。** 输入文本和 UTF-8 文件的七组分词与 UTF-16 边界符合固定 ICU 参照。原窗拒绝非法及截断的 UTF-8。

**F043 提取链接和邮箱。** 原窗将相同链接和邮箱去重，自有监听端收到的 GET/HEAD 请求为零，暂存修订保持不变。

**F130 本地主色提取。** 正式 gxde-image-color 入口在原机对 PNG、JPEG、WebP、GIF 首帧各运行两次，颜色一致，透明图被拒，零上传。取色结果由随包命令测得。

**F048 图片另存。** 在桌面 `700d2c2d` 的正式传送门拖入 259,790 字节的 PNG，确认暂存后移除拖源文件。另存到 64 KiB 私有临时盘，窗口提示空间不足，目标目录未留下残片。同一项换路径重试，保存文件与原 PNG 逐字节相同。

**F037 未知文件。** 正式内容工厂只提供查看信息和另存。界面显示文件名、772 字节及摘要，另存得到同一份数据，上传次数为零。

**F039 真实地址识别。** 有效 Thunder 链接解析为原目标，菜单提供复制真实地址。损坏编码或目标无效时保留原文，解析结果为空。另核对 magnet、ed2k 和 HTTP 图片地址的类型，全程没有操作系统剪贴板。

## 既有实拍与缺陷记录

早期未绑定 GXDE OS 客户端时，只复核了既有 Portal 空态和两项待办的布局。12 月 9 日起按受测版本和完整功能条件记录新的原机结果。

**既有设备结果（2026-12-07）：** 原有缺陷通过 5/7 项（GXDE 界面 4/6、Windows 编译 1/1）。Windows 11 原机的 Portal 保存、待办勾选已通过冷读；Chat 上次在请求模型列表前被拒，尚未发题；主托盘退出待验。

查一次操作实际测到了什么，见[按功能点逐项实机验收展示](#按功能点逐项实机验收展示)；查某个问题是否修好，见[缺陷修复与复验](#缺陷修复与复验)。首次通过、没有缺陷单的操作也在功能区展示，不计入缺陷单分母。

## 设置导航与传送门首图（隔离 Linux/X11）

2026-12-08，Qt 6.8.2、GXTK7/Bernese，受测版本 [`700d2c2d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/700d2c2d335c89df65d598a62dd9761b4cb757e2)。以下是服务器隔离安装窗的结果。GXDE 原机 005、006 仍待复验。

- **005 · 设置。** 中文和 `fr_CA` 英文回退，各验宽、窄两档。七个分区名称均完整，28 次选中都显示对应正文；4 次 Esc 都回到原未发送草稿。每种语言 33/37 项通过：另有 4 条 Ctrl+PageDown/PageUp 没有按预期翻页，两组共 8 条，原因未定。该基线的英文回退窗还留有一条中文模型状态。
- **006 · 手动传送门。** 在 1.75 倍受限工作区投递首张 PNG 后，窗口仍在工作区内，底栏可以展开、收起；功能检查 48/48。窗口右边和下边的少量痕迹原因未定，96 DPI 没有取得同状态首图，尚不能判断视觉是否通过。

## 小埃同学主窗对标（隔离 Linux/X11）

2026-12-08 的隔离测试使用 Qt 6.10.2、xcb 软件渲染和 1 倍缩放。

[`7ad5303a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/7ad5303a7834cffbb6667cd1fa2e8bf6cb1233c2) 的普通安装窗在未安装小埃头像时保留问候文字。深色冷开后，首次输入前已恢复同一张 CC0 几何背景；随后打开菜单，深色与设置窗口背景均已勾选。两次均正常退出。

较早的 `0c2081a7` 测得离线草稿在重连后仍保留，取消选图未改动背景勾选状态。

`c1df3b654f65309f0af2801897e0738d06dc861c` 的 02、03 使用两个真实子任务读取自制样本。父回合停止后，子任务在测试放行读取时自然结束。03 只产生读取结果，本次未产生思考块或记忆工具记录。04 经过正式提问流程，选择答案和提交是两个独立操作。

## F136 · 聊天输入栏（隔离 Linux/X11）

中文浅色、1 倍缩放、740 × 520、侧栏收起，已连接的会话 B 为空。`facfe024` 的四个操作被底边裁掉；`40dec40c` 修复后无需滚动即可看全添加文件、粘贴、发送模式和发送。

[修前提交 `facfe024`](https://github.com/jiwangyihao/gxde-aios-v3/commit/facfe0246c054cf50e5cceb9d188e96b4bc8672f) · [修后提交 `40dec40c`](https://github.com/jiwangyihao/gxde-aios-v3/commit/40dec40cffc5b35e0798dcc9095d48441ab6cdae)

12 月 7 日 23:08 批次，Qt 6.8.2/X11 隔离安装窗独立验收 43/43。实际点开文件选择器后取消，粘贴了完整的三行文本（92 字节），并往返切换了发送模式。空草稿不能发送，粘贴后按钮启用，清空后再次禁用；本次没有点击发送。两次虚拟屏幕大小不同，对照的是同尺寸客户区。

## 隔离 Linux/X11：切换聊天宿主后的键盘焦点

**SE-04 · 纯键盘从 B 切到 A，再切回 B。** 关闭设置后，两个方向的焦点都回到了当前宿主的“DSH 已连接”按钮。下一键直接按空格，就重新打开了该宿主的设置，不需要先按 Tab 找回焦点。

2026-12-07，复用已发布的[安装件 `facfe024`](https://github.com/jiwangyihao/gxde-aios-v3/commit/facfe0246c054cf50e5cceb9d188e96b4bc8672f)。Qt 6.8.2、GXTK7/Bernese、X11 软件绘制；主窗 740 × 520，设置窗 692 × 456。15 次往返输入均来自键盘，28 项检查全部通过。以实际连接来源和各自的会话身份区分宿主，以焦点状态和空格重开结果核对操作。没有发送用户消息或调用模型。

## 隔离 Linux/X11：待办编辑与手动传送门

**F136 · 矮窗中的内容工厂图标。** 2026-12-07，[修复版 `9048533e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9048533ea597d95d04477f0e4243c6feef865856) 在隔离 Linux/X11 的 Qt 6.8.2 软件绘制环境中独立复验。窗口为 840 × 624 像素，缩放 1.75 倍。初始位置的图标不再盖住反馈文字或底栏；向下滚动后，五个操作图标仍然完整。

两种主题都能复制名称、开关底栏固定，并从剪贴板读回与输入逐字节相同的 590 字节 PNG。“复制文件路径”读回了与原件 URI 对应的路径文字，但观察器提前停止，没有核对该路径指向的文件。默认打开和另存均未执行。三轮共六场操作驱动均退出 1；此次仅关闭图标越界，原机 006 仍开放。

**F050 · 待办编辑通过。** 使用[已发布的待办修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/f1600720eb63e70c0b06d2aa1d221c9aa71c868b)，将工作区从 1600×1000 缩到 360×188 后，同一编辑窗仍显示草稿末尾的选区，保存和取消按钮均可操作。取消没有写入；明确保存只更新原事项一次，修订从 1 到 2，另一个事项不变。

**F053 · 手动传送门窗口操作通过。** 在[手动传送门修复版](https://github.com/jiwangyihao/gxde-aios-v3/commit/7421ad43f571126ee02211bc88416f2315ae092e)中，1520×1100（1.5×）下拖标题只移动、拖角只缩放；560×920（2×）下，拖动底边后，窗口高度减少 48 像素，宽度不变。点击隐藏或用键盘隐藏都能撤下窗口，再次打开仍是原窗口。两种布局都可打开文件信息、复制全文，关闭后从原按钮按空格再次打开。

**F053 · 分数缩放时的空窗首开。** 在 Qt 6.8.2、1.75 倍缩放的隔离 Linux/X11 桌面上，[修复版 `bb2ab560`](https://github.com/jiwangyihao/gxde-aios-v3/commit/bb2ab560acf9a73bc170854d2a3775f80e786b91) 在三种工作区内都完整显示。每种工作区用新资料启动一次，输入前连续取样五次；下表为原生像素，窗框均为 840 × 522。

| 工作区（x, y, 宽, 高） | 修前窗框左上角 | 修后窗框左上角 |
| --- | --- | --- |
| 受限：37, 300, 2504, 626 | 870, 273（上越 27 px） | 869, 351（上余 51 px、下余 53 px） |
| 普通：37, 24, 2504, 902 | 869, 213 | 869, 213 |
| 零边距：0, 0, 2560, 1600 | 未采样 | 860, 538 |

三场均能用标题栏隐藏窗口、用底栏开启和关闭固定。此处关闭的是服务器空窗首开越界问题；未投递图片，[GXDE 原机的首图问题](#w9-lnx-006传送门首图入栈后出屏)仍开放。

| 窄屏视觉缺陷 | 修复前 | 修后独立复验（隔离 Linux/X11） |
| --- | --- | --- |
| `W9-2305-PORTAL-NARROW-001` · P2 · 已通过 | 选中文件行只剩图标和操作按钮，看不到文件名与类型。 | [文件行修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/a65e2652bccba2aa2f4d8311e8e54ff9409af433)：560×920（2×）时文字在控件上方，1520×1100（1.5×）时保持同行。选中、点击关闭文件信息、按 Esc 关闭这三个状态下，都能在行内辨认长文件名的首尾和“文件”类型；关闭后焦点回到原按钮。 |
| `W9-2305-PORTAL-NARROW-002` · P3 · 已通过 | 跃迁主图标与刷新圆箭头局部重叠。 | [图标间距修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/2658b4c1897cbf710b0cd4bddc4381dc8fff6ccc)：窄、宽两档中，主图标到刷新按钮可点击区域分别间隔 16、50 个物理像素。点击主图标均未触发按钮刷新，点击刷新按钮各触发一次。 |

## 双宿主断网与恢复

在 GXDE OS 私有 X11 桌面，以[受测候选 `5d64590b`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057)连接两个独立 DSH 宿主和工作区。两边各发一个不同请求、各保留一份未发送的草稿。通过关闭专属虚拟网卡中断 A 的真实网络流量，没有向应用注入断线事件。约 17.6 秒后，A 的审批卡禁用。在 B 拒绝请求不会结算 A 的审批。恢复 A 的网卡后，原审批和草稿恢复，没有补发。

两边都明确拒绝后，再次断开并恢复 A 的链路。两条持久日志各有 25 条连续事件（序号 0–24），各有一条用户请求、一次询问和一次决定，重连前的记录未被改写。两宿主和桌面均正常退出。[六张实机图](GXDE-VISUAL-IMAGES.md#双宿主断网与恢复) · [复验程序](../../workspace/gxde-aios-desktop/tests/chat_hosts/net_reconnect.py)。这场验证保持宿主进程运行，不等于宿主重启。

## 双宿主分别重启

在 GXDE OS 上让两个宿主各运行两个不同的会话。一次拒绝和一次明确提交均只结算一次。保持桌面进程和窗口不变，依次强制停止 A、B 并从各自的原数据目录重启。四个会话的持久记录前缀未改写，重启没有新增模型调用或重复发送。未完成的问答、审批按中断处理，未获批准的读取没有执行。恢复的是会话历史，不是继续执行中断的操作。

[八张重启前后对照图](GXDE-VISUAL-IMAGES.md#双宿主分别重启) · [复验程序](../../workspace/gxde-aios-desktop/tests/chat_hosts/restart_recovery.py)。

## 可选 MCP 服务故障与恢复

程序缺失、不可执行或服务启动失败时，设置页仅标出出错的可选服务。可用服务仍能调用，所有可选项均不可用时仍可创建和查询会话。保存的配置未被覆盖；修复原路径后，明确重启即可恢复。必需的服务启动失败时，引擎仍拒绝连接。

Linux `0.1.0-r2` 在 Debian 13 隔离桌面都已验证以上五种可选故障组合、普通会话和必需服务失败。七场均正常退出。[正式窗口原图](GXDE-VISUAL-IMAGES.md#可选-mcp-服务故障与恢复) · [随包程序复验](../../workspace/gxde-aios-desktop/tests/mcp_startup_installed.py) · [托管引擎复验](../../workspace/gxde-aios-desktop/tests/mcp_startup_stock.sh)。

## 手机配对与撤销的验证范围

在 Linux 安装件和官方 0.6.9 最小 Server 上，停服恢复、桌面宿主重启和自身授权撤销均经过验证。撤销后，旧认证请求返回 401。另用两个测试客户端对同一事件提交相反决定，原生网关只结算一次。最小 Server 对手机扫码入口返回 `PAIRING_UNSUPPORTED`，没有完成真实手机配对或解除关联。

## 六个原生扩展位

[Linux 完整桌面 0.1.0](https://github.com/jiwangyihao/gxde-aios-v3/commit/b5268a0e09c44772b7d885f9171dffa15f96ce7e) 使用工作区、待办和传送门三个生产插件。在 GXDE OS 25.5 的独立 X11 桌面上，使用已写入的合成会话历史验证六处贡献，不调用模型。整轮 32 项检查通过，Qt 与宿主均正常退出。[查看各状态](GXDE-VISUAL-IMAGES.md#linux-桌面与六个扩展位)。

顶栏置顶当前会话后，只读消息尾注和输入区状态条同步更新。输入区按钮把工作区路径插入草稿，不自动发送。侧栏面板取消置顶后，尾注复原，草稿仍在。切到另一会话不带入前一会话的草稿或尾注。

在设置中启用待办插件后，可打开「待办管理」并勾选任务；停用时卡片消失。悬停展开传送门，可在「暂存区概览」固定条目。两种面板都拒绝过期修订。扩展 WebSocket 断开后旧值撤回，重连后从新快照恢复。未将第三方网页扩展兼容、深色或窄窗计入这次六位置复验。

## 星小火选装包

可选：[星小火数据包](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0/gxde-aios-mascot-sparky_0.1.0_all.deb) · [SHA-256](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0/gxde-aios-mascot-sparky_0.1.0_all.deb.sha256) · [原始署名](https://github.com/jiwangyihao/gxde-aios-v3/releases/download/gxde-aios-desktop-linux-amd64-v0.1.0/ATTRIBUTION.txt)。单独校验后，用 `sudo apt install ./gxde-aios-mascot-sparky_0.1.0_all.deb` 安装。

在 GXDE OS 25.5 的私有 X11/KWin 桌面，用[受测桌面 `951fa566`](https://github.com/jiwangyihao/gxde-aios-v3/commit/951fa566df4dc68a0395896734c358f42b3fcad0)和独立 dpkg 根目录验证 [Sparky 数据包](../../workspace/mascot-packs/README.md)。只安装桌面时没有形象占位。选装后浅色、深色分别显示对应作品、作者和出处。[中英文、明暗和隐藏后的实拍](GXDE-VISUAL-IMAGES.md#星小火与作品许可)。

两幅作品共用一份许可说明。换图后许可窗口回到开头，按 Esc 焦点回到打开它的按钮。中英文界面各在浅、深色下复制一次，加上同版本覆盖恢复后的一次，五份文本都与包内 2712 字节原文相同。许可选区在浅、深色下的文字对比度分别为 6.69:1 和 7.35:1。

关闭形象后换色、重开仍隐藏。移走许可文件后不展示作品，重新安装同版本可恢复。卸载仅移除该包的 8 个文件，另装的用户形象及用户设置等 7 个文件保持原样。该结果不代替 Windows 或 Mac 选装包实测。

## 服务器实窗：星小火与桌面选择器

以下各项均为 2026-12-05 的 Linux 隔离 X11 测试。

**N08 · 星小火侧栏。** [受测桌面 `144d3a2d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/144d3a2d3039b97c24eb66afa7dab834624c92bd) 的主窗只显示两行署名：“星小火 Sparky · Tyson Tan”和“CC BY-SA”。长链接、原文件路径和缩放说明移到“查看作品许可”。在同样的 1180×780 窗口内，浅色立绘的可见部分从 76×119 增至 248×389 像素。

在 800×600 的窄窗下，立绘可见部分为 214×336 像素；两行署名都留在侧栏内，输入区、许可和隐藏按钮可用。

许可窗可滚读、复制完整说明，关闭后焦点回到入口。常规窗和窄窗的浅色、深色四次复制都与随包的 2712 字节原文一致。钛山 Tyson Tan 的原始设定稿按 CC BY-SA 授权，原文未注明版本；官网导出与显示版的来源、修改见[逐图署名](../../workspace/mascot-packs/spark.sparky/licenses/ATTRIBUTION.txt)。切换配色会同步更新作品与署名，主动隐藏后重启仍隐藏。

**N01 · 选择器与外观窗。** [控件合批 `0fc96bc2`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0fc96bc25fd3fef9cb80eb1b846f349b4134ea9c)在简中、英文各验模型、草稿目标和自定义下拉框。选择器保留已提交的模型，方向键只改变列表候选；取消保留原选择，确认才切换。[外观窗 `35da7bdb`](https://github.com/jiwangyihao/gxde-aios-v3/commit/35da7bdb0b4a80db8b4d6ef7972ed2caf5caabae)在两种语言的常规窗和窄窗中均能用键盘返回可见选项。

## 服务器实窗：原版与新版 Portal、待办

2026-12-05，在同一台服务器的隔离 X11/Openbox 桌面比较[原版小埃 `f7f8afda`](https://github.com/GXDE-OS/gxde-ai-see/tree/f7f8afdac9c086f98daea366fc52297bb48f63c9)（Qt 6.8.2）和[v3 `047a3018`](https://github.com/jiwangyihao/gxde-aios-v3/commit/047a30185830c71c8bbf4f1c0602e413a2f2411e)（Qt 6.10.2）。两版都使用中文、2560×1600 工作区及 168 DPI；原版为深色蒙版，v3 为浅色。

**Portal 手动空窗。** 两个版本均显示暂存区为零项。

**Portal · 仅一条未选中的文本。** 两侧保存后读回同一段自制文字。原版通过拖入暂存，新版通过“＋”保存；本次没有验证两种入口等价。

**待办 · 两条均未完成。** 两侧顺序相同：先是 Review project notes，再是 Plan tomorrow。

**待办 · 只勾选第一条。** 两侧均显示第一条完成，第二条仍待办。这四组是服务器实窗对照，GXDE 原机的外观验收另列。

## 服务器实窗：聊天从发送到完整回复

12 月 6 日，隔离 Linux 桌面的 Qt 聊天窗通过正式 DSH 向本机 Qwen 模型提问。模型和解码器的测试上下文同设为 8192，实际请求与解码槽的输出上限都是 128。点击一次发送后，模型自然结束生成；会话历史和同一窗口都显示完整回答：“The common name for frozen water is ice.”

对照组沿用 4096 上下文，只回了“The”：适配器预留 4096 个上下文 token 后，实际输出上限只剩 1。这次调整只作用于测试配置，没有改产品默认值或验证 Windows 聊天。

**Linux 正式 Host 的认证会话（不是窗口测试）。** 使用[本机模型发现的鉴权修正](https://github.com/jiwangyihao/gxde-aios-v3/commit/a135ca5dfa416567135fe9e53fe59ae78456fa28)时，缺少测试身份不发送模型列表请求；身份不匹配收到 HTTP 401，匹配则收到 HTTP 200 并找到预期模型。另一个正式 `minimal` 会话在 8192 上下文、128 输出上限下发送一次合成问题，真实模型自然结束。会话历史和等待接口返回同一条助手消息，序号与完整的 5 个 UTF-8 字节一致。没有工具调用；测试身份已移除，Host 和解码器正常退出。

## W9-ORIGINAL-COMPARE-001：桌面风格退修

**历史退修（当时为 P1 / OPEN）。** 换装前 GXDE 原机记录了四个问题：共享输入框与按钮保留裸 Fusion 外观；主窗横排八项文字导航；输入区主次不清，深色主体与亮白标题栏割裂；待办标题、卡片和留白未体现原版的紧凑布局。四类问题沿用这一张单，不重开材质单，不计入逐项缺陷表的分母。

| 换装前的受测状态 | 当时的观察 |
|---|---|
| 聊天：浅色，材质关闭 | 标题栏下横排八项文字入口；输入框边线硬，连接、刷新和创建会话均是灰色斜角按钮。 |
| 聊天：浅色，材质开启 | 背景条纹已变柔，但导航和按钮仍是旧外观。材质效果与界面风格是两项结论。 |
| 聊天：深色，材质关闭 | 深色客户区上方是亮白系统标题栏。 |
| 聊天：深色，材质开启后唤起 | 深色输入区仍以文字操作和灰色按钮为主；白色标题栏仍然可见。条纹是测试背景。 |
| 待办：浅色空态 | 大标题、直角输入框和大块留白占据主窗；输入和清理按钮仍是默认外观。 |
| 待办：两条事项 | 长文能换行，行尾“更多”没有被挡住；卡片偏大、行距偏疏。可读不等于设计对齐。 |
| 设置：社区扩展开关局部 | 三个开关已与完整标签分离，只签 002 的间距；没有点击开关，也不签整套控件风格。 |

W4 当时负责共用控件、聊天导航与输入区，W8 负责待办布局，W7 负责 Portal。F050 的新增与可读性、F054／004 的材质、002 的间距结论仍按各自版本记录。[8b66 历史候选结果](#8b66-主窗原机复验) · [后续四组目检结论](GXDE-VISUAL-BASELINE.md)

**12 月 3 日的 6A 进度。** 12 月 3 日已从[原版 See 固定源码](https://github.com/GXDE-OS/gxde-ai-see/tree/f7f8afdac9c086f98daea366fc52297bb48f63c9)构建约 490 MB 的 Linux 便携包。W9 在原机实际运行了 `--show`（Portal）和 `--todo`（待办），已取得 Portal 空态和待办空态、两项的参考画面；这不是主聊天窗的对照。

**当时的合入进度。** [聊天主壳](https://github.com/jiwangyihao/gxde-aios-v3/commit/97409027f1f376d269706b81ea15568cfa608ac8)、[Portal](https://github.com/jiwangyihao/gxde-aios-v3/commit/7191ae2cd71f83f91dfb32a9750c80c909bc6371)和[加入新待办的联合件](https://github.com/jiwangyihao/gxde-aios-v3/commit/99f6463db0933cbbc1cc4e6caa355ab8c4b59489)已依次合入。研发机 Openbox 下，主壳两组浅色场景的标题栏与客户区明暗仍不一致，合成材质未证实。联合件 `605e7439` 的待办在 168 DPI、175% 缩放下，浅色和深色均无系统窗框；输入草稿不写入，明确按回车才新增一条。宿主退出后不能提交，同一窗口仍可编辑草稿。当时原机风格单和 Portal 006 仍开放。

### c4b3 主聊天窗原机复验：材质透色，深色标题栏仍是浅色

在同一台 GXDE/KWin X11 原机（2560 × 1600、168 DPI、175% 缩放）上，用 Qt 6.10.1 独立构建并运行 `c4b3df70459a`；主壳与 Portal 的产品源码对应[公开合并 `7191ae2`](https://github.com/jiwangyihao/gxde-aios-v3/commit/7191ae2cd71f83f91dfb32a9750c80c909bc6371)。这是未连接宿主的聊天窗口；没有启动宿主或模型，不是整包部署验收，也不是新待办联合件的实拍。

**材质：开启时能透出底景，关闭后测试区域不再透色。** 将窗口后的合成底景从蓝色换成红色，浅色与深色模式下，侧栏采样区都随底景变化，正文采样区也变，但幅度较小。关闭材质后，同样两个区域在红、蓝底景下逐像素相同。这验证了透色与不透明回退，没有测量模糊强度。

**系统标题栏：本机没有随应用切成深色。** 主窗口的系统标题栏高 40 个物理像素，浅色、深色、跟随系统三个状态均保持系统浅色；参考窗的固定采样区也未变。应用提示此环境不支持单窗配色，KWin 未声明 `_DEEPIN_CHAMELEON`。选回“跟随系统”后，客户区恢复当前系统的浅色；没有切换系统主题，不能据此签收动态跟随。

当次前台窗口归属变化后，保护检查在第一次关闭输入前停止，关闭／重开未执行。`c4b3df70459a` 当时没有原版主聊天的同态实拍，未获 6A 签收。

### 聊天主窗上部：历史 v3 与当前 v3

历史版本 `8b66f4c130a5` 与 `c4b3df70459a` 均在同一台 GXDE/KWin X11 原机运行。两次都是离线空聊天，Qt 6.10.1、中文、168 DPI（175% 缩放），客户区均为 2065 × 1364 像素。比较范围限系统标题栏和主窗上部，未测输入区。

显式深色时，两版客户区都是深色，系统标题栏仍是浅色。两次底景不保证相同。`c4b3` 的透色结论来自红蓝底景开关实验；`8b66` 当时的失败记录保留。未验证关闭重开或整包部署。

### 原版与旧候选的待办：同机实拍

12 月 3 日在同一台 GXDE/KWin X11 原机比较原版 See `f7f8afdac9c0`（Qt 6.8.2）和换装前的 v3 `94b170aeccee`（Qt 6.10.1）。两边都是相同的两条未完成测试事项，均使用中文和 168 DPI、175% 缩放。

为方便比较，观察者把原版客户区调到 560 × 523 像素；v3 客户区是 560 × 524，另有 40 像素的系统标题栏。这 1 像素是实测差值，不是验收标准。原版使用固定半透明蒙版，v3 显式选用深色，焦点未刻意对齐。

自然开窗时，两窗等宽 560 像素；原版客户区高 251 像素，v3 高 524 像素。

`94b170` 的深色客户区上方仍有亮色系统标题栏，两条事项的自然窗口也高于原版。该版本的布局未通过；本项没有验证待办持久化。

### 原版与旧候选的 Portal 空暂存区

比较的是原版 See `f7f8afdac9c0` 与旧 v3 `f0a3e3392f03` 的空暂存区。二者均在同一台 GXDE/KWin X11 原机，中文、168 DPI、175% 缩放。

原版使用固定的半透明蒙版，窗口为 734 × 322 像素，没有可见的系统标题栏。旧 v3 显式选择浅色，客户区为 840 × 480 像素，另有 40 像素高的系统标题栏。

当次只比较空态布局。两版配色和自然尺寸不同，未测投递或窗口增高出屏；006 和完整 6A 在该次测试后仍开放。

### 8b66 主窗原机复验

**该候选当时退修。** W9 在原 GXDE OS 25.5 / KWin X11、Qt 6.10.1、168 DPI 上隔离重建 `8b66f4c130a5`，配置、构建、安装均退出 0。

**已看到的变化：** 正式 `--chat` 冷启后不再横排八项文字入口，侧栏与分组桌面菜单接替了导航；输入卡片有附件、粘贴图标及独立主按钮。窗口属性 `_NET_WM_NAME` 中只有一份“GXDE AIOS · 桌面工作台”，系统显示的 `<2>` 后缀不是标题重复。看到菜单项或图标不等于业务操作都已验证。

**材质功能失败。** 跟随系统浅色和显式深色时都已勾选背景材质，两种配色均返回 `Invalid`，窗口回退为不透明。`xwininfo` 读到 24 位窗口，`xprop` 未发现 `_KDE_NET_WM_BLUR_BEHIND_REGION`；本版没有证据证明实际模糊。

**深色窗框不通过。** 同机显式深色后，客户区和控件已变深，40 像素高的原生标题栏仍为亮白。材质和窗框各自复验；不改用户系统主题，也不画一层假标题栏。

当时两个问题均沿用 `W9-ORIGINAL-COMPARE-001`（P1 / OPEN）。`a52339852aba` 的中文标题和 `d4befd4ad9bc` 的材质通过均限各自版本；`8b66` 没有同态主聊天对照，未获整体风格签收。[同版键盘移焦与材质关闭回退](#8b66-离线主窗键盘与不透明回退)

## 三端进度

| 真实测试平台 | 构建 | 运行与视觉 |
| --- | --- | --- |
| GXDE OS 25.5 · x86_64 · Deepin/KWin X11 | 桌面主程序和插件已构建 | 旧版中文标题、扩展开关间距、两页文案和材质各按限定范围通过。`8b66f4c130a5` 的材质与深色窗框失败；005 页签截断待复验。`f0a3e3392f03` 的传送门成功接收 PNG，增高后底部出屏（006）。 |
| Windows 11 · x64 · build 26340 | 完整便携桌面 `0.1.0`（[`9f72eb92`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9f72eb92c1e392ca39146cbfcc9858fb29ae19a9)），Qt 6.10.2 x64 + 随包 Node/DSH + GXTK7/Bernese。 | 脱离开发机 PATH 解压验通三入口、主聊天 12 DIP 明暗前台毛玻璃与关闭/失焦回退、合成回环收发、待办与独立桌面传送门冷开读回、菜单退出 `desktop=0 host=0`。[完整桌面 0.1.0](#windows-x64-完整桌面-010) · [20 张实拍](GXDE-VISUAL-IMAGES.md#windows-x64-完整桌面010) |
| macOS 27.2.1 · arm64 · Qt 6.10.3 | 完整桌面 `0.1.0 r2`，本地签名、未公证。 | [M5 实测](#macos-arm64-完整桌面-010)三入口、转发、宿主回环冷读和退出通过。120 个原生镜像均以 14.0 或更早版本为下限，未验证 14.0 系统运行和真实点按。 |

### macOS 原生首窗与完整桌面复验

旧测试启动器未能在 WindowServer 上屏列表中找到主窗。正常入口启动同版应用后，主窗可见，原生命中包括侧栏按钮。126 字节临时目录下，单实例转发使用短套接字路径，退出后移除。此处只验证启动与命中，不能推断侧栏已收到真实点击。

## 按功能点逐项实机验收展示

### Windows SH-02

**聊天窗铺满工作区，再还原到原尺寸。** 2026-12-07，在 Windows 11 x64 build 26340、Qt 6.10.2、175% 缩放（168 DPI）下，实际运行[安装版 `65247cf2`](https://github.com/jiwangyihao/gxde-aios-v3/commit/65247cf2060a656110916878e36116abe160f853)。两次点击标题栏的尺寸按钮，同一窗口从 2065 × 1365 铺满 2560 × 1516 的工作区，再精确还原到 2065 × 1365。两次操作之间未调系统缩放。Win32 三次都报告普通窗口状态（`IsZoomed=false`、`showCmd=1`）。

还原时焦点还不在搜索框；按一次 Tab 后，UI Automation 确认获焦。搜索框的 448 × 42 像素全部位于客户区，中心及四角内侧均命中同一控件。本项未操作托盘。

### Windows 传送门与窗口跃迁

**F134 · Windows x64 原机通过。** 使用 [`6906e68e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/6906e68ed438f42135f96c6b54efab5cb4be3987) 的客户端和 Host 输入，生命周期检查、控制台和目录测试使用[权限修复版 `70144b91`](https://github.com/jiwangyihao/gxde-aios-v3/commit/70144b9119547c382823f22f1844d0add4aefa76)。原版在保护新目录时还会重复设置已有的所有者，普通用户写入失败。修复后先核对所有者，只给新建目录写入当前用户专有的访问权限并回读。重开目录只验证，不重写权限。

- **随包 Host。** 冻结生产安装和打包通过。两代进程都确认关停、自然退出，第二代读回第一代的数据。
- **独立暂存入口。** `start-portal.mjs` 只提交一次文本，新进程冷开只读一次。标识、正文、修订和索引都没有变化。
- **窗口保存与冷开。** 客户端显式连接已启动的本机 Host。在独立的非活动桌面上，跃迁入口隐藏且不占位，添加按钮可用，置顶按钮可见。通过窗口保存一条合成文本，修订从 0 变为 1。新进程冷开后没有再次保存，条目 ID、正文、修订、索引摘要和修改时间都未变。[空态、保存和冷开原图](GXDE-VISUAL-IMAGES.md#windows-x64-传送门)
- **退出与首场中断。** 首场在写入前，观察器读取在用的锁文件遇到共享冲突，客户端关窗后仍驻留，测具结束进程，退出记录为 `-1`。后续保存和冷开两轮中，控制台均正常退出；客户端关窗后由测具向自有 UI 线程发送 `WM_QUIT`，两次均返回 0 并释放锁。这不是用户从菜单主动退出。
- **网格范围。** 本次验证的是跃迁不可用时的隐藏和暂存行为，没有在活动输入桌面验证目标选择、激活或投递。

**Wine 10 对照。** 窗口列表可用时显示跃迁入口，主屏和副屏任务栏都不列为目标。窗口列表不可用时，暂存区占满面板宽度。

[此前的 Wine 10 未连接首屏](https://github.com/jiwangyihao/gxde-aios-v3/blob/1fff4aa1e313f1f63b88caa6ef5bc69979969cf3/docs/real-device-qa/images/windows-portal-availability.png)

[Windows x64 受测版本](https://github.com/jiwangyihao/gxde-aios-v3/commit/37f0711d29929e48ba6442316c98487b93168d0d) 在 Wine 10 下完成五次冷启动复验。按回车前传送门和目标卡片均获焦；选择后只触发一次对应目标，面板隐藏。浮层不抢焦点，手动重开可继续操作。

[同进程号冷开修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/6906e68ed438f42135f96c6b54efab5cb4be3987)：在 Wine 10 下连接隔离 Linux 宿主，保存一条合成文本后中止客户端，保留旧锁并重启两端。新客户端复用原进程号，只读取一次，正文、标识和修订不变。仍有进程持锁时不抢锁。

[此前的 Wine 10 同进程号冷开截图](https://github.com/jiwangyihao/gxde-aios-v3/blob/1fff4aa1e313f1f63b88caa6ef5bc69979969cf3/docs/real-device-qa/images/windows-portal-cold-restart.png)

### Windows 11 x64：三个原生窗口

2026-12-05 · Windows 11 x64 build 26340，Qt 6.10.2 Release。[受测源码 `4c98eebd`](https://github.com/jiwangyihao/gxde-aios-v3/commit/4c98eebd3e55aab501d97af3f4986b086fb93bcc) · [打包接线 `912f3640`](https://github.com/jiwangyihao/gxde-aios-v3/commit/912f36401b50937b8692334268b5809fd8771f3d)。目标机部署文件 1454/1454 匹配；每个窗口均从该目录加载 Qt、GXTK7 与 Bernese。

**Chat · 主窗。** 显示未连接状态和输入区，响应窗口检查，缩放后恢复原尺寸。

**20B 同机复验：问题在截图裁框，不在窗口布局。** 在 Windows 11 的新窗口上实测为 168 DPI（175%），完整客户区为 2065×1365 物理像素。旧裁框从 x=80 起，让“搜”贴边，切掉“会”和“桌”各 11 列像素。改从 x=56 起，三个字首距左缘分别为 24、13、13 像素，均完整。168 DPI 是 20B 新窗口的读数。

**Portal · 暂存区。** 显示暂存区、内容工厂和底栏，缩放与恢复通过。

**Todo · 待办。** 显示待办输入区及未连接提示，缩放与恢复通过。

三窗均已验证启动、显示和响应，关闭请求后测试进程受控结束。

**12 月 6 日 · Windows 原机打包：** Host 依赖安装成功，打包暂存区也装好了 646 个包。旧打包器从 `node-win-x64` 复制 `LICENSE` 时报 `ENOENT`，退出 1，未生成运行时清单。

**r5 原机复验：打包通过。** 使用 [`63a1bd59`](https://github.com/jiwangyihao/gxde-aios-v3/commit/63a1bd59cff962d0b33b82a7bc49a1bbd6e65b3e)，在新目录只读复用先前已装好的依赖。打包退出 0，生成运行清单；包内 `node.exe` 与同版官方文件一致，并实际运行了验证驱动。

**测试目录问题已越过。** 原驱动在准备私有测试目录时退出，没启动 Host。换用诊断驱动后，另一次原机复验定位到独占创建 `appdata` 时目录已存在；没有观察到是谁创建了该目录。

**首代 Host 已在原机启动。** [驱动 `c0b508ff`](https://github.com/jiwangyihao/gxde-aios-v3/commit/c0b508ff88661da712151fa97d8d6d6de17ce211)把引导进程的工作目录与业务目录分开。同一 r5 包在新测试目录中启动了第一代 Host。验证在 `native-service-writes` 阶段失败，Host 随后按请求关闭；第一代未完成整套验证，第二代未启动。回执未标明是哪个服务、动作或读回断言失败。

**本地服务诊断：** 用原 r5 包和新的测试目录再运行一次，第一代停在 `portal-stage / operation-not-permitted`（Portal 暂存调用不被允许）。Host 按请求关闭，子进程自然退出 1；第二代未启动。这次诊断没有记录到具体的系统调用。

**10:53 轮：停在写入前。** 三个入口分别设置了隔离的 `LOCALAPPDATA`，但同一低权限令牌下 Qt 实际使用的应用数据目录都在各自测试目录和本轮 QA 范围之外。三个探针均在试写前退出 20；目录是否可写未知。本轮没有启动 Host、解码器或业务窗口，没有写入、发题或新截图。取得可验证的专属测试资料后再验下列操作。

| 正式桌面入口 | Windows 原机已观察到的结果 | 还缺什么 |
| --- | --- | --- |
| Chat | 12 月 9 日在[正式桌面 `65247cf2`](https://github.com/jiwangyihao/gxde-aios-v3/commit/65247cf2060a656110916878e36116abe160f853)以普通用户运行。无授权对照 HTTP 401，有授权的模型发现发送一次、返回 200 和 1 个模型。界面一发一回，原会话记录 1 条用户消息、1 条助手消息、1 个完成回合。 | 已核对屏上的回复与同一会话两次 Host 读回，均为 47 字节。本轮修正的是测试服务监听端口和该次凭据，继续使用原有生产认证及对端校验。同包另一次正常退出已通过。 |
| Portal | 首代正式窗口保存一次，服务中的条目数从 0 变为 1，修订从 0 变为 1。第二代窗口未输入、未补写就显示了原文；开窗前后的服务快照与首代保存后相同，包括条目 ID、正文和修订。 | 保存和冷读通过。两代 Host 均正常退出；桌面的全局退出未测。 |
| 待办 | [修复版 `24afd3f6`](https://github.com/jiwangyihao/gxde-aios-v3/commit/24afd3f65c5fb1658fa5cb06a17b2669b7bc63bc)从空表新增两个同名事项，按原 ID 区分。只对先创建的一项执行一次 Windows UIA Toggle：该项从未完成（修订 1）变为已完成（修订 2），对照仍未完成（修订 1）。重新启动 Host 和桌面后，两边的首次读数一致，顺序仍为对照在前、目标在后。 | **勾选持久化通过。** 冷开时未执行新增或勾选，未产生业务写入；没有统计网络 POST 数。两代外置 Host 均正常退出。未能唯一确认自有主托盘图标，没有执行全局退出；两代桌面由测试程序收尾。 |

早期另有模型发现返回 401、请求未实际送出等记录。`other-nonzero` 来自一次在发送前核查连接对端的失败，当时没有 HTTP 响应。

旧版待办的两项新增能够冷读，但对 B 的一次 UIA Toggle 未持久化，两项冷开后都未完成、修订均为 1。上述修复版使用全新资料，原测试版本见 `0fe1b1f3a027`。

**12 月 9 日 · 主托盘退出通过。** 在正式桌面 `65247cf2` 的三入口分别唤回同一主进程后，从它注册的托盘图标点选 Quit GXDE AIOS，进程句柄和独立监督器均返回 0。此前仅完成图标查找的两次记录如下。

**历史检查。** 第一次用全新资料打开聊天工作台，找到了属于该进程的唯一可见托盘图标，但 Windows UI 自动化没有从图标读到预期提示，因此没有打开菜单。

第二次使用同一版桌面，普通用户下的启动校验通过。测试程序准备移动指针时，未能同时确认起点在图标外且命中本次工作台，于是停在悬停之前。没有观察到这次悬停产生的提示，没有请求菜单或点击“退出 GXDE AIOS”。进程由测试程序收尾，没有产品自然退出码；全局退出仍待验证。

此前 Portal 和待办的窗口关闭测试只向业务窗口发送了关闭消息，没有操作主托盘。外置 Host 的正常关闭与桌面是否全局退出分开记录。

**20B：先修 Portal。** [`92bd3f98`](https://github.com/jiwangyihao/gxde-aios-v3/commit/92bd3f98a90ea0ba38b13b653a41a2b3eb8fa5b0) 修正了对只读目录句柄的同步，保留文件同步和原子替换。Linux 四个测试文件通过（31/31）。该版在 Windows 原机打包成功，包内 Portal 入口和存储模块与输入一致。

随后，[`c0b508ff` 驱动](https://github.com/jiwangyihao/gxde-aios-v3/commit/c0b508ff88661da712151fa97d8d6d6de17ce211)在首代 `native-service-writes` 阶段退出 1，未记录具体操作或错误类别。Host 按请求关闭，子进程自然退出，第二代未启动。旧 r5 的 `operation-not-permitted` 不是这次的错误记录。本轮未运行模块加载观察器或 Qt，也未执行窗口保存、冷开读回。

**20C：再修待办，正式 Host 两代冷读通过。** 在前一版上，首次新增待办报错；关闭 Host 后，状态文件内只有第一条待办，修订 1、未勾选。没有重发这次新增。[`49aed6c3`](https://github.com/jiwangyihao/gxde-aios-v3/commit/49aed6c31e8d54c8b2311ba2d783a75b1dd188e1) 在 Windows 跳过文件替换后的只读目录同步，仍在替换前写入、同步并关闭文件。具体是哪次系统调用使旧作业报错，没有记录。

修复版在 Windows 上完成版本检查、安装、打包和生命周期检查，四步均退出 0。两代 Host 都按请求关闭、自然退出 0。经鉴权冷读，Portal 一条记录的 ID、修订和正文一致；两条待办的 ID、顺序、归属及排序修订一致，仍是一条已完成、一条未完成。新旧运行清单摘要相同，因此另以实际待办模块区分版本。此次通过的是服务层，三个窗口的结果见上表。

### 传送门：首张 PNG 已入栈

在原 GXDE 设备上，将自有 Qt 测试窗口的 PNG 拖入正式 `--portal`。暂存区由 0/200 变为 1/200，新增条目标为图片；590 字节的暂存文件与源 PNG 的 SHA-256 一致。首次被遮挡后释放时没有新增条目，未算成功。此结果只覆盖这个拖源的 PNG，不代签默认文件管理器、BIN、文本或原版风格。同次的窗口越界结果见[006 原机记录](#w9-lnx-006传送门首图入栈后出屏)。

### 8b66 离线主窗：键盘与不透明回退

原 GXDE OS 25.5 / KWin X11，Qt 6.10.1、168 DPI。使用 `8b66f4c130a5` 的同一原机程序，未连接宿主或模型，未改系统主题。冷启只显示一份应用标题。桌面菜单有八个可见动作，实际用分步按键进入的是设置、外观和关于；不据此签八条业务。未到达目标页的连发按键不算通过。

**草稿焦点。** 在专用测试草稿里按 Tab，焦点先离开编辑区到附件，再到粘贴。测试时观察到蓝色焦点框依次移动。没有打开文件选择器、读取剪贴板或发送消息；测试后已清空草稿。

**只在材质关闭时，不透明回退通过。** 浅、深客户区配色均已实际切换。W9 更换受控背景后，比较侧栏和正文的两个空白区域：浅色比较两种纯色，深色比较条纹与纯色，两处像素在各自比较中都不变。像素结论来自同一窗口的背景切换记录。

本轮 GUI 标准错误输出为空，指定的 `buttonText` 和 `brightText` 绑定循环均为 0。**开启材质仍失败，深色原生标题栏仍不协调**，见[同版的原机失败记录](#8b66-主窗原机复验)。本条不签窗口关闭生命周期、整项功能、其他平台或固定原版 6A。

### F050 · 本机个人待办：用回车新增（首次通过，无关联缺陷）

| 实测日期 | 平台与条件 | 受测源码 |
| --- | --- | --- |
| 2026-12-03 | GXDE OS 25.5，KWin X11，Qt 6.10.1，简体中文，2560 × 1600、168 DPI | [`0a62f460a9f8`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0a62f460a9f80b7d0cbb3922f496ed9906f3cd9f) |

**功能：本子项通过。** 通过 `--todo` 打开空列表，在输入框输入一条短事项并按回车，再用同样方式新增一条长事项。两条都出现在列表里，计数从空态更新为 2。

**视觉：本例通过。** 长事项在行内换行，短事项可读，两行的“更多”按钮均未被文字遮挡。

这次没有操作勾选、编辑、删除或排序，也没有重启或连接第二个客户端。截图里能看到控件，不代表相应功能已经验证；此条不核销整个 F050，也不证明与原版风格一致。

### F001 / F055 · 聊天主窗冷启与中文原生标题（缺陷复验）

2026-12-03，GXDE OS 25.5 / KWin X11，修复版 `a52339852aba`。**功能：** `--chat` 在未连接状态实际开窗，未发送消息。**视觉：** 中文原生标题只显示一次，系统装饰和按钮保留。[查看 W9-LNX-001 的同机前后记录](#w9-lnx-001修复前后实拍)。仅此标题子项通过，不代表聊天整条链路或 Wayland 已验收。

### F054 · 聊天窗口背景材质：浅色、深色与重开（缺陷复验）

2026-12-03，原 GXDE OS 25.5 / KWin X11，Qt 6.10.1，简体中文，2560 × 1600、168 DPI；修复版 `d4befd4ad9bc`。使用应用内配色和材质开关，未修改系统主题或合成器。

**功能：本机场景通过。** 浅色、深色均实际关闭并重新开启材质。开启时系统接受请求；关闭时提示已关闭，窗口的 KDE 模糊区域随之移除。用系统标题栏关窗后，窗口隐藏、原进程仍在；同配置再次运行 `--chat` 可唤起新窗口。两种配色均如此。这不是进程正常退出或冷重启。

**视觉：本机场景通过。** 开启时，窗口后的条纹透出且边缘变柔；关闭后，侧栏和正文均不再随背景变化。开启状态在窗口唤回后测量。

[查看 W9-LNX-004 修前与修后的真实提示](#w9-lnx-004背景材质修复前后)。这次复验覆盖旧版材质开关和窗口唤回。新版的明暗切换、背景恢复和不透明回退见 [F054 实机结果](#聊天配色和背景恢复)。

### N05 · 社区扩展列表：开关与名称分开（缺陷复验）

2026-12-03，原 GXDE OS 25.5 / KWin X11、Qt 6.10.1、简体中文、2560 × 1600、168 DPI。受测源码 `eb8d1e91f990`，桌面和插件同版。正式 `--chat` 连接隔离的本机 DSH 0.2.2-rc.1，进入工作台设置 → 社区扩展。

**功能：仅签连接和列表显示。局部视觉：标签重叠已修复。** Session cost、Desktop safety、Workspace 的完整名称都在轨道右侧，原未选中状态可辨；Web extensions 是同屏对照。没有点开关，不签插件启停、远控、配对、模型、中文化或 GXTK／原版整体风格。[前后实测记录](#w9-lnx-002开关与标签修复前后)。

### 设置页 · 远程设备与社区扩展的中文及英文回退

2026-12-03，GXDE OS 25.5 / KWin X11、Qt 6.10.1、168 DPI。`564556cdface` 用独立的 `zh_CN` 和 `fr_CA` 资料分别启动正式 `--chat`，接入同版隔离回环宿主后进入两页设置。**003 通过，限实际显示的文案。** 中文标题、按钮、说明和三个第一方名称正确；`fr_CA` 下目标应用文案回退英文，包 ID 和 `ok` 保持原样。[两种语言的实测记录](#w9-lnx-003设置页双语实拍)。未操作配对、远控或插件启停。

**其他平台。** 分别见[Windows 三窗的实测范围](#windows-11-x64三个原生窗口)和[macOS 原生首窗记录](#macos-原生首窗与完整桌面复验)。

## 缺陷修复与复验

下列 SHA 标识实际测试版或待测候选，不表示候选已成为默认发行版。

| 缺陷单 | 问题 | 修复 / 候选 SHA | 当前状态与复验结论 |
| --- | --- | --- | --- |
| W9-LNX-001 | 中文聊天主窗的原生标题重复 | `a52339852aba` | **通过，仅中文标题。** 同机冷启动后只显示一份标题，原生装饰和按钮仍在。未测试英文或聊天发送。 |
| W9-LNX-002 | 社区扩展列表的开关遮住标签 | `eb8d1e91f990` | **通过，限原机布局。** 三个未选中开关与各自完整标签均可辨，Web extensions 用作对照。未切换状态，不签插件启停或整体风格。[同机前后记录](#w9-lnx-002开关与标签修复前后)。 |
| W9-LNX-003 | 远程设备和社区扩展页仍显示英文 | `564556cdface` | **通过，仅两页目标文案和回退。** `zh_CN` 标题、按钮、说明及三个第一方名称中文化，`fr_CA` 正文回退英文。[两种语言的实测记录](#w9-lnx-003设置页双语实拍)。 |
| W9-LNX-004 | 系统背景材质请求被拒，窗口保持不透明 | `d4befd4ad9bc` | **通过，限原 GXDE / KWin X11。** 浅、深色均可实际开关材质，关闭不透明，开启可见条纹被平滑；系统标题栏关闭后可唤起。未证明进程退出或冷启动恢复。[修复前后记录](#w9-lnx-004背景材质修复前后)。 |
| W9-LNX-005 | `fr_CA` 社区扩展页签截断，页面仍可进入 | 原 `564556cdface`；候选 `49afe8173bac` | **P2 / OPEN，修正版待原机复验。** [失败记录及复验条件](#w9-lnx-005页签名称截断)。 |
| W9-LNX-006 | 传送门收下首图后增高，底栏超出屏幕 | 受测 `f0a3e3392f03` | **P1 / OPEN。** PNG 入栈通过，窗口布局失败；[原机结果及复验条件](#w9-lnx-006传送门首图入栈后出屏)。 |
| W9-WIN-001 | MSVC 编译 QML 单例注册时出现 C3246 | `a956a26ca0ca` | **通过，仅桌面构建。** 原注册单元已编译且未再报 C3246。首次构建的监督器超时，未取得原生退出码；随后同目录续编退出 0，生成新 EXE。未启动 GUI。 |

## W9-LNX-001：修复前后实拍

同一台 GXDE 设备、中文、Qt 6.10.1、2560 × 1600、168 DPI。比较的是冷启动后未连接聊天主窗的原生标题栏（2065 × 40）。

| 修复前 · `0a62f460a9f8` | 修复后 · `a52339852aba` |
| --- | --- |
| GXDE AIOS · 桌面工作台 — GXDE AIOS 桌面工作台 | GXDE AIOS · 桌面工作台 |

修后原生窗口标题属性的读回与可见标题一致。

## W9-LNX-004：背景材质修复前后

同一台 GXDE 设备上，两版都已勾选“使用系统背景材质”。`0a62f460a9f8` 提示 `Invalid`，创建窗口前未取得带透明通道的表面；`d4befd4ad9bc` 显示系统已接受请求。

提示被接受不等于画面真的模糊。实机还用了条纹和两种纯色交叉检查：原条纹红通道跨度为 208，开启后侧栏为 10、正文为 4；关闭后两个区域在三种背景上分别保持相同颜色。这是本机实测，不是性能指标。[浅色与深色的材质实测](#f054--聊天窗口背景材质浅色深色与重开缺陷复验)记录了开关差异。未确认背景的首张图和误操作销毁窗口的尝试均不计入复验。

## W9-LNX-002：开关与标签修复前后

同机同一处设置页，`0a62f460a9f8` 的前三个开关轨道覆盖了名称。`eb8d1e91f990` 经同区域（1250 × 660）复验，三个未选开关均与标签分开。Web extensions 是对照行。

## W9-LNX-003：设置页双语实拍

同一台设备上，`zh_CN` 与 `fr_CA` 进程分别显示远程访问标题、刷新、配对说明和三个第一方扩展名称；系统语言保持原值。

`fr_CA` 窗口的 Qt 关闭按钮是 `Fermer`，另两个非目标页签仍为中文。这不是整窗英文通过。该候选未叠加 002 的开关间距修复，不重开 002。

**字面值和百分号占位符另验。** `pageDataRemainsLiteral`、`remoteLabelsPreservePlaceholders` 在原机工具链的 offscreen QtTest／私有 D-Bus 环境中通过：6 项（含初始化与清理），0 失败、0 跳过，854 ms。它验证受控输入，不是远端设备连接、配对或授权的实拍。

## W9-LNX-005：页签名称截断

**P2 / OPEN。** 同一版 `564556cdface` 在原机 `fr_CA`、168 DPI、客户区 2065 × 1364 下把 `Community extensions` 显示为 `Community exten…`。仍能切到该页，正文正常回退英文：问题在页签宽度，不是宿主连接失败或 003 翻译回归。

研发机 Qt 6.10.2 的修正候选 `49afe8173bac` 已交 W9 独立排队；须在原 GXDE/KWin、Qt 6.10.1 及相同语言、DPI、客户区下看全标题并验证能切页，才可关单。整体风格仍按 W9-ORIGINAL-COMPARE-001 单独验收。

**F136 · 2026-12-07，独立 Linux 窗口复验通过；GXDE 原机 005 仍开放。** [桌面 `297dea97`](https://github.com/jiwangyihao/gxde-aios-v3/commit/297dea975d65c2ae29f11ed5dd4b3c63ddbea083) 在 `fr_CA.UTF-8` 下回退到英文。新版把设置导航放在左侧，`Community extensions` 完整显示为两行。实际进入扩展页后，Tab 将焦点移到刷新按钮，未执行刷新；Shift+Tab 返回导航，Esc 回到桌面菜单。

受测应用窗为 1645 × 1225。环境为 Xvfb/Openbox、Qt 6.8.2、缩放 1.75；虚拟显示报告 96 DPI。窗口驱动和桌面均退出 0。这不是旧缺陷所在的 GXDE/KWin 168 DPI 实机。

这次检查还发现引擎连接页有两句中文没有随界面回退到英文。[后继修复 `d7ea3cb8`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d7ea3cb8974a649821f78202bf0b961ffa189d37) 在新的 `fr_CA.UTF-8` 隔离资料中验证：连接状态与后台审批通知说明在同一窗口完整显示英文。未触发通知或审批；这是独立的文案修复，不改变 005 原机状态。

## W9-LNX-006：传送门首图入栈后出屏

**P1 / OPEN，尚无原机修复结论。** GXDE OS 25.5、KWin X11、Qt 6.10.1、中文、显式浅色、168 DPI，物理屏幕 2560 × 1600。换装候选 `f0a3e3392f03` 的正式 `--portal` 在自然空态打开，未手动移动或缩放。接收首张 PNG 后，客户区从 840 × 480 增至 840 × 728；窗口框底从 y=1524 变为 y=1773。内容工厂下部和底栏无法完整看见，框底超出物理屏幕 173 像素。

第一次拖放受遮挡，没有入栈；第二次在同一窗口重试才收到第一张图片。留存的可见区域显示“已选 1 项”，未固定不等于未选中。空窗图不是重试前的相邻帧，不能据此判断何时选中。原场未记录可用工作区和 Qt 的实际缩放倍率。

在[后续版本](https://github.com/jiwangyihao/gxde-aios-v3/commit/b7935c90e62b7b090c3653459ffb9b22eaa25c77)的隔离服务器测试中，独立观察程序只启动了一次手动传送门。首窗和两次复核均指向同一进程的同一窗口，活动窗和焦点一致。观察结束后，观察器退出码为 1、外层退出码为 2，测试锁已归还。全程没有发送输入、投图或截图，不能据此认定首图越界已修复。

底边超出 173 像素来自窗口几何测量。复验须从自然空态再投首张图片，不靠手动移窗，检查整框和底部操作在目标屏上可达。自动浮层的底边修复不属于手动入口复验。

每批实机验收按实际操作逐项更新：无缺陷首次通过的子项记录在功能区，发生并修复的缺陷保留同机前后对照。同一实拍只支撑注明的操作和平台；仅构建不配界面示意图。
