# N01：同机进程冷启、RSS 与原生输入

2026-12-18，在同一台 GXDE Linux 设备的独立私有 X11 上测量。**冻结新版没有首帧加速：它的主窗首帧较真实旧版更慢，但主进程和渲染进程 RSS 明显更低。** 不据此宣称整个 N01、其他平台、物理显示或中文输入法组合输入通过。

## 冻结原件：不是不同产品或暖启动替代

| 输入 | 源码坐标 | 实际受测文件 SHA256 |
|---|---|---|
| 历史小埃主窗 GXDE AI See | [`f7f8afdac9c086f98daea366fc52297bb48f63c9`](https://github.com/GXDE-OS/gxde-ai-see/tree/f7f8afdac9c086f98daea366fc52297bb48f63c9)，历史 `original-xiaoai-build/w4-build/installed-original.json` 的安装副本 | ELF `69f24083a7b25fb60c297301c8fed96d1e14c02b758ccbd2b9492b0e87d7b23a` |
| 冻结 v3 主窗 | [`5d64590b615002ded8e974398b041df80d839057`](https://github.com/jiwangyihao/gxde-aios-v3/commit/5d64590b615002ded8e974398b041df80d839057)，从 W2 冻结候选独立复制 | deb `4ee8ce7f6d2dab0748cd2ef12683e5623ffe19701fd815f1f48e090f22244a6c`；ELF `1e8be183e41a1dd7218fb52f909c9ecac42d982ebc79bc686fd59a2e9bb56dc0` |
| 真实旧宿主 | [GXDE AI Core 1.0.3-beta2 官方 amd64 包](https://github.com/GXDE-OS/gxde-ai-core/releases/tag/1.0.3-beta2)，不是 ACP 假服务 | deb `158859173ad7f34a4bc08399d1f714a25aba4f2b5e837dc1fead30da956bc85e` |
| 新宿主 | 冻结 deb 随包 DSH `0.2.2-rc.1`、Node `24.12.0` | 以同一 deb 的摘要界定，不从开发目录替换插件 |

宿主不同是上述历史产品的真实架构差异；没有用另一个产品模拟旧窗。旧版通过其原有 `--acp --skip-trust` 启动 Core，新版运行冻结随包的正式 `start-host.mjs web --no-open`，不启动浏览器、不配置账号、不发模型请求。

## 相同条件与可复验定义

- 每次都是新应用进程、新宿主进程、新 HOME、XDG config/data/cache/state/runtime 和宿主目录。相邻次不复用业务进程或应用配置。
- 私有 Xvfb，1440×900、96 DPI；两版均 `--chat -geometry 1000x700+100+100`，实际窗口也为 1000×700。无登录桌面输入、无系统 D-Bus、网络限隔离回环。
- Qt 6.8.2、xcb、Qt Quick 软件后端；WebEngine 禁用 GPU。浅色、无自选背景、1×，`QT_FONT_DPI=96`。两版中文及正文字体映射均含同一套 Noto Sans CJK Regular/Bold；原始 maps 和字体匹配结果留存。
- 系统字体缓存仅只读映射。**不执行 drop_caches、系统包安装/卸载或缓存清理**。这是进程/配置冷启动，不是机器重启或存储冷缓存测量。
- 主窗首帧：从启动主窗进程前的单调时钟，到真实 X11 窗口正文区域首次出现浅色背景和文字墨迹。轮询间隔 10 ms，逐张保留首次合格原图；映射黑底、纯白底均不计。不是 `show()` 返回、窗口映射或模拟 UI 状态。
- 宿主就绪：真实协议握手后，成功完成一次无账号的只读业务清单 RPC。旧版是 ACP `gxde-ai-core/auth/providers/list`；新版是启动链接交换后 `session/list`。这定义相同的业务就绪层级，**不声称两个协议执行了完全相同的请求工作量**。
- 新版启动链接在宿主就绪后才可传给新主窗，所以另列从宿主启动起算的串行旅程；旧版由主窗自行拉起 Core。不可将这两个启动顺序的总时间误称为纯 Qt 绘制差异，也不可只展示新版宿主已就绪后的主窗时间。
- RSS 在首帧与宿主就绪两者均完成后再等 2 秒取值，同时保留 100 ms 采样及每个 PID/父 PID、CPU ticks、进程出生 ticks。主进程、渲染子进程、宿主分列；ACP 观察器自身内存不计入产品。各进程 RSS 会重复计共享页，不等同于 USS/PSS 或物理内存总增量。

## 不改应用的交错基线

顺序 `old,new,new,old` 重复三组，旧/新各 6 次。下表为中位数；首帧同时列全组范围，没有删除较慢样本。

| 指标 | 真实旧版 f7 | 冻结新版 5d64590b |
|---|---:|---:|
| 主窗进程启动→首个正文帧，ms | 1122.77 | 1672.87 |
| 首帧全组范围，ms | 980.07–1174.75 | 1505.67–1705.14 |
| 宿主启动→业务就绪，ms | 2646.47 | 3389.95 |
| 主窗主进程 RSS，KiB | 331790 | 178466 |
| WebEngine 等渲染子进程 RSS，KiB | 259854 | 0 |
| 真实宿主进程树 RSS，KiB | 553348 | 466764 |

这组新版主窗首帧慢约 49%；主进程 RSS 降约 46%。未把内存收益写成首帧收益。完整串行旅程及逐次结果在原始 CSV/JSON 中，不用两项中位数相加代替逐次旅程。

## 依赖、文字输入和证据边界

旧版运行时实际加载 Qt WebEngine Core/Quick 并产生其辅助进程；冻结新版主进程映射没有 Qt WebEngine 库，也没有 WebEngine 渲染子进程。原机已有 WebEngine 6.10.2 不兼容历史二进制，因此仅在私有目录解包官方 Qt WebEngine 6.8.2 与对应 QML 模块，未降级系统。

每次均在真实输入框粘贴 `N01 输入：中文 English 12345 @#；可读性 Aa0O1l`，再用原生键盘事件输入 ` keyboard42`，全选复制后逐字核对。两版 12/12 次读回一致；截图文字可读，无中文缺字。此证据证明 Unicode 粘贴及英文键盘编辑，不代签 IBus/Fcitx 预编辑、候选窗或物理键盘布局。

唯一私有证据根：`workspace/worker-evidence/R126/N01`。其中 `baseline/` 保存 12 场首次正文帧、就绪帧、输入帧、运行结果和进程采样，`baseline.csv` 是逐次数据；`input-identities.json` 记录安装件/源码摘要。历史原窗原图仅留在该证据根，不把原版人物素材再分发到本项目图库。功能断言和清理结果分开记录；测试通过不代表主窗自然退出，清理使用精确自有进程组的 SIGTERM。

## 复验入口

仓内脚本：[`tests/n01_cold_start`](../../workspace/gxde-aios-desktop/tests/n01_cold_start)。运行前先按同一摘要将旧版前缀放到独立根的 `old/`、旧 Core deb 解到 `old-host/`、冻结新版 deb 解到 `new/`，GXTK7/Bernese/QML 缺件解到 `toolkit/`，对应 6.8.2 WebEngine 解到 `legacy-webengine/`。不使用其他任务动态安装目录或修改系统安装。

唯一证据根保留上述精确输入、字体配置、合成 passwd/machine-id、只转发真实 ACP 字节的 `core-observer` 入口以及三份仓内脚本；复验时先在设备上重建独立 fixture。选择全新的输出名，脚本拒绝覆盖既有运行目录，也不会删除旧证据。

```sh
# 先完成原生设备绑定；在自己的独立 fixture 目录中运行。
N01_ROOT=/var/tmp/r126-n01 sh run-seat.sh repeat-N01 \
  old,new,new,old,old,new,new,old,old,new,new,old
```

所有二进制跨机运输用 Tailscale；图片不合成、不修改页面状态。私有隔离会话不等同于物理显示、默认桌面合成器或整项矩阵签收。

## 实测拆解与隐藏设置修复

冻结新版的独立 syscall/QML import trace 显示，尚未打开的 `WorkbenchSettings` 树已在首个正文帧前同步加载。V8 CPU profile 中 `compileSourceTextModule` 采样约 1.06 秒，说明真实宿主初始化本身也有成本；不以等待端口代替业务就绪。原始 profile 保存在 `N01/profile/`。

提交 `8c25de6db06177dcfb3d2892a4b09c214b3752c1` 记录的 `Main.qml` 改为第一次请求设置时才创建该窗口，并保留后续使用的对象、宿主页绑定和焦点返回。未关闭功能、未替换宿主，也未覆盖正式 deb。本节候选及原图固定对应下面的源码内容与二进制摘要，不重标为之后的回归修正版；候选基于 `5d64590b`，使用 Qt 6.8.2/GCC 14.2 独立构建：

- `Main.qml` SHA256：`8d236aaafaf24782b2a631390990e12dd19c6eae6503175a6cfa07bdc42afc4c`。
- 候选 ELF SHA256：`92cdd9d5696a293d0b7cc0e2974ac881412b648d60412af4c22dde01cdb2aee7`。
- 运行时仍使用冻结 `4ee8ce7f…` deb 的同一宿主与同一套私有 GXTK7/Bernese。不是另一个 Release。

修后再次按 `old,new,candidate,candidate,new,old` 重复两组；三版各 4 次，全部新进程和新配置。下表只比较该轮的冻结新版与候选，不混入前面的 6 次基线。

| 指标（中位数，各 4 次） | 冻结新版 | 隐藏设置按需创建候选 |
|---|---:|---:|
| 主窗进程→首个正文帧，ms | 1672.00 | 1534.43 |
| 首帧全组范围，ms | 1660.35–1718.56 | 1502.16–1559.21 |
| 主进程 RSS，KiB | 179072 | 163134 |
| 渲染子进程 RSS，KiB | 0 | 0 |
| 真实宿主 RSS，KiB | 468162 | 466226 |
| 宿主→业务就绪，ms | 3358.99 | 3326.42 |
| 宿主启动起算的串行旅程首帧，ms | 5031.02 | 4875.26 |
| 首次打开设置，ms | 43.71 | 192.82 |
| 关闭后从菜单重开设置，ms | 40.03 | 42.15 |

主窗首帧缩短约 8.2%，主进程少约 15.6 MiB；**代价是第一次打开设置多约 149 ms**。这是推迟未使用窗口的成本，不声称“主窗冷启加首次设置”的总成本降低。宿主的小幅采样差异不归因于此 UI 修复。候选仍慢于本轮真实旧版的 1125.78 ms；不把残余差距说成理论上限，不宣称已获得相对旧版的首帧优势。

末次运行 12/12 通过。8 场 Qt 窗口均实际使用 `Ctrl+,` 打开设置、Escape 关闭、桌面菜单重开；本次浏览器选项先真实勾选、重开后仍勾选，未启动任何浏览器或第二宿主。聊天草稿再次全选复制，逐字不变。启动链接按原设计在关闭时清空，不把保留凭据当作状态保留。GXTK7 重开会改变 X11 窗口 ID，悬停也会改变勾线颜色，均不作为状态丢失断言。

Qt 6.8.2 的 `gxde-aios-desktop` 目标构建通过；最后版本的 Python `py_compile`、shell `sh -n` 和上述真实安装窗旅程通过。未运行整套测试、未签收其他平台或矩阵整行。

## 原图、版本映射与复验输入

设备为 GXDE OS 25、Linux `6.18.53-amd64-gxde-desktop`、AMD Ryzen 9 9955HX，32 个逻辑 CPU。基础 Qt Core/Gui 为 `6.8.2+dfsg-9+deb13u2`，Quick 为 `6.8.2+dfsg-7`。详细环境及字体文件摘要保存在 `N01/fixture-metadata/machine-metadata.txt`。

以下均为未经重绘的应用客户区原图，已经目审。前两帧在冻结新版和候选中的 PNG 字节完全相同，因此公开文件只保留一份；两个独立进程的各自原件仍保存在 `verified/02-new/` 和 `verified/03-candidate/`，没有用复制截图替代采集。旧 f7 对照原件在同轮 `verified/01-old/`，不公开再分发原版人物图。

| 原图 | 受测版本 | 尺寸 | SHA256 |
|---|---|---|---|
| [Qt 主窗首个正文帧](images/n01-qt-first-frame.png) | 冻结 5d64590b 与独立候选 | 1000×700 | `58f46bec5605a781798386db608b5be7e21ae148f7fd58dce014e6b8d278216f` |
| [Qt 主窗同段 Unicode/键盘输入](images/n01-qt-input.png) | 冻结 5d64590b 与独立候选 | 1000×700 | `874d1844fbf68c14ef6eaffe4c98c77a50e6f29178c6f52c42ee3744939e2a7a` |
| [候选首次设置打开](images/n01-candidate-settings-first.png) | 独立候选 | 840×640 | `0335dbfdee878bc3bdd64c84dead91743f6bde66bb33e3d035b934915d8b31c8` |
| [候选切换本次浏览器选项（未启动）](images/n01-candidate-settings-selected.png) | 独立候选 | 840×640 | `dcaeeb7505334ad05c00d43b97159ecc0a3ba92a17244a0c4f349ba803c9379d` |
| [候选关闭后从菜单重开，勾选仍在](images/n01-candidate-settings-reopened.png) | 独立候选 | 840×640 | `bea89d82b88770393c7f371f3deb61242e5a9cc13c36cd9191b7a4c2eac33c77` |

冻结安装件已通过 Tailscale 保存到 `N01/inputs/`，并重新核对完整 deb SHA256。复验时从该目录重建独立的 `old/`、`old-host/`、`new/`、`toolkit/`、`legacy-webengine/` 前缀，将 `fixture-metadata.tar.gz` 中的字体配置、合成 passwd/machine-id 与 ACP 转发入口放在 fixture 根，再复制仓内三份脚本。候选另解压到 `candidate/usr/bin/`，只读引用同一冻结宿主。设备上的解包目录和每场运行资料在收尾删除；原图、摘要、日志和精确输入留在唯一证据根，不安装或卸载共享系统包。

## Lazy 设置的定向回归复验

本节是 `8c25de6d` 之后的控件回归修正，不更新上节旧/新/候选冷启和 RSS 样本。这里的 `Main.qml` 内容 SHA256 为 `43b60ab0c870b0222e0e34df9cc1a757576582a44f83872a2c510ac1b6841d35`；没有把新源码冒认为上节 `92cdd9d5…` 二进制。

- 设置未创建或未显示时，保存失败提示交给主窗；设置可见时仍交给设置窗。不通过创建隐藏设置窗口处理错误。
- 偏好迁移预览在设置未创建时由主窗拥有，设置创建后改由设置窗拥有；两条路径都用实际文件选择与预览验证。
- `chatConnection` 路径继续传 `true`，菜单/快捷键默认 `false`。测试明确覆盖换宿主后的连接按钮焦点，以及再用普通快捷键打开时不沿用前次标记。
- 既有用例不再在用户动作前索取 `settingsDialog`。真实菜单与快捷键触发首次创建，关闭后复用同一设置对象，编辑器草稿和焦点归还仍有断言。
- 窗口已经暴露不等于导航的 `Qt.callLater` 初始化已经完成。导航查找放进 `QTRY`，不再缓存早期的空指针；仍要求真实导航对象具有焦点，原来的方向键、Tab、勾选和偏好持久化断言保留。

对照是未修改的 `5d64590b` **源码**与本次修正，在相同 Qt 6.8.2/GCC 14.2、相同 GXTK7/Bernese、Release/BUILD_TESTING 配置中构建四个目标。使用私有 offscreen 与既有 Xvfb/Openbox 入口；两边均未打包 Host runtime，这是控件测试配置，不冒充正式安装件或新的同机性能实测。

| 既有定向组 | 冻结源码失败数 | 本次失败数 | 达到的失败阶段 |
|---|---:|---:|---|
| shell | 1 | 1 | 原有 `todoButton` 动作不存在 |
| 本地化 | 8 | 8 | 相同分区/视口后段断言，不再提前停在导航对象 |
| 偏好迁移 | 1 | 1 | 同一大字预览键盘用例 |
| X11 外观四场景 | 4 | 4 | 相同 `chatAppearanceButton` 子菜单动作尚无窗口 |

这些组**并非全绿**。原始共有失败全部保留，没有删断言或扩修。shell 的新增四场失败已清除：keepalive、全屏偏好与传送门两条入口均重新通过；本次 shell 汇总为 13 过/1 失败，冻结源码为 10 过/1 失败。首次创建/复用/焦点、保存失败双路径、连接标记切换和新增迁移父窗用例均通过。

逐个失败用例、断言、Actual/Expected 表达式和出现次数的对照全部一致，新增失败阶段为零；原始几何值与日志未改写。完整日志位于唯一证据根的 `lazy-frozen-baseline-checks.log`、`lazy-regression-final-checks.log`、`lazy-frozen-baseline-results/` 和 `lazy-final-results/`；机器可读对照为 `lazy-failure-stage-comparison.json`。

下面两张是实际生产 QML 的 Qt 6.8.2 offscreen 原图，已经目审；仅演示保存失败的通知归属，不标作设备物理显示或性能样本。

| 回归原图 | 尺寸 | SHA256 |
|---|---|---|
| [设置尚未创建时，保存失败提示在聊天窗可见](images/n01-lazy-save-failure-chat.png) | 800×780 | `4bb2f98cf48999a0fbb2944fcffe59b3e8fcfc1eeb7f0c2ba482ac5372ec22a9` |
| [设置已打开时，保存失败提示在设置窗可见](images/n01-lazy-save-failure-settings.png) | 800×680 | `acef4b19ed626ae92dc7264ee578ba370cf351406192cb4fd797ca247a405a11` |
