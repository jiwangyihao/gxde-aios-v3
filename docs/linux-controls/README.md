# Linux / GXDE 桌面：用户界面控件清单

这份清单回答三个不同的问题：**用户从哪里到达一个界面、谁实际绘制或操作它、哪个版本在什么环境验证过这个状态。** 源码基线是 [`b4baf9b660f2ae14c78657034b28ba4e930376cc`](https://github.com/jiwangyihao/gxde-aios-v3/tree/b4baf9b660f2ae14c78657034b28ba4e930376cc)。列出控件不等于它通过安装态或原机验收。

| 从用户操作开始 | 查什么 |
|---|---|
| [工作台、桌面菜单、共用弹窗与包装（SH）](shell.md) | 从三个安装入口唤起、菜单打开和关闭回焦、切换宿主、消息提示、外链确认、主题、保活和失败。此菜单不是桌面托盘菜单。 |
| [聊天、工作区、消息、审批与附件（CH）](chat.md) | 侧栏和模型选择，正文与代码的动态委托，选文、复制、滚动、草稿、附件、问答、工具过程、失败和离线。 |
| [设置、关于、归档、扩展与形象（SE）](settings-extensions.md) | 设置导航与回焦、代理和数据目录、只读迁移、授权和失败、声明式插件节点及未知节点、缺包和许可。 |
| [传送门、内容工厂、窗口跃迁与待办（PT）](portal-todo.md) | 手动与自动窗口、暂存/预览/朗读、添加文本、系统与应用自己的窗口列表；待办编辑、冲突、删除、离线和待确认。 |
| [Linux 原生、Widgets、平台及无窗口错误（LX）](linux-native.md) | 七种文件/目录选择用途、确认替换、双托盘、桌面通知、外部应用与剪贴板、可选本机安全中心、启动失败。系统与应用分别记。 |
| [QML 逐声明索引](qml-objects.md) | 从文件或源码行反查。含隐式本地类型、内联组件、两套资源替换、Loader、附着绑定和非视觉原语；不是另一个功能计数。 |
| [待办、托盘与连接设置：双版本子控件索引](todo-proxy-components.md) | 164 个子项按现有操作 ID 归并。左右列链接同一子项在两版的实际源码，不是 164 个额外操作。 |

业务行是**复验单位**，不是任意对象的完成率。同一条下载链在 PT 写入口、LX 写平台选择和应用确认；不能把几处交接点相加当作几个通过的功能。复用的 `Rectangle`、`ListView`、`Item`、`Layout`、键鼠热区、模型和计时器不按按钮登记；若它承担可见内容、滚动、分隔柄或键盘行为，则在对应用户行说明。

## 如何确定来源

- **先看安装，而非从目录名猜。** [Linux 安装规则](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/CMakeLists.txt#L51-L75)安装 Chat、Portal、Todo 桌面项，分别传 `--chat`、`--portal`、`--todo` 给同一程序。[入口](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/app/main.cpp#L31-L46)和 [AppEnvironment::load](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/app/AppEnvironment.cpp#L15-L44)进入 `Gxde.Desktop/Main`。Portal 由根窗持有，Todo 经 [createObject](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/Main.qml#L100-L106) 按需创建；不能把加载模板当作用户已经看到了窗口。可选安全中心是[另一个安装目标](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/CMakeLists.txt#L54-L61)，见 LX。
- **追到类型源头。** [固定 GXTK7 `c69c9a0e` / Bernese `dd60c118`](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-platform/gxtk7-cross/gx7/sources.json#L2-L12)、[上游源码与原生导出清单](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-platform/gxtk7-cross/gx7/tests/upstream-inventory.json)、[SDK 发现约束](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/cmake/gxtk7/Discover.cmake#L69-L94)分工不同：Bernese 提供后端，不是每个按钮的实现。应用[选择 Gxde 样式、设置 Basic 回退](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/app/main.cpp#L28-L30)，[缺真模块会在建窗前退出](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/app/main.cpp#L83-L89)。有回退不代表某一系统安装实际画出了哪个像素。
- **还原别名、组合和调用方。** `Main.qml:5` 的 `Native` 就是 `QtQuick.Controls.Gxde`。[`Native.Menu`](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/Main.qml#L174-L204) 和 [`Native.Popup`](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/Main.qml#L459-L463) 是正版导出；`popupType: Popup.Item` 是枚举，不是控件实例。`WorkbenchDialog` 用 [GXAbstractDialog 与 GX.DialogButtonBox](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/WorkbenchDialog.qml#L5-L83)，但正文仍须看调用方；`SurfaceCard` [自绘 Frame 背景](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/SurfaceCard.qml#L4-L12)。反过来，属于 `Gxde.Native` 的 [应用 C++ 注册](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/app/NativeTypes.h)也不能算作 GXTK 视觉控件。
- **动态创建和版本差异不漏项。** [CMake 模块资源](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/CMakeLists.txt#L1-L41)为 Qt <6.10 的 `ChatSessionFilter`、Qt <6.9 的 `DeskItemCard` 指定资源别名。索引分别走 Linux 6.8.2、6.9、6.10 起的选取路径，不是说一次安装包含三个版本。例：[消息代码/正文 Loader](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatMarkdown.qml#L72-L86)、[插件 kind 分派/深度限制](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/KitNode.qml#L27-L47)、[递归 setSource](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/KitNode.qml#L82-L96)；只列能力可达，不假定每个插件都实际提供该项。

## 基线中需要分别复验的状态

| 用户看到什么 | 源码结论与责任 | 什么证据才够 |
|---|---|---|
| 聊天正文与工作区外框 | [ChatMarkdown](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatMarkdown.qml#L1-L8)、[ChatWorkspace](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L1-L9) 根是无前缀 `QtQuick.Controls.Control`；内层正版文本/按钮不改变根的来源。W3。 | 同安装件浅/深、窄窗长文，分别看滚动、选文、代码复制、键盘焦点；不能只改 import。 |
| 主窗菜单和跨窗口提示 | 主菜单和提示已有正版类型；窗内定位、贴边、不同活动窗的提示归属、关闭回焦是行为问题。W4。 | 明暗、屏边、键盘打开/取消/确认以及发起窗为设置窗的场景各自观察。W4 已报告基线 Chat 安装 ELF SHA-256 `f1aed99066210f9693223c81e243e51a6a15f5781af52ee4f257ac8ec3d77a3c`；构件身份本身不签任何动作。 |
| 下载另存与同名替换 | [选择器](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/src/platform/DesktopServices.cpp#L19-L65)经 `QFileDialog` 请求，是否使用系统原生展示取决于平台；[已有目标确认](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/src/platform/DesktopServices.cpp#L76-L100)则是应用构造的 Widgets `QMessageBox`。两者不能合并核销。W6 产品、W5 独验。 | 真实已有目标、默认不替换；取消/Esc/关闭后原字节不变；明确确认才写。保留系统选择器和应用确认各自的图与回焦结果。  后继的实窗/离屏范围见下表 F040；文件选择器没有迁移。 |
| 内容/待办的滚动编辑区 | 固定 GXTK7 导出 `ScrollBar`，不导出同名 `ScrollView`。容器、可见滚动条、编辑器、素材/列表背景分别列；不能把一个 GX 滑块算成整窗换装。W7、W8。 | 长短正文、小窗口和键盘/拖动各自验证；没有同状态图不核销。 |
| 代理拒绝、显式保存 | 设置“连接代理”与“引擎连接”不是同一分区。[地址、按钮和反馈](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L40-L79)要按控件与状态核对。W8。 | 两个错误地址应分别显示完整原因并保留对应焦点；显式保存才改变配置，成功提示和按钮要同时可见。旧键盘/存储结果不是反馈在当前视口可见的证据。 |

**设备证据不跨版本平移。** [已公开的真实截图和缺陷记录](../real-device-qa/PROGRESS.md)区分服务器隔离 X11 与 GXDE OS 原机；原版 See 和历史 v3 图不是当前版本。例如[旧版双语设置与截断缺陷](../real-device-qa/PROGRESS.md#L297-L309)和[原版/历史 v3 待办、Portal 对比](../real-device-qa/PROGRESS.md#L120-L140)保留原结论。各行写“未验”表示没有这个版本、这个状态的证据；“无同状态公开图”既不是失败，也不是通过。W2 审图与许可，W9 在获准的 GXDE OS 同机环境独立复验。本清单不附私图。

## 已合入的界面源码

[逐文件、逐行差异](integrated-sources.md)固定到集成提交 `4fb316d2002aba635814231ecf4d095a61327949`。原操作表和完整声明索引的基线链接仍指向 `b4baf9b660f2ae14c78657034b28ba4e930376cc`；两版都可独立回查。

| 范围 | 集成树中的实际实现 | 安装态结论的边界 |
|---|---|---|
| W3 聊天 | 原提交 `106e1e3377bdf472d48c7b156b60609907ae070e` 经 `6e17118c8cc1` 合入。[正文根 GX.Pane](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ChatMarkdown.qml#L5-L20)、[工作区根 GX.Page](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L8-L13)；[消息/队列共用编辑视口](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L803-L822) 为 Flickable、GX.TextArea 和 GX.ScrollBar。 | 下表受测件仅验浅深正文/代码复制、编辑普通消息后取消。共用代码不证明队列编辑、确认分支或原机已验。 |
| W7 传送门 | `6ea86fae2e08e4610f023a3e00c3f16a5b0af992` 是集成提交的第二父。[添加文本](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L964-L986) 的容器是 Qt ScrollView，可见竖条是 GX.ScrollBar，编辑器是 GX.TextArea。[提取结果的独立视口和翻页](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L1121-L1172)来自较早的 `a4a7249`；两处不是同一编辑区。 | PT-23 的 520×300 浅/深收据只算添加文本；不转签提取、朗读、其他 Portal 动作或整份合版。 |
| W8 连接代理 | `2d16c3567e6992ee19ea4c2f21eb71b1f40bb38c` 经 `309408e6c24b` 合入。[模式与反馈](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L34-L105)、[设置宿主的焦点/视口协调](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/WorkbenchSettings.qml#L213-L246) 是两个接点。 | 940×700 两案四帧只说明 SE-14/15/17 各自的拒绝或显式保存反馈；子表中无该证据的条目仍只核源码，未签实际认证与原机。 |

## 后继安装证据

| 操作行 | 受测版本、安装件 | 在这个状态观察到了什么 |
|---|---|---|
| CH-03、CH-47、CH-52、CH-55；CH-85 仅源码 | W3 `106e1e3377bdf472d48c7b156b60609907ae070e`，父 `b4baf9b660f2ae14c78657034b28ba4e930376cc`。Qt 6.10.2 安装 ELF SHA-256 `c95e1dabdeca086e0f86d8832b24e6347682938e835b75185ac2b5d47cc37c8f`。 | [聊天](chat.md)：工作区根为 GX.Page、Markdown 根为 GX.Pane。隔离 Linux/X11 浅深色验正文/代码复制与 52 行消息编辑后取消；未确认分支、未编辑队列、未打开外链。配置/构建/安装/实窗退出均为 0；直接 QML 业务用例 4/4。 |
| PT-23 | W7 `6ea86fae2e08e4610f023a3e00c3f16a5b0af992`，父 `b4baf9b660f2ae14c78657034b28ba4e930376cc`。安装 ELF SHA-256 `e13c18e81a36ac65ed73d60bc6001e09313e9046a962cbba94f251be8d678816`。 | [Portal 添加文本](portal-todo.md)：520×300，浅深色基线各退 1；后继各退 0。只有这个编辑区的滑块、末行选择、取消重开和确认保存获证；不覆盖其他 Portal、提取、朗读或真机。 |
| SE-14、SE-15、SE-17 | W8 [2d16c356](https://github.com/jiwangyihao/gxde-aios-v3/commit/2d16c3567e6992ee19ea4c2f21eb71b1f40bb38c)，父 `377310cb20105862da2e2fb9ba2ec0a8a6f9118f`；安装 ELF SHA-256 `54fcc8e70695b13e9ce60270d1ceceed13f72f3377fff7632055ceb629760339`。 | [连接代理](settings-extensions.md)：W7 只读源码及原四帧；W9 在隔离 Linux/X11 独立跑两个 940×700 用例。两类拒绝的完整原因与错误框焦点、两次显式保存的成功提示与按钮焦点分别同帧。M9 仅按该条件核销 W9-LNX-0723-PROXY-FEEDBACK-001。未验极矮窗、实际代理认证或 GXDE OS 原机。 |
| SH-05～15、SE-01/10；CH-06、LX-25 只记相应入口 | W4 `ea3e0b4c4e4f132a297db200734c18d2bf2e92da`，唯一父 `b4baf9b660f2ae14c78657034b28ba4e930376cc`；安装 `--chat` ELF SHA-256 `c4e30af160a90ced2065b2d4dd1e7b80c5838a451ce33323cbf806d108fe9c81`。Qt 6.10.2、固定 GXTK7，隔离 Linux/X11（Xvfb/Openbox、软件渲染）。 | W4 报构建/安装各退 0；Qt shell 6/6、about/settings 15/15（均含初始化/清理）。[普通菜单与下缘焦点](shell.md)分开：首次遍历退 1；同对象直接焦点检查 32/32，退 0，未签完整读屏。设置窗只验[自动弹出偏好被拒](settings-extensions.md)：原 OCR 浅/深各退 1，同图像素检查退 0。W5 的旧基线不是修后验收，本笔不含下载替换确认，无同版 GXDE OS 真机公开图。 |
| W5 修前反例：SE-10 | 基线 `b4baf9b660f2ae14c78657034b28ba4e930376cc`，W5 反例索引 SHA-256 `1de732581bb482c74e6cce11f7a7b788218b839103773ebd2260f5b7f6e5bcc8`。 | 隔离 X11 浅/深各按 Space 触发拒写：应用已暴露失败文字，但活动设置窗内提示数均为 0，没有可供 OCR 的前台裁片。偏好、勾选和焦点未变；两个见证均退 1。此反例不签修后。 |
| W5 修后独验：SH-05/07、SE-01/10 | 产品 `ea3e0b4c4e4f132a297db200734c18d2bf2e92da`，与 W4 同一安装 ELF。W5 使用自己的见证和样本；限签 SHA-256 `8f89b93b9ede18c8bc2e1993ed574ddb9050cfb72f2c4146d81c0bb29b7a3787`。 | 隔离 Linux/X11 菜单回焦退出 0；浅/深设置拒写提示均能从前台原帧对应裁片目视读全。OCR 引擎退出 0，但两次整串均未匹配，原提示见证各退 1，原套退出 1。W9 菜单回焦、设置拒写提示两项 GXDE OS 原机仍为 `NOT_RUN`；不签完整下缘 AT-SPI 枚举或点命中，也不签下载替换确认。 |
| F040 · LX-08～10、PT-37～38（W6 实窗） | 完整可提取源码 `c80d56dde22f93d85ad180a54e5255e3b693e643`；唯一父 `472b853dc95d43dd8e3670ee925efedba8194b27` 是 W6 七文件实现/测试。W4 后继仅在 `qml/CMakeLists.txt:31` 登记 `DownloadReplaceDialog.qml`；没有 `Main.qml` 改动。W6 验证副本中的资源登记与完整源码相符。 | W6 安装 ELF SHA-256 `1f060ea74cfff0cc7376499681080c04d60fc4b8b00d8015c25f630c4c2730df`；Ubuntu 26.04、Qt 6.10.2、隔离 X11，正式 `--portal` 与本地 DSH/Portal 服务、回环来源。11/11 实窗场景、5 项生命周期功能（含初始化/清理共 7/7），两驱动均退出 0。分项结果与原失败见[下载及替换确认](linux-native.md)。只登记产方实测；不代表 W5 独验、GXDE OS 原机或全应用换装。 |
| F040 · 同一源码的另一安装件（W4 注册） | W4 ELF SHA-256 `5c95e0eb20f834b6199bb74ff2d92b64ff13c0729117148af7fdf67be1c4df44`，与上行不是同一二进制。 | 配置、构建、安装、离屏生命周期检查各退 0；没有在 W4 安装件重跑上述 11 个 Portal 窗口场景。 |

以上绑定分别受测的安装件，不是一次合版联验；没有新增可公开的同状态真机图。

## 复验与维护

在完整 Git 仓根，使用 Python 3 和 Qt 6 的 `qmldom`（须支持 `--dump-ast`）：

```sh
python3 docs/linux-controls/check.py
python3 docs/linux-controls/check.py --integrated
python3 docs/linux-controls/check.py --worktree
```

第一条核固定历史基线；第二条核集成提交的完整 QML 解析和逐文件差异；第三条用当前检出源码与同一集成快照比较。三条都会核用户操作、证据边界和 W8 两版本的源码锚点。未来生产代码变化须重新审阅绑定，不能自动更新为通过。可用 `--qmldom /path/to/qmldom` 指定工具。`--print-index` 只把派生的 QML 索引写到标准输出，供复核差异；检查不启动桌面、宿主或设备，不采集图片。C++ 条目按真实调用链人工核对，静态校验只验证其已列源码锚点，不代替检查新的平台入口。

维护时保留原 ID：记录**原基线、修复提交、合入身份、实际运行的安装件及环境、动作和可观察结果、公开同状态图或缺图原因**。如果只交了源码或开发机截图，只更新对应栏；候选未合入、失败、未执行须分别注明。新增可达面先加用户行、明确责任，再更新源码索引；不要用行数、导出数或导入比例计算完成率。
