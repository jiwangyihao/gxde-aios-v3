# 实机与视觉验收进度

**原版视觉并排 4/4 组已签收。功能实机从 57 增至 66/144，余 78 项。** 已取消的 F111 不计入分母。[视觉签收时的快照](https://github.com/jiwangyihao/gxde-aios-v3/blob/7c811d042ce309070ca09a4e34897b44695651bc/README.md) · [四组目检表](GXDE-VISUAL-BASELINE.md) · [图片与受测版本](GXDE-VISUAL-IMAGES.md)

## F100 网页抓取：成功和失败均显示最终来源

GXDE OS 25.5 的 `44ceba8c` 使用两个独立的 Qt 会话和两个本机测试来源。第一场经 302 跳转后，工具卡显示最终地址、HTTP 200 和服务器实际返回的正文。第二场经 307 跳转，最终 HTTP 响应也是 200；工具因不支持 `application/octet-stream` 报错，卡片同时显示失败原因和最终来源地址。

每场均只有 1 条用户消息、1 次工具调用和 1 个结果，不带账号凭据。驱动、同一个 Qt 进程和宿主均退出 0。早先一次因测试资料目录不符合隔离条件退出 1，没有发出网页请求，不计通过。[宿主专项入口](../../workspace/gxde-aios-plugins/test/web-fetch-origin-host.mjs)

## F004 手动标题与 F136 弹窗停点

在 GXDE OS 25.5 的 `44ceba8c` 上，先验证普通会话能产生自动标题，再验证用户改名遇到迟到结果时的行为。生成候选、用户命名、释放候选、流结束的事件顺序依次为 54、56、57、58。切回会话后仍显示用户输入的 `My river title`。Qt、宿主和驱动均退出 0，15:03:24.373756（北京时间）还锁，F004 整行通过。[会话标题入口](../../workspace/gxde-aios-desktop/qml/ChatNavigation.qml)

F136 的同版原批次在“添加文件”处停止。驱动等待同进程可见菜单项超时，观察列表为空，退出 1，于 15:04:08.972652（北京时间）还锁。保留失败原件，整行不计通过。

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

首批时 F098 只有宿主结果，第二批才补齐同一批会话对应的三张正式 Qt 卡片。F096 仍只证明越界目录和无权限文件被拒，尚缺普通文件按工作区边界拒读的证据。

## 分词和真实地址：签收的四张原窗

以下都是 `1b26f962` 在 GXDE OS 上的原窗，只使用示例文字和地址。左上是零选，右上是在同一窗口按住鼠标跨行选中 4 个词；末词 `notes` 完整可见。下排是在 420 像素宽的传送门点“查看地址”前后，地址没有打开或下载，关窗后焦点回到原按钮。

| 操作前 | 操作后 |
| --- | --- |
| ![分词初始未选](images/visual-001-words-default.png) | ![跨行滑过四个词后高亮，计数为四](images/visual-001-words-selected.png) |
| ![查看地址、复制地址、整理空白和起草待办均未折行](images/visual-005-actions.png) | ![真实地址正文完整，底部为确定和复制](images/visual-005-address.png) |

按独立窗口几何复扫未经合成的 RGBA：四帧的内框全透明像素均为 0。品红衬底和原位 4× 圆角裁图用于目检，未把阴影边缘的半透明像素误判为内框透底。以上是视觉验收，不据此新增任何功能整行。

## 联合版：用同一张摄影壁纸复查首页和菜单

`81409ecf` 的浅色首页、关闭壁纸和菜单已勾选三态通过了人工目检。下图是同一安装件的深色原窗，不是下方 `93e0e3a5` 的历史图。深色八个状态中，每帧扫描 475,888 个内框像素，全透明点为 0；主卡左上 T 型接缝的 4× 裁片内全部像素均不透明。外窗圆弧的抗锯齿不与内部接缝混计。

| 深色首页，应用内已选实景照片 | 同一安装件的深色菜单，背景项已勾选 |
| --- | --- |
| ![联合版深色首页](images/integrated-home-dark.png) | ![联合版深色标题菜单](images/integrated-menu-dark.png) |

摄影：[黄石国家公园大棱镜泉](https://commons.wikimedia.org/wiki/File:Grand_prismatic_spring.jpg)，Jim Peaco／美国国家公园管理局（PD-USGov-NPS）。

### 同一联合版的主聊天

为对照原版 034／035，聊天单独使用浅色、无壁纸，在同一回合实际收起和展开思考块。两种状态的表线都宽 527 像素，正文列宽 530 像素；不把两者写成原版的约 588 像素。下图为收起态，无上传，不含用户对话。

![联合版实机主聊天：思考块收起，表格铺满阅读列](images/integrated-chat-table.png)

## 设置与空待办：已目检的页面

设置首节「引擎连接」、末节「连接代理」和 004 空待办的画面已获认可。待办 `3c481966` 与原版为同一状态：自然打开，深色，320×136、1×。原窗可见「0 项」；同步状态由辅助功能描述及取景前后同一宿主的已认证空列表确认。43,308 个内框像素没有一个完全透明。

![已同步的空待办原机窗，左上显示零项](images/todo-empty-synchronized.png)

## GXDE OS 首页与标题菜单：实景壁纸下复拍

`93e0e3a5`，900×620、1×，浅色和深色各取八帧。使用同一张应用内壁纸，分别打开、关闭背景并核对菜单勾选。每帧按窗口几何扫描 475,888 个内部像素，全透明像素均为 0；每帧另留原始 RGBA、品红衬底和 T 型接缝 4× 裁片。这是该版本在 KWin 下的结果，不是整组外观签收。

| 主题 | 首页，壁纸已启用 | 同一窗口，菜单显示勾选 |
| --- | --- | --- |
| 浅色 | ![浅色首页与连续的圆角接缝](images/root-home-light-photo.png) | ![浅色标题菜单已勾选背景](images/root-menu-light-checked.png) |
| 深色 | ![同一照片下的深色首页](images/root-home-dark-photo.png) | ![深色标题菜单已勾选背景](images/root-menu-dark-checked.png) |

应用内摄影：[黄石国家公园大棱镜泉](https://commons.wikimedia.org/wiki/File:Grand_prismatic_spring.jpg)，Jim Peaco／美国国家公园管理局，公有领域（PD-USGov-NPS）。四张图都是应用原窗；不含桌面或用户提供的参考图。

## 12 月 9 日 · GXDE OS 功能实机通过 57/144

### 桌面原生能力与会话验证

**F025 会话选模。** 两个测试账号都有同名模型。在正式选择器切换四次，选择本身没有发出请求；六次明确发送均到达相应账号和模型，对照会话不变。[同一窗口收到两个账号的回复](images/f025-account-routing.png)

**F077 发现新模型。** 正式宿主三次向两个测试目录发出请求并发现新 ID。已有配置和两个会话选用的模型都没变，没有推理请求。本项没有测试桌面发现按钮或保存新模型。[发现后仍选着原模型的会话](images/f077-original-model-after-discovery.png)；目录请求和零写入由宿主记录核对。

**F081 断线后的用量。** 原窗口重新订阅同一会话后，本次用量仍是 87 个 token：非缓存输入 72、缓存读取 11、输出 4。重新订阅没有再发题。[重新订阅后的用量](images/f081-reconnected-usage.png)

**F101 一次许可不跨工作区。** 两个工作区各有一个同名文件。在第一个窗口点「仅允许一次」，文件只读了一次；在第二个窗口拒绝，没有执行读取。两个原文件均未改变。[第二个工作区拒绝读取](images/f101-other-workspace-denied.png)

**未通过的三项。** F005 能多选会话，但宿主不支持永久删除，没有逐项删除回执。F078 没有已注册的模型目录保存接口，未能验证元数据保存后重开。F082 的两笔测试请求，一笔明确返回 USD 0，另一笔没有费用字段；正式宿主和窗口都显示「未报告」。这不是商业扣款测试。

**F103 任务依赖。** 在 GXDE OS 原机启用官方团队工具后，A 未完成时领取 B 返回 `TEAM_TASK_BLOCKED`；完成 A 后 B 才就绪，显式领取才开始。旧修订的修改被拒，五笔日志冷读一致。本项没有图形面板或模型调用。

**F140 生成参数设置。** 默认温度和 Top-p 均显示不能保存的原因，配置修订未变。将支持的输出上限改为 77，再冷开一个 Qt 进程，回环模型实际收到 77，没有温度和 Top-p 字段。[原生设置窗，仅遮测试路径](images/f140-disabled-default-temperature.png) · [冷开后的同模型回复](images/f140-cold-window-reply.png)

**F010 成功回执丢失（P2，开放）。** 用户从 `bf97cb9a` 的窗口只点一次发送。宿主已经接受请求，给桌面的 HTTP 响应丢失而 WebSocket 仍连接。宿主收到了两笔相同 RPC ID、请求 ID 的发题，去重后只有一条用户消息及一次模型调用。整行因重复发题重新开放。[原窗消息状态](images/f010-admitted-reply-lost.png)；重复次数来自宿主收件记录。

### 历史、媒体草稿与桌面服务

**F028 托盘隐藏与退出。** 通过正式应用注册的托盘菜单事件隐藏与唤回同一个待办窗口。退出独立待办后，聊天草稿及暂存条目保留。随后全局退出，Qt 自然退出 0，外部自有 DSH 仍在。[退出待办后的原聊天草稿](images/f028-chat-after-todo-exit.png)

**F086 余额请求失败。** 用测试资料启用余额扩展。受控 HTTPS 回环首笔返回 12.34 CNY；下一次 503 明确显示失败，清除旧金额，也没有把失败记为零。两次查询均未调用模型。[成功的测试余额](images/f086-balance-known.png) · [失败后不再显示旧余额](images/f086-balance-http503.png)

**F087 不支持的中转余额接口。** 只向测试中转站匿名查询元数据。端点返回 404 后，正式扩展显示「不支持此余额接口」，没有继续发送认证额度请求，也没有调用模型。[不支持接口的原机提示](images/f087-unsupported-balance-api.png)

**F131 拖入音频后无需先勾选。** 旧版拖入 PCM 后有读取按钮，但点击失败，要先勾选。修复版 `99f629e9` 上，同一文件在两种状态下都显示 0.375 秒、576.0 kbit/s；暂存修订未变，也没有启动播放器。原来已验的格式读数不重复计分。[旧版失败](images/f131-dropped-unchecked-failure.png) · [修后直接读取](images/f131-dropped-audio-read.png) · [勾选对照](images/f131-selected-audio-read.png)

**F009 旧对话归档可逆。** 导入合成的旧 chat.json，在只读归档中查看原有的 read/denied 与审批 rejected 记录，恢复出的 307 字节文件逐字节匹配输入。冷开另一个 Qt 进程后仍是同一归档，打开及恢复期间没有创建会话、发题、上传或执行工具。 · [归档里保留原工具与审批记录](images/f009-readonly-archive-tool-state.png)

**F131 音频时长与码率。** 原机属性窗对 24 kHz、24 bit 的整数 PCM 显示时长 0.375 秒、码率 576.0 kbit/s。可变码率 MP3、格式块不完整的 WAVE 及截断 RIFF 都显示未知，并各自说明原因，没有打开音频设备或修改暂存项。 · [已选 PCM 时长与码率](images/f131-selected-pcm-properties.png) · [不支持的 VBR 未报数值](images/f131-selected-vbr-unknown.png)

**F088 容量、费用与钱包分栏。** 切换两个真实会话后，分别看到容量、单次及累计用量、没有可核验费率时的不可估价，以及「尚未查询」的钱包。3 次显式模型请求完成，只翻页时余额查询次数为零。[原机费用页](images/f088-usage-and-unpriced-fees.png)

**F047 模型图片描述草稿。** 纯文本模型明确提示不支持图片，保留文字与原图。切到支持图片的模型后明确再发，实际收到原 82 字节 PNG，摘要一致。两次显式尝试共触发一次模型调用。[图片被拒时保留的草稿](images/f047-text-only-model-refusal.png)

**F143 切换数据目录。** 将桌面数据目录从旧位置切到新位置，之后选择只读目标收到 EROFS。定位文件的 inode、修改时间与 SHA-256 均未改变。三个不同 Qt 进程的窗口几何只写入当时的活动目录，非活动目录写事件为零。[保留当前目录的明确提示，仅遮测试路径](images/f143-readonly-rollback.png)

**F079 上下文窗口覆盖。** 从原来的未知容量起，0、负数、小数及超出安全整数范围的值均被拒绝，配置修订未变。只对所选模型写入 88,000 后显示真实分母，清除覆盖后恢复未知。三笔请求的输出上限始终为 128。[非法值拒绝](images/f079-invalid-context.png) · [清除后的未知容量](images/f079-unknown-after-clear.png)。[合法 88,000 覆盖](images/f079-selected-context-88000.png)。三图仅遮测试目录。

**F076 推理强度。** 支持的测试模型选高强度后收到 reasoning_effort=high；在同一模型恢复默认后，下一次请求完全省略强度字段。不支持强度的文本模型没有该控件，也没有收到强度字段。三次接收记录均与宿主相符。[高强度窗口](images/f076-supported-high-effort.png) · [不支持强度的窗口](images/f076-unsupported-model.png)

**F045 模型翻译草稿。** 同一正式 Chat 先显示原文、提示和中英翻译方向，加入目标草稿时上传、模型和发送计数均为零。明确点击发送后回环模型仅收到一次，文本与草稿一致。[含目标语言的待发草稿](images/f045-draft-original-language.png)

**F046 图像文字提取草稿。** 原 PNG 加入指定会话后可在本机预览、关闭预览，期间无上传或模型调用。明确发送一次后，本机接收端才收到相同 MIME、长度和 SHA-256 的图片。[明确发送前的本机图片预览](images/f046-local-before-send.png)

**F023 附加说明与消息来源。** 在 `bf97cb9a` 的正式聊天窗发问时，DSH 分别记录了直接输入、来自用户配置的附加说明和系统规则。受控模型以 `user` 角色收到前两者，以 `system` 角色收到系统规则。清除配置并冷启后，同一会话的下一条上下文快照不再包含旧说明，权限保持原值。两次宿主各有一次发送和一次模型调用。配置通过正式 DSH 用户资料加载。[清除附加说明后的同一会话](images/f023-cleared-user-instructions.png) · [配置生效时的第一回合](images/f023-active-user-instructions.png)

**F123 消息版本树。** 在同一条消息上执行一次「编辑并分支」，版本窗中的原消息、编辑后的消息及分叉位置与宿主记录对应。点开删除政策只显示说明，没有删除请求。重启桌面和宿主后，原文和修改后的正文均能从版本窗读回，冷开没有新增模型请求。[原版本与删除政策](images/f123-readonly-original.png) · [冷开后的编辑版本](images/f123-edited-version-after-restart.png)

### 暂存服务不可用时的聊天

在 GXDE OS 25.5 原机上，`bf97cb9a` 的暂存服务请求返回 HTTP 404，Portal 显示「暂存区只读」。切到同一桌面进程的 Chat，用户发送一次，同一 DSH 宿主下的受控回环模型回复一次，原会话正常完成。上传和暂存写入均为零。

F058 的完整降级场景还需在窗口导航后端不可用时验证一次通知、暂存、内容工厂和聊天。原机 KWin 始终提供 X11 窗口列表，在自有进程的隔离环境也能读到，设备没有可用的原生 Wayland 会话。该组合场景仍待复验。[暂存只读与 404](images/f058-staging-unavailable.png) · [故障期间完成的会话](images/f058-chat-during-staging-failure.png)

### 聊天核心功能

聊天批次 16 项全部实机通过。受测版本 `bf97cb9a`，GXDE OS 25.5 上的正式 Qt 6.8.2 聊天窗、DSH 宿主和受控本机模型。每项有独立运行记录。 本批公开 26 张实拍，其中 5 张只遮住测试路径，其余像素保留。

- **F001 新建、发送和取消。** 在窗口里只新建一个会话。第一笔回复完成，第二笔按停止后，原会话的结束原因记录为用户取消。两次发送对应两次模型调用。[同一会话的取消状态](images/f001-user-stopped-turn.png)
- **F003 两个会话并发切换。** A、B 各发送一次，同时保有两条回复流。B 在前台时，A 的增量只进入 A。切回 A 可见续写，最终两份正文各归原会话。[切回 A 后的实际正文](images/f003-return-to-stream-a.png)
- **F011 流式 Markdown。** 分片到达时，窗口已显示中文、加粗文字、行内代码和代码块；第一笔最终正文的 UTF-8 与源文逐字节相同。第二笔在窗口按停止后保留已收到的中文前缀。第三笔由本机模型返回 HTTP 422，原窗显示失败，历史仍能区分完成、用户取消和错误三种状态。[取消前缀和错误提示](images/f011-markdown-stream-error.png) · [首个中文分片](images/f011-first-chunk.png) · [流式中已绘出的粗体及代码块](images/f011-markdown-in-progress.png)
- **F014 关窗保活。** 收到第一段后关闭聊天窗。隐藏期间原回复继续生成，重开同一会话可读到中间增量与完整结尾，宿主只调用一次模型。[关窗重开后的完整回复](images/f014-reopen-running-chat.png)
- **F006 重新生成可追溯。** 从消息气泡确认重新生成，正式宿主的分支回执关联原会话、子会话和分叉位置。两笔请求各有独立标识，子会话模型收到与原消息相同的文本。[正在查看重新生成的子会话](images/f006-regenerated-child.png)
- **F007 编辑期间旧回复的归属。** 原回复仍在生成时编辑并分支。子会话的模型收到编辑文本，随后释放旧流，晚到正文仅写入原会话，当前子会话保留编辑后的历史。[旧流完成后子会话仍保留编辑文本](images/f007-edit-keeps-child.png)
- **F015 取消文件选择。** 在正式文件选择器输入自有测试文件后点取消，返回后草稿没有附件。没有上传、提交消息或调用模型。[取消选择后草稿没有附件](images/f015-cancel-leaves-no-attachment.png)
- **F016 多窗附件投递。** 两个独立窗口从真实拖源各接一个不同文件。每个窗口只出现自己目标会话的附件，切换再返回可恢复。两个文件摘要及两个进程、窗口身份已核对，上传和发送均为零。[窗口 B 只收到 B 的文件](images/f016-separate-window-target.png)
- **F018 图文附件与缺文件。** 从正式多选窗口选取 UTF-8 文件和 PNG，明确发送一次。目标会话的本机模型收到完整的 36 字节文本（含中文、换行和 λ）以及 99 字节 `image/png`，图片 SHA-256 与原件一致。另选一张图，再移走原件，窗口提示文件名并保留草稿，没有新增上传、发送或模型调用。[缺失原件时的聊天窗](images/f018-missing-original.png) · [发送前的图文草稿](images/f018-selected-text-and-png.png)
- **F012 工具卡与思考显示。** 正式 `read` 成功、文件缺失和用户中止时，原窗的工具卡与宿主记录按调用 ID 对齐，切换会话仍各归其主。展开后能读到受控模型生成的测试文本。[读取进行中的窗口，已遮去测试文件路径](images/f012-running-path-redacted.png)
- **F019 提问答复。** 前台提交沿原回合继续。超时后须明确选择「作为新回合发送回答」才产生第二回合，使用同一个调用 ID。前台取消与超时后本地忽略也各有独立回执。[前台提问](images/f019-answer-current-turn.png) · [超时后的入口](images/f019-answer-new-turn.png)
- **F049 暂存区加入目标草稿。** 分两次加入文本和 PNG 时没有上传、发送或调用模型。另一会话没有这份草稿。目标会话明确发送后，模型只收到一次，文本和图片摘要与暂存原件一致。[提交中的目标窗口](images/f049-submitting-selected-draft.png)
- **F002 同名工作区按宿主归属。** 两个 DSH 宿主各有一个 `same-project`。从宿主选择器往返，只有所选宿主的会话出现在原窗，两个工作区和会话身份都不同。[切至第二个宿主](images/f002-second-host-only.png)
- **F020 拒绝后切换权限模式。** 先在窗口拒绝文件读取，再从同一窗口切到只读模式。模式切换成功，原审批依然为拒绝，实际文件读取为零。[模式切换后仍为拒绝，仅遮测试路径](images/f020-refused-after-mode-paths-redacted.png)
- **F022 中止后重启宿主。** 实际读取成功后在原窗口停止回合。从设置重启 Qt 直接管理的 DSH，旧子进程退出，新进程归同一 Qt。原会话和已提交工具结果自动恢复，重启前后均只有两次模型请求。[重开后的中止状态，仅遮文件路径](images/f022-restarted-path-redacted.png)
- **F024 容量未知的处理。** 同名模型的已知路由显示上限 1,000,000、上次输入 12,500 和 1.25%；未知路由显示已用 83、上限未知，没有百分比。选择未知路由后，保护性失败在实际派发前发生，原路由用量不变。[已知容量](images/f024-known-path-redacted.png) · [未知容量](images/f024-unknown-path-redacted.png)

<details>
<summary>同批的另外五张对照原图</summary>

- F002 · [切换前的宿主 A](images/f002-host-a-before.png)
- F003 · [前台 B 的流式回复](images/f003-selected-only-b.png)
- F014 · [关窗前仍在生成的原回合](images/f014-running-before-close.png)
- F016 · [窗口 A 只含自己的附件](images/f016-target-only-a.png)
- F049 · [明确发送前的目标草稿](images/f049-target-after-image.png)

</details>

### 单实例与待办

在 GXDE OS 25.5 的 2560×1600 内屏上，从正式桌面项启动待办。以下三项使用同一安装件，进程实际加载了 Qt 6.8.2、GXTK7 `c69c9a0e` 和 Bernese `dd60c118`。

| 功能 | 原机结果 |
| --- | --- |
| F029 · 单实例与窗口唤醒 | 再次启动待办，原窗口保留草稿和事项。随后打开传送门、聊天、待办，始终是原桌面进程和同一个 DSH Host。四次再次启动均正常退出。 |
| F027 · 待办独立入口与离线状态 | 仅停测试 Host，待办提示同步已暂停，保留原事项，禁用添加。编辑后隐藏再唤回，草稿完整。Host 冷开读回同一事项的 ID、修订 1 和未完成状态，冷读没有写入。 |
| F050 · 待办增删、完成与持久化 | 同机两个独立 Qt 进程显示两个同名事项。一端勾选目标后，另一端按旧修订删除，服务明确拒绝。重新选择另一事项才删除成功。Host 和两窗冷开后均读到原目标，勾选、修订 2 保留，冷开零写入。 |

受测桌面为 `00db0074`、`e05ac6ee`、`0e31da21` 的组合，ELF SHA-256 为 `89e20218b5127b090566b13ffca99036970e130ba1496bba98445ba923d7cd25`。Host 源码为 `9cc6a1bb`。三项结论均对应这份安装件。唤回、离线、同名事项勾选及冷开各有一张应用窗原图。

| F029 · 唤回后保留草稿 | F027 · 离线提示与禁用的添加按钮 |
| --- | --- |
| [![唤回后的待办显示原事项和未发送草稿](images/f029-todo.png)](images/f029-todo.png) | [![服务断开后可编辑草稿，并提示手动刷新](images/f027-todo.png)](images/f027-todo.png) |

| F050 · 勾选其中一个同名事项 | F050 · 重启后保留已勾选的事项 |
| --- | --- |
| [![同名两项里只有目标已勾选](images/f050-same-name-checked.png)](images/f050-same-name-checked.png) | [![冷开后只剩同一个已完成事项](images/f050-cold-survivor.png)](images/f050-cold-survivor.png) |

### 桌面批量实测

本批在同一台 GXDE OS 原机跑完 18 项，16 项通过，F026、F035 两项失败。加上前批三项，累计 19/144。通过项分别对应 `700d2c2d` 或 `bf97cb9a` 的真实安装窗和随包入口。

<details>
<summary>其余六张原机对照图</summary>

- F034 · [批量删除确认窗口](images/f034-bulk-confirm-before-concurrent-add.png)
- F038 · [缺少 PDF 关联时的提示](images/f038-pdf-none.png)
- F039 · [有效链接的真实地址菜单](images/f039-link-decoded.png)
- F013 · [未选择会话的欢迎页](images/f013-welcome-unselected.png)
- F026 · [同版本连接宿主后可以暂存](images/f026-connected-control.png)
- F125 · [并发拖排的旧修订提示](images/f125-same-owner-stale-order.png)

</details>

**F032 全局拖入与自动面板。** `bf97cb9a` 在关闭自动弹出时保持 Portal 隐藏；开启后持有真实拖拽，原本隐藏的面板在放下前映射，源窗保有焦点。取消零写入；明确投递仅新增一次暂存，无模型调用、上传或消息发送。[物理拖动时出现的正式面板](images/f032-global-drag-overlay.png)

**F035 修前反例。** 在 `bf97cb9a` 上，固定项拖出后保留，按 Esc 取消时目标未收件。未固定项送给 XDND v5 目标时，目标实际收到 19 字节并发送肯定 Finished，源窗口仍提示保留，宿主未收到移除请求。当时据此重新打开该行。[拖出后仍显示保留的原窗](images/f035-retained-after-finished.png)

**F035 修后通过。** Linux xcb 发行构建现在要求编入 XRecord 源端拖放回执观察器。在原设备、原 SDK 和同一 XDND v5 目标下，固定项交付后保留，取消时目标零收件。未固定项被确收后，宿主只移除原 ID 一次（修订 4→5），对照项保留。受测 ELF `8b591021`。[修复提交](https://github.com/jiwangyihao/gxde-aios-v3/commit/a9c5cbd6de85d7257aa83a1f3490406d6b2cb6ff) · [原窗只剩对照项](images/f035-receipt-confirmed-source.png) · [固定状态的原始对照图](images/f035-pinned-before-drop.png)

**F013 首屏和会话切换。** `bf97cb9a` 在空首屏显示问候语。A→B→A 的普通动画双向各采到 16 级，减少动画时为一级。正式宿主仍只有原两个会话，切换没有新建、发送、上传或模型调用。[减少动画的实际工作区](images/f013-reduced-motion-workspace.png)

**F034 暂存排序与批删。** `bf97cb9a` 已按原 ID 排序。一个窗口开批删确认，另一窗新增后，旧确认保住全部四项；按新修订只删除两个原选项。[保留原未选项与并发新增项](images/f034-concurrent-retained.png)

**F125 待办拖排冲突。** 同一原机两窗提交原始拖排请求，先到者生效，旧顺序修订收到 todo/stale-order。两窗及 Host 冷开后均显示胜方顺序，无自动重试或冷开写入。[冷开的真实待办顺序](images/f125-cold-winning-order.png)

**F141 会话置顶与普通排序。** 四次置顶与取消置顶有实际状态读回。在未置顶行拖动只改变普通顺序。Host 和两个独立用户资料冷开后都显示原置顶序与普通序。[冷开后置顶与普通会话](images/f141-pinned-and-regular.png)

**F026 离线暂存已修复。** 旧版 `bf97cb9a` 没有聊天宿主时只能读，不能添加。修复版 `e31df914` 从独立传送门冷开，一次保存产生一项；随后启动聊天宿主，读到同一条记录和修订 1，写者仍是原进程。并发修改只接受一笔，另一笔必须明确重试；暂存服务本身不可用时仍只读，不创建另一份索引。[旧版失败](images/f026-offline-entry-readonly.png) · [离线保存](images/f026-offline-single-save.png) · [打开聊天后仍是同一项](images/f026-chat-reuses-offline-item.png) · [写者不可用](images/f026-writer-unavailable.png)

**F038 打开、预览与播放。** `bf97cb9a` 对 TXT、PDF、WAV 的三种动作均向独立默认程序交接原件字节。无关联时分别提示相应 MIME，取消没有启动接收端。[正式窗口提交预览请求](images/f038-owned-pdf-handler.png)

**F040 下载取消及失败保留。** 在自有回环服务取消下载时无请求、无文件。64 KiB 私有目标写满时旧文件和暂存项均保留，换路径重试与原始字节相同。[窗口提示临时文件写入不完整](images/f040-preserve-download-target.png)

**F036 暂存区去重与清理。** `bf97cb9a` 对同一文件重复拖入复用原 ID，同名不同内容分别保留。三项限额下第四项收到 413，原列表保持。已固定的失效引用不被清理，取消固定后只清除该 ID。[清理后保留同名两项](images/f036-clean-missing-only.png)

**F057 关于窗口显示独立版本。** 对已安装的 `bf97cb9a`，中文已连接窗口分别显示应用 0.1.0 和扩展桥 0.4.0；英文离线窗口仍显示应用 0.1.0，扩展桥显示 Unknown。两种语言均从正式标题栏菜单进入。[英文离线关于窗](images/f057-about-english-offline.png) · [中文已连接关于窗](images/f057-about-chinese-online.png)

**F033 多类型暂存。** 桌面与 Host 都重新启动后，文本、链接、文件引用和 PNG 四个原 ID、顺序、类型、正文及文件摘要保持一致。[冷开后的四项](images/f033-cold-staging.png)

**F042 中文分词。** 输入文本和 UTF-8 文件的七组分词与 UTF-16 边界符合固定 ICU 参照。原窗拒绝非法及截断的 UTF-8。[原机分词与 UTF-16 区间](images/f042-segment-offsets.png)

**F043 提取链接和邮箱。** 原窗将相同链接和邮箱去重，自有监听端收到的 GET/HEAD 请求为零，暂存修订保持不变。[原机提取结果](images/f043-extracted-links.png)

**F130 本地主色提取。** 正式 gxde-image-color 入口在原机对 PNG、JPEG、WebP、GIF 首帧各运行两次，颜色一致，透明图被拒，零上传。图中是图片工厂的原界面，取色结果由随包命令测得。[原机图片工厂入口](images/f130-image-factory.png)

**F048 图片另存。** 在桌面 `700d2c2d` 的正式传送门拖入 259,790 字节的 PNG，确认暂存后移除拖源文件。另存到 64 KiB 私有临时盘，窗口提示空间不足，目标目录未留下残片。同一项换路径重试，保存文件与原 PNG 逐字节相同。

[![图片另存提示空间不足，原暂存图片仍可换路径重试](images/f048-save-no-space.png)](images/f048-save-no-space.png)

**F037 未知文件。** 正式内容工厂只提供查看信息和另存。界面显示文件名、772 字节及摘要，另存得到同一份数据，上传次数为零。[原机文件详情](images/f037-file-details.png)

**F039 真实地址识别。** 有效 Thunder 链接解析为原目标，菜单提供复制真实地址。损坏编码或目标无效时保留原文，解析结果为空。另核对 magnet、ed2k 和 HTTP 图片地址的类型，全程没有操作系统剪贴板。[原机无效地址菜单](images/f039-invalid-link.png)

## 既有实拍与缺陷记录

早期采图时，该测试会话尚未绑定 GXDE OS 客户端。那一轮复看了 3 张原版图和 5 张历史 v3 原机图，新增原机图 0 张。传送门空态和两项待办可用于布局对照。12 月 9 日起按受测版本和完整功能条件记录新的原机结果。

**既有设备结果（2026-12-07）：** 原有缺陷通过 5/7 项（GXDE 界面 4/6、Windows 编译 1/1）。Windows 11 原机的 Portal 保存、待办勾选已通过冷读；Chat 上次在请求模型列表前被拒，尚未发题；主托盘退出待验。

查一次操作实际测到了什么，见[按功能点逐项实机验收展示](#按功能点逐项实机验收展示)；查某个问题是否修好，见[缺陷修复与复验](#缺陷修复与复验)。首次通过、没有缺陷单的操作也在功能区展示，不计入缺陷单分母。

## 设置导航与传送门首图（隔离 Linux/X11）

2026-12-08，Qt 6.8.2、GXTK7/Bernese，受测版本 [`700d2c2d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/700d2c2d335c89df65d598a62dd9761b4cb757e2)。以下是服务器隔离安装窗的结果。GXDE 原机 005、006 仍待复验。

- **005 · 设置。** 中文和 `fr_CA` 英文回退，各验宽、窄两档。七个分区名称均完整，28 次选中都显示对应正文；4 次 Esc 都回到原未发送草稿。每种语言 33/37 项通过：另有 4 条 Ctrl+PageDown/PageUp 没有按预期翻页，两组共 8 条，原因未定。该基线的英文回退窗还留有一条中文模型状态。
- **006 · 手动传送门。** 在 1.75 倍受限工作区投递首张 PNG 后，窗口仍在工作区内，底栏可以展开、收起；功能检查 48/48。窗口右边和下边的少量痕迹原因未定，96 DPI 没有取得同状态首图，尚不能判断视觉是否通过。

**本次隔离安装窗原图（修前 `700d2c2d`）：**

| 中文窄设置窗 · 1× | 英文回退窄设置窗 · 1.75× |
| --- | --- |
| [![选中社区扩展后，右侧显示该页设置](images/server-2038-settings-zh-narrow.png)](images/server-2038-settings-zh-narrow.png) | [![fr_CA 英文回退下，Community extensions 在两行内完整显示](images/server-2038-settings-en-narrow.png)](images/server-2038-settings-en-narrow.png) |

[![1.75 倍受限工作区：首张 PNG 已入暂存区，计数 1/200，缩略图及图片操作可见](images/server-2038-portal-first-png.png)](images/server-2038-portal-first-png.png)

三张均为完整应用窗口，保留采集尺寸和右、下边缘原像素。设置窗显示的是当前视口，不是整页滚动截图。

## 小埃同学主窗对标（隔离 Linux/X11）

2026-12-08，Qt 6.10.2，xcb 软件渲染，1 倍缩放。点击图片可看完整客户区。

| 01 · 普通安装的离线首页 | 05 · 深色背景冷开后的菜单 |
| --- | --- |
| [![900×620 离线首页，未安装头像时问候文字居中](images/server-am1208-home-ordinary.png)](images/server-am1208-home-ordinary.png) | [![1180×780 冷开后，深色和设置窗口背景均已勾选](images/server-am1208-dark-cold-menu.png)](images/server-am1208-dark-cold-menu.png) |

这两张摄于 [`7ad5303a`](https://github.com/jiwangyihao/gxde-aios-v3/commit/7ad5303a7834cffbb6667cd1fa2e8bf6cb1233c2) 的普通安装窗。首页在未安装小埃头像时保留文字；右图使用 CC0 几何背景。冷开后首次输入前已恢复深色和原图，图中是随后打开的菜单：“深色”和“设置窗口背景”有勾选，“跟随系统”的蓝条只是高亮。两次正常退出均为 0。

此前 `0c2081a7` 的[离线首页](images/xiaoai-home.png)和[中文背景菜单](images/xiaoai-background-menu.png)保留原图：重连后草稿仍在，取消选图不改勾选。

| 02 · Code 子任务 | 03 · 会话与工具结果 | 04 · ACP 提问表单 |
| --- | --- | --- |
| [![Code 工作区内两个正在读取本地样本的子任务](images/xiaoai-code-subtasks.png)](images/xiaoai-code-subtasks.png) | [![会话中右对齐的用户消息和子任务读取结果](images/xiaoai-chat-tools.png)](images/xiaoai-chat-tools.png) | [![可选择答案的提问表单，下方保留取消和提交操作](images/xiaoai-acp-question.png)](images/xiaoai-acp-question.png) |

这三张拍自 `c1df3b654f65309f0af2801897e0738d06dc861c`。02、03 使用两个真实子任务读取自制样本；父回合停止后，子任务在测试放行读取后自然结束。03 展示的是读取结果，本次没有产生思考块或记忆工具记录。04 在正式提问流程中拍摄，选择答案和提交是两个独立操作。

## F136 · 聊天输入栏（隔离 Linux/X11）

两张图都是 740 × 520 的聊天客户区：中文浅色、1 倍缩放、侧栏收起，已连接的空会话 B。修前四个操作被聊天区底边裁掉；修后进入会话，不用滚动就能看全添加文件、粘贴、发送模式和发送。

| 修前 · [`facfe024`](https://github.com/jiwangyihao/gxde-aios-v3/commit/facfe0246c054cf50e5cceb9d188e96b4bc8672f) | 修后 · [`40dec40c`](https://github.com/jiwangyihao/gxde-aios-v3/commit/40dec40cffc5b35e0798dcc9095d48441ab6cdae) |
| --- | --- |
| [![修前：底部工具栏的图标和按钮文字被截断](images/server-se04-a-to-b-chat.png)](images/server-se04-a-to-b-chat.png) | [![修后：四个操作完整可见，空草稿时发送按钮禁用](images/server-f136-chat-toolbar-740x520.png)](images/server-f136-chat-toolbar-740x520.png) |

12 月 7 日 23:08 批次，Qt 6.8.2/X11 隔离安装窗独立验收 43/43。实际点开文件选择器后取消，粘贴了完整的三行文本（92 字节），并往返切换了发送模式。空草稿不能发送，粘贴后按钮启用，清空后再次禁用；本次没有点击发送。两次虚拟屏幕大小不同，对照的是同尺寸客户区。

## 隔离 Linux/X11：切换聊天宿主后的键盘焦点

**SE-04 · 纯键盘从 B 切到 A，再切回 B。** 关闭设置后，两个方向的焦点都回到了当前宿主的“DSH 已连接”按钮。下一键直接按空格，就重新打开了该宿主的设置，不需要先按 Tab 找回焦点。

| 从 B 切到 A，关闭设置 | 从 A 切回 B，关闭设置 |
| --- | --- |
| [![会话 N02 A，焦点在桌面宿主的连接按钮](images/server-se04-b-to-a-chat.png)](images/server-se04-b-to-a-chat.png) | [![会话 N02 B，焦点在聊天宿主 2 的连接按钮](images/server-se04-a-to-b-chat.png)](images/server-se04-a-to-b-chat.png) |

2026-12-07，复用已发布的[安装件 `facfe024`](https://github.com/jiwangyihao/gxde-aios-v3/commit/facfe0246c054cf50e5cceb9d188e96b4bc8672f)。Qt 6.8.2、GXTK7/Bernese、X11 软件绘制；主窗 740 × 520，设置窗 692 × 456。15 次往返输入均来自键盘，28 项检查全部通过。以实际连接来源和各自的会话身份区分宿主，以焦点状态和空格重开结果核对操作。没有发送用户消息或调用模型。

## 隔离 Linux/X11：待办编辑与手动传送门

**F136 · 矮窗中的内容工厂图标。** 2026-12-07，[修复版 `9048533e`](https://github.com/jiwangyihao/gxde-aios-v3/commit/9048533ea597d95d04477f0e4243c6feef865856) 在隔离 Linux/X11 的 Qt 6.8.2 软件绘制环境中独立复验。窗口为 840 × 624 像素，缩放 1.75 倍。初始位置的图标不再盖住反馈文字或底栏；向下滚动后，五个操作图标仍然完整。

| 主题 | 初始位置（修后） | 向下滚动（修后） |
| --- | --- | --- |
| 浅色 | [![浅色传送门：反馈行和底栏没有多余图标笔画](images/server-f136-factory-light-initial.png)](images/server-f136-factory-light-initial.png) | [![浅色传送门：滚动后五个操作图标完整](images/server-f136-factory-light-scrolled.png)](images/server-f136-factory-light-scrolled.png) |
| 深色 | [![深色传送门：反馈行和底栏没有多余图标笔画](images/server-f136-factory-dark-initial.png)](images/server-f136-factory-dark-initial.png) | [![深色传送门：滚动后五个操作图标完整](images/server-f136-factory-dark-scrolled.png)](images/server-f136-factory-dark-scrolled.png) |

两种主题都能复制名称、开关底栏固定，并从剪贴板读回与输入逐字节相同的 590 字节 PNG。“复制文件路径”读回了与原件 URI 对应的路径文字，但观察器提前停止，没有核对该路径指向的文件。默认打开和另存均未执行。三轮共六场操作驱动均退出 1；此次仅关闭图标越界，原机 006 仍开放。

**F050 · 待办编辑通过。** 使用[已发布的待办修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/f1600720eb63e70c0b06d2aa1d221c9aa71c868b)，将工作区从 1600×1000 缩到 360×188 后，同一编辑窗仍显示草稿末尾的选区，保存和取消按钮均可操作。取消没有写入；明确保存只更新原事项一次，修订从 1 到 2，另一个事项不变。

**F053 · 手动传送门窗口操作通过。** 在[手动传送门修复版](https://github.com/jiwangyihao/gxde-aios-v3/commit/7421ad43f571126ee02211bc88416f2315ae092e)中，1520×1100（1.5×）下拖标题只移动、拖角只缩放；560×920（2×）下，拖动底边后，窗口高度减少 48 像素，宽度不变。点击隐藏或用键盘隐藏都能撤下窗口，再次打开仍是原窗口。两种布局都可打开文件信息、复制全文，关闭后从原按钮按空格再次打开。

**F053 · 分数缩放时的空窗首开。** 在 Qt 6.8.2、1.75 倍缩放的隔离 Linux/X11 桌面上，[修复版 `bb2ab560`](https://github.com/jiwangyihao/gxde-aios-v3/commit/bb2ab560acf9a73bc170854d2a3775f80e786b91) 在三种工作区内都完整显示。每种工作区用新资料启动一次，输入前连续取样五次；下表为原生像素，窗框均为 840 × 522。

| 工作区（x, y, 宽, 高） | 修前窗框左上角 | 修后窗框左上角 |
| --- | --- | --- |
| 受限：37, 300, 2504, 626 | 870, 273（上越 27 px） | 869, 351（上余 51 px、下余 53 px） |
| 普通：37, 24, 2504, 902 | 869, 213 | 869, 213 |
| 零边距：0, 0, 2560, 1600 | 未采样 | 860, 538 |

[![分数缩放下，传送门空窗在受限工作区内自然打开（隔离 Linux 整屏原图）](images/server-f053-portal-first-open-inset.png)](images/server-f053-portal-first-open-inset.png)

三场均能用标题栏隐藏窗口、用底栏开启和关闭固定。此处关闭的是服务器空窗首开越界问题；未投递图片，[GXDE 原机的首图问题](#w9-lnx-006传送门首图入栈后出屏)仍开放。

| 窄屏视觉缺陷 | 修复前 | 修后独立复验（隔离 Linux/X11） |
| --- | --- | --- |
| `W9-2305-PORTAL-NARROW-001` · P2 · 已通过 | 选中文件行只剩图标和操作按钮，看不到文件名与类型。 | [文件行修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/a65e2652bccba2aa2f4d8311e8e54ff9409af433)：560×920（2×）时文字在控件上方，1520×1100（1.5×）时保持同行。选中、点击关闭文件信息、按 Esc 关闭这三个状态下，都能在行内辨认长文件名的首尾和“文件”类型；关闭后焦点回到原按钮。 |
| `W9-2305-PORTAL-NARROW-002` · P3 · 已通过 | 跃迁主图标与刷新圆箭头局部重叠。 | [图标间距修复](https://github.com/jiwangyihao/gxde-aios-v3/commit/2658b4c1897cbf710b0cd4bddc4381dc8fff6ccc)：窄、宽两档中，主图标到刷新按钮可点击区域分别间隔 16、50 个物理像素。点击主图标均未触发按钮刷新，点击刷新按钮各触发一次。 |

## 服务器实窗：星小火与桌面选择器

以下为 2026-12-05 在 Linux 隔离 X11 桌面拍摄的实际窗口；各项使用的版本在图旁注明。

**N08 · 星小火侧栏。** [受测桌面 `144d3a2d`](https://github.com/jiwangyihao/gxde-aios-v3/commit/144d3a2d3039b97c24eb66afa7dab834624c92bd) 的主窗只显示两行署名：“星小火 Sparky · Tyson Tan”和“CC BY-SA”。长链接、原文件路径和缩放说明移到“查看作品许可”。在同样的 1180×780 窗口内，浅色立绘的可见部分从 76×119 增至 248×389 像素。

![新版常规窗：聊天输入区旁显示放大的星小火和两行署名](images/server-sparky-sidebar.png)

[查看改版前的同尺寸整窗](images/server-sparky-first-launch.png)。在 800×600 的窄窗下，立绘可见部分为 214×336 像素；两行署名都留在侧栏内，输入区、许可和隐藏按钮可用。

![800×600 的聊天窗：作者和许可完整显示，输入区未被遮挡](images/server-sparky-sidebar-compact.png)

许可窗可滚读、复制完整说明，关闭后焦点回到入口。常规窗和窄窗的浅色、深色四次复制都与随包的 2712 字节原文一致。钛山 Tyson Tan 的原始设定稿按 CC BY-SA 授权，原文未注明版本；官网导出与显示版的来源、修改见[逐图署名](../../workspace/mascot-packs/spark.sparky/licenses/ATTRIBUTION.txt)。切换配色会同步更新作品与署名，主动隐藏后重启仍隐藏。

![从正式主窗打开作品许可，可以查看来源、缩放说明、路径及完整随包正文](images/server-sparky-artwork-license.png)

**N01 · 选择器与外观窗。** [控件合批 `0fc96bc2`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0fc96bc25fd3fef9cb80eb1b846f349b4134ea9c)在简中、英文各验模型、草稿目标和自定义下拉框。图中上方仍是已提交的模型，列表内蓝色高亮是方向键移动后的候选；取消保留原选择，确认才切换。[外观窗 `35da7bdb`](https://github.com/jiwangyihao/gxde-aios-v3/commit/35da7bdb0b4a80db8b4d6ef7972ed2caf5caabae)在两种语言的常规窗和窄窗中均能用键盘返回可见选项。

![模型选择器局部：已提交的 paper-sampler 与高亮的 other-row 分开显示](images/server-model-choice-preview.png)

## 服务器实窗：原版与新版 Portal、待办

2026-12-05，在同一台服务器的隔离 X11/Openbox 桌面新拍。每张图左边是[原版小埃 `f7f8afda`](https://github.com/GXDE-OS/gxde-ai-see/tree/f7f8afdac9c086f98daea366fc52297bb48f63c9)（Qt 6.8.2），右边是[已安装的新版 `047a3018`](https://github.com/jiwangyihao/gxde-aios-v3/commit/047a30185830c71c8bbf4f1c0602e413a2f2411e)（Qt 6.10.2）。两侧均用中文、2560×1600 工作区、168 DPI。左右窗口按原像素拼接，保留原版深色蒙版、新版浅色外观和各自的自然尺寸。

**Portal · 手动打开，暂存区为空。**

![左为原版、右为新版；两侧暂存区都显示零项](images/server-compare-portal-empty.png)

**Portal · 仅一条未选中的文本。** 两侧保存后读回同一段自制文字。原版通过拖入暂存，新版通过“＋”保存；本次没有验证两种入口等价。

![原版与新版的暂存区各有一条相同文本，均未选中](images/server-compare-portal-one-text.png)

**待办 · 两条均未完成。** 两侧顺序相同：先是 Review project notes，再是 Plan tomorrow。

![原版与新版的两条待办按相同顺序排列，均未勾选](images/server-compare-todo-two-open.png)

**待办 · 只勾选第一条。** 两侧均显示第一条完成，第二条仍待办。这四组是服务器实窗对照，GXDE 原机的外观验收另列。

![原版与新版均只将 Review project notes 标为完成](images/server-compare-todo-review-done.png)

## 服务器实窗：聊天从发送到完整回复

12 月 6 日，隔离 Linux 桌面的 Qt 聊天窗通过正式 DSH 向本机 Qwen 模型提问。模型和解码器的测试上下文同设为 8192，实际请求与解码槽的输出上限都是 128。点击一次发送后，模型自然结束生成；会话历史和同一窗口都显示完整回答：“The common name for frozen water is ice.”

对照组沿用 4096 上下文，只回了“The”：适配器预留 4096 个上下文 token 后，实际输出上限只剩 1。这次调整只作用于测试配置，没有改产品默认值或验证 Windows 聊天。

**Linux 正式 Host 的认证会话（不是窗口测试）。** 使用[本机模型发现的鉴权修正](https://github.com/jiwangyihao/gxde-aios-v3/commit/a135ca5dfa416567135fe9e53fe59ae78456fa28)时，缺少测试身份不发送模型列表请求；身份不匹配收到 HTTP 401，匹配则收到 HTTP 200 并找到预期模型。另一个正式 `minimal` 会话在 8192 上下文、128 输出上限下发送一次合成问题，真实模型自然结束。会话历史和等待接口返回同一条助手消息，序号与完整的 5 个 UTF-8 字节一致。没有工具调用；测试身份已移除，Host 和解码器正常退出。

## W9-ORIGINAL-COMPARE-001：桌面风格退修

**P1 · OPEN：换装前的 v3 风格未通过。** 七张既有 GXDE 原机实拍支持四个具体问题：共享输入框与按钮保留裸 Fusion 外观；主窗横排八项文字导航；输入区主次不清，深色主体与亮白标题栏割裂；待办标题、卡片和留白未体现原版的紧凑布局。四类问题沿用这一张单，不重开材质单，不计入逐项缺陷表的分母。

| 换装前原机实拍 | 这张图能说明什么 |
|---|---|
| [聊天：浅色，材质关闭](images/lnx-004-light-off.png) | 标题栏下横排八项文字入口；输入框边线硬，连接、刷新和创建会话均是灰色斜角按钮。 |
| [聊天：浅色，材质开启](images/lnx-004-light-on-reopened.png) | 背景条纹已变柔，但导航和按钮仍是旧外观。材质效果与界面风格是两项结论。 |
| [聊天：深色，材质关闭](images/lnx-004-dark-off.png) | 深色客户区上方是亮白系统标题栏。此图不意味着要改用户系统主题或另画标题栏。 |
| [聊天：深色，材质开启后唤起](images/lnx-004-dark-on-reopened.png) | 深色输入区仍以文字操作和灰色按钮为主；白色标题栏仍然可见。条纹是测试背景。 |
| [待办：浅色空态](images/f050-todo-empty.png) | 大标题、直角输入框和大块留白占据主窗；输入和清理按钮仍是默认外观。 |
| [待办：两条事项](images/f050-todo-two-items.png) | 长文能换行，行尾“更多”没有被挡住；卡片偏大、行距偏疏。可读不等于设计对齐。 |
| [设置：社区扩展开关局部](images/lnx-002-after-separated.png) | 三个开关已与完整标签分离，只签 002 的间距；没有点击开关，也不签整套控件风格。 |

**修到哪里算通过：** W4 负责共用控件、聊天导航与输入区，W8 负责待办布局，W7 负责 Portal 同类界面。保留 F050 的新增与可读性、F054／004 的真实材质效果和 002 的间距结论。上表七图均为 **v3 换装前**，不是原版 See，也不是新版效果图。 见[8b66 候选的本机结果](#8b66-主窗原机复验)。

**6A：原版已在 GXDE 原机运行，换装后的同机对照尚未签收。** 12 月 3 日已从[原版 See 固定源码](https://github.com/GXDE-OS/gxde-ai-see/tree/f7f8afdac9c086f98daea366fc52297bb48f63c9)构建约 490 MB 的 Linux 便携包。W9 在原机实际运行了 `--show`（Portal）和 `--todo`（待办），已取得 Portal 空态和待办空态、两项的参考画面；这不是主聊天窗的对照。

**换装代码已在公开 main，整体风格仍待原机签收。** [聊天主壳](https://github.com/jiwangyihao/gxde-aios-v3/commit/97409027f1f376d269706b81ea15568cfa608ac8)、[Portal](https://github.com/jiwangyihao/gxde-aios-v3/commit/7191ae2cd71f83f91dfb32a9750c80c909bc6371)和[加入新待办的联合件](https://github.com/jiwangyihao/gxde-aios-v3/commit/99f6463db0933cbbc1cc4e6caa355ab8c4b59489)已依次合入。研发机 Openbox 下，主壳两组浅色场景的标题栏与客户区明暗仍不一致，合成材质未证实。联合件 `605e7439` 的待办在 168 DPI、175% 缩放下，浅色和深色均无系统窗框；输入草稿不写入，明确按回车才新增一条。宿主退出后不能提交，同一窗口仍可编辑草稿。这些结果不关闭原机风格单或 Portal 006。

### c4b3 主聊天窗原机复验：材质透色，深色标题栏仍是浅色

在同一台 GXDE/KWin X11 原机（2560 × 1600、168 DPI、175% 缩放）上，用 Qt 6.10.1 独立构建并运行 `c4b3df70459a`；主壳与 Portal 的产品源码对应[公开合并 `7191ae2`](https://github.com/jiwangyihao/gxde-aios-v3/commit/7191ae2cd71f83f91dfb32a9750c80c909bc6371)。这是未连接宿主的聊天窗口；没有启动宿主或模型，不是整包部署验收，也不是新待办联合件的实拍。

**材质：开启时能透出底景，关闭后测试区域不再透色。** 将窗口后的合成底景从蓝色换成红色，浅色与深色模式下，侧栏采样区都随底景变化，正文采样区也变，但幅度较小。关闭材质后，同样两个区域在红、蓝底景下逐像素相同。这验证了透色与不透明回退，没有测量模糊强度。

[![同一聊天窗口在浅色和深色模式下的材质开关对照，四块均为原像素局部](images/p1-c4b3-compare-current-material-on-off.png)](images/p1-c4b3-compare-current-material-on-off.png)

**系统标题栏：本机没有随应用切成深色。** 主窗口的系统标题栏高 40 个物理像素，浅色、深色、跟随系统三个状态均保持系统浅色；参考窗的固定采样区也未变。应用提示此环境不支持单窗配色，KWin 未声明 `_DEEPIN_CHAMELEON`。选回“跟随系统”后，客户区恢复当前系统的浅色；没有切换系统主题，不能据此签收动态跟随。

[![同一原机上方的系统标题栏：显式浅色、显式深色、跟随当前浅色系统](images/p1-c4b3-compare-current-native-frames.png)](images/p1-c4b3-compare-current-native-frames.png)

| 应用状态 | 整窗原图（链接附 UTC 采图时刻） |
| --- | --- |
| 浅色 | [材质开／蓝底](images/p1-c4b3-c4-light-material-on-blue.png "2026-12-04T05:35:13.712090+00:00 UTC") · [材质开／红底](images/p1-c4b3-c4-light-material-on-red.png "2026-12-04T05:36:49.083198+00:00 UTC") · [材质关／蓝底](images/p1-c4b3-c4-light-material-off-blue.png "2026-12-04T05:37:57.105129+00:00 UTC") |
| 深色 | [材质开／蓝底](images/p1-c4b3-c4-dark-material-on-blue.png "2026-12-04T05:38:59.209808+00:00 UTC") · [材质开／红底](images/p1-c4b3-c4-dark-material-on-red.png "2026-12-04T05:39:00.198137+00:00 UTC") · [材质关／蓝底](images/p1-c4b3-c4-dark-material-off-blue.png "2026-12-04T05:39:48.086180+00:00 UTC") · [外观设置提示](images/p1-c4b3-c4-dark-appearance-material-on.png "2026-12-04T05:37:58.474663+00:00 UTC") |
| 跟随系统 | [当前系统浅色／材质开](images/p1-c4b3-c4-follow-system-material-on-blue.png "2026-12-04T05:39:49.931246+00:00 UTC") |
| 独立参考窗（不是产品） | [蓝底](images/p1-c4b3-c4-light-material-on-blue-control.png) · [红底](images/p1-c4b3-c4-light-material-on-red-control.png) |

**仍未签收：** 前台窗口归属变化后，保护检查在第一次关闭输入之前停止了操作，关闭／重开未执行。原版程序已就绪，但还没有原版主聊天窗的同状态实拍；下方历史待办对照不替代它。完整 6A 仍开放。

### 聊天主窗上部：历史 v3 与当前 v3

每张图的上半是历史 v3 `8b66f4c130a5`，下半是当前 v3 `c4b3df70459a`，**两边都不是原版 See**。两次运行使用同一台 GXDE/KWin X11 原机、Qt 6.10.1、中文及 168 DPI（175% 缩放），均为未连接宿主的空聊天工作区。客户区均为 2065 × 1364 像素；裁片保留真实系统标题栏，不含底部输入区。

| 应用配色 | 主窗上部对照（上旧、下新） | 未裁剪整窗 |
| --- | --- | --- |
| 跟随系统（浅色） | [![跟随系统（浅色）：上为旧 v3，下为当前 v3](images/p1-v3-chat-light-upper-before-after.png)](images/p1-v3-chat-light-upper-before-after.png) | [历史 v3](images/p1-8b66-light-main.png) · [当前 v3](images/p1-c4b3-c4-follow-system-material-on-blue.png) |
| 显式深色 | [![显式深色：上为旧 v3，下为当前 v3](images/p1-v3-chat-dark-upper-before-after.png)](images/p1-v3-chat-dark-upper-before-after.png) | [历史 v3](images/p1-8b66-dark-main.png) · [当前 v3](images/p1-c4b3-c4-dark-material-on-blue.png) |

显式深色时，两版客户区都是深色，系统标题栏仍是浅色。两次拍摄的底景不保证相同；`c4b3` 材质打开时透色、关闭后不透色的结论来自上面的红蓝底景开关实验，而不是这两张拼图。历史 `8b66` 的失败结论不变。

本次只从既有实拍制作裁片。旧图标注的是原文件落盘时间，新图标注的是采图开始时间。原版程序已就绪，但缺少原版聊天窗的同状态实拍；Portal 和待办不能替代。未执行关闭／重开，不据此签收整包部署或完整 6A。

### 原版与旧候选的待办：同机实拍

左为原版 See（`f7f8afdac9c0`，Qt 6.8.2），右为换装前的 v3 候选（`94b170aeccee`，Qt 6.10.1）。同一台 GXDE/KWin X11，中文，168 DPI、175% 缩放；两边都是相同的两条未完成测试事项。图为 12 月 3 日的实拍，本次只取回并拼接，未缩放或重绘。

[![调整到近似高度后：左为原版待办，右为历史 v3 深色待办与浅色系统标题栏](images/p1-f050-f7-94b170-compare-todo-adjusted.png)](images/p1-f050-f7-94b170-compare-todo-adjusted.png)

为方便比较，观察者把原版客户区调到 560 × 523 像素；v3 客户区是 560 × 524，另有 40 像素的系统标题栏。这 1 像素是实测差值，不是验收标准。原版使用固定半透明蒙版，v3 显式选用深色，焦点未刻意对齐。

[两窗自然尺寸并排](images/p1-f050-f7-94b170-compare-todo-natural.png)：等宽 560 像素，原版客户区高 251 像素，v3 高 524 像素。单独查看原图：自然尺寸 [原版](images/p1-f050-f7-94b170-original-f7-todo-natural.png)／[v3](images/p1-f050-f7-94b170-v3-94b170-todo-dark-natural.png)；调整后 [原版](images/p1-f050-f7-94b170-original-f7-todo-adjusted.png)／[v3](images/p1-f050-f7-94b170-v3-94b170-todo-dark-adjusted.png)。

**这组图说明什么：** 旧候选的深色客户区上方仍是亮色系统标题栏，且两条事项的自然窗口比原版高。`94b170` 的这项视觉验收未通过。它不代表当前换装合版；待办业务、持久化以及新版整体风格不从这组图推断。

### 原版与旧候选的 Portal 空暂存区

左为[原版 See `f7f8afdac9c0`](images/p1-f7-portal-empty.png)，右为[旧 v3 `f0a3e3392f03`](images/lnx-006-portal-before-empty.png)。两张窗口图均来自同一台 GXDE/KWin X11 原机：中文，168 DPI、175% 缩放，暂存区为空。并排图保留原像素，没有缩放或补绘。

[![同机 Portal 空态：左为原版，右为保留浅色系统标题栏的旧 v3](images/p1-f7-f0a3-portal-empty-comparison.png)](images/p1-f7-f0a3-portal-empty-comparison.png)

原版使用固定的半透明蒙版，窗口为 734 × 322 像素，没有可见的系统标题栏。旧 v3 显式选择浅色，客户区为 840 × 480 像素，另有 40 像素高的系统标题栏。图中的 UTC 时间是文件落盘时间，不是单独测得的采图开始时间。

这组图只用于比较空态布局，配色和自然尺寸不相同。它不是 `c4b3df70459a` 的新版 Portal 实拍，没有重测投递或窗口增高出屏；006 和完整原机风格验收（6A）仍开放。

### 8b66 主窗原机复验

**本候选仍退修。** W9 在原 GXDE OS 25.5 / KWin X11、Qt 6.10.1、168 DPI 上隔离重建 `8b66f4c130a5`，配置、构建、安装均退出 0。以下是这个候选的原机图，不是原版 See，不是 W4 开发机截图。

**已看到的变化：** 正式 `--chat` 冷启后不再横排八项文字入口，侧栏与分组桌面菜单接替了导航；输入卡片有附件、粘贴图标及独立主按钮。窗口属性 `_NET_WM_NAME` 中只有一份“GXDE AIOS · 桌面工作台”，系统显示的 `<2>` 后缀不是标题重复。看到菜单项或图标不等于业务操作都已验证。

| 候选：跟随系统浅色 | 候选：显式深色 |
|---|---|
| [![浅色主窗：侧栏、桌面菜单和图标输入卡片取代八项文字横栏](images/p1-8b66-light-main.png)](images/p1-8b66-light-main.png) | [![显式深色：客户区已变深，顶部原生系统标题栏仍为亮白色](images/p1-8b66-dark-main.png)](images/p1-8b66-dark-main.png) |

**材质功能失败。** 跟随系统浅色和显式深色时都已勾选背景材质，两种配色均返回 `Invalid`，窗口回退为不透明。`xwininfo` 读到 24 位窗口，`xprop` 未发现 `_KDE_NET_WM_BLUR_BEHIND_REGION`；本版没有证据证明实际模糊。下图为浅色外观页的错误提示。

[![材质已勾选，但系统提示 Blur requires an alpha surface，未接受请求](images/p1-8b66-material-alpha-invalid.png)](images/p1-8b66-material-alpha-invalid.png)

**深色窗框不通过。** 同机显式深色后，客户区和控件已变深，40 像素高的原生标题栏仍为亮白。材质和窗框各自复验；不改用户系统主题，也不画一层假标题栏。

两项均沿用 `W9-ORIGINAL-COMPARE-001`（P1 / OPEN）。`a52339852aba` 的 001 中文标题和 `d4befd4ad9bc` 的 004 材质通过仍限各自版本，不重开，也不代签本版。原版 Portal 和待办参考已经实拍；此处 `8b66` 的旧图不是与修后主聊天窗同状态的对照，整体风格未获 6A 签收。另见[本版已验证的键盘移焦与材质关闭回退](#8b66-离线主窗键盘与不透明回退)，不含窗口关闭生命周期。

## 三端进度

| 真实测试平台 | 构建 | 运行与视觉 |
| --- | --- | --- |
| GXDE OS 25.5 · x86_64 · Deepin/KWin X11 | 桌面主程序和插件已构建 | 旧版中文标题、扩展开关间距、两页文案和材质各按限定范围通过。`8b66f4c130a5` 的材质与深色窗框失败；005 页签截断待复验。`f0a3e3392f03` 的传送门成功接收 PNG，增高后底部出屏（006）。 |
| Windows 11 · x64 · build 26340 | 正式桌面 `65247cf2`，Qt 6.10.2 x64。 | 普通用户下正式模型发现返回 200，取得 1 个模型。Chat 界面提交一次，原会话显示完整的 47 字节回复，并与 Host 两次读回一致。同一安装件的三入口均映射到原主进程，转发进程各退出 0。选择自有主托盘的 Quit GXDE AIOS 后，原进程也自然退出 0。[逐窗结果](#windows-11-x64三个原生窗口) |
| macOS 27.2.1 · arm64 · Qt 6.10.3 | 受管启动器修复原来的退出 134。正式应用 `36d38115` 配合 SDK 修订 `05763088` 在原机运行。 | Chat 的窗口内容可读，两次标准 Cmd-Q 均自然退出 0。前台点按待验证。[Mac 首窗与观测范围](#macos-原生首窗) |

### macOS 原生首窗

在 MacBook Air 上重新编译并实际加载 GXTK7/Bernese。软件渲染的圆角遮罩原来使 9,216 个测试色块像素全部不可见；修复后半径 12 和半径 0 的对照都能读出全部像素。正式 Chat 的独窗口截图和仅取目标窗口的显示器截图均可读，两次针对该应用按标准 Cmd-Q 都退出 0。WindowServer 的仅上屏列表没有该窗，三个屏幕点都未命中应用，前台交互仍待验证。[受测修订](https://github.com/jiwangyihao/gxde-aios-v3/commit/05763088bc6be782cf68b087b8e5757422109bd1)

[![MacBook Air 的正式 Chat 窗口，侧栏、输入区和连接按钮可读](images/macos-arm64-chat-first-content.png)](images/macos-arm64-chat-first-content.png)

实拍保留原有 2360×1560 尺寸和全部 RGBA 像素。公开 PNG 已去除设备元数据。

## 按功能点逐项实机验收展示

### Windows SH-02

**聊天窗铺满工作区，再还原到原尺寸。** 2026-12-07，在 Windows 11 x64 build 26340、Qt 6.10.2、175% 缩放（168 DPI）下，实际运行[安装版 `65247cf2`](https://github.com/jiwangyihao/gxde-aios-v3/commit/65247cf2060a656110916878e36116abe160f853)。两次点击标题栏的尺寸按钮，同一窗口从 2065 × 1365 铺满 2560 × 1516 的工作区，再精确还原到 2065 × 1365。两次操作之间未调系统缩放。Win32 三次都报告普通窗口状态（`IsZoomed=false`、`showCmd=1`）。

| 铺满工作区，2560 × 1516 | 还原后按一次 Tab，2065 × 1365 |
| --- | --- |
| [![同一聊天窗口铺满可用工作区](images/windows-sh02-workarea-fill.png)](images/windows-sh02-workarea-fill.png) | [![尺寸还原后，左侧搜索框通过一次 Tab 获焦](images/windows-sh02-restored-search.png)](images/windows-sh02-restored-search.png) |

还原时焦点还不在搜索框；按一次 Tab 后，UI Automation 确认获焦。搜索框的 448 × 42 像素全部位于客户区，中心及四角内侧均命中同一控件。两图为 Windows `PrintWindow` 对应用自身客户区的原始采集；保留原图外缘和标题痕迹，不据此判断整桌面合成效果。本项未操作托盘。

### Windows 11 x64：三个原生窗口

2026-12-05 · Windows 11 x64 build 26340，Qt 6.10.2 Release。[受测源码 `4c98eebd`](https://github.com/jiwangyihao/gxde-aios-v3/commit/4c98eebd3e55aab501d97af3f4986b086fb93bcc) · [打包接线 `912f3640`](https://github.com/jiwangyihao/gxde-aios-v3/commit/912f36401b50937b8692334268b5809fd8771f3d)。目标机部署文件 1454/1454 匹配；每个窗口均从该目录加载 Qt、GXTK7 与 Bernese。下列是各自窗口内容的脱敏预览。

**Chat · 主窗。** 显示未连接状态和输入区，响应窗口检查，缩放后恢复原尺寸。下图从同一次原机采图重新导出，向左多保留 24 像素，以完整显示侧栏字首；应用布局未改。

![Windows 原生 Chat 主窗：搜索框、会话和桌面工具的左侧字首完整可见](images/windows-x64-chat.png)

**20B 同机复验：问题在截图裁框，不在窗口布局。** 在 Windows 11 的新窗口上实测为 168 DPI（175%），完整客户区为 2065×1365 物理像素。旧裁框从 x=80 起，让“搜”贴边，切掉“会”和“桌”各 11 列像素。改从 x=56 起，三个字首距左缘分别为 24、13、13 像素，均完整。上图保留同一次 20A 采图的重导版本；168 DPI 是本次 20B 新窗口的读数。

**Portal · 暂存区。** 显示暂存区、内容工厂和底栏，缩放与恢复通过。灰块完整遮盖所列桌面窗口的标题、图标和路径。

![Windows 原生 Portal 窗口内容，窗口列表已不透明遮盖](images/windows-x64-portal-redacted.png)

**Todo · 待办。** 显示待办输入区及未连接提示，缩放与恢复通过。

![Windows 原生 Todo 窗口内容](images/windows-x64-todo.png)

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

旧版待办的两项新增能够冷读，但对 B 的一次 UIA Toggle 未持久化，两项冷开后都未完成、修订均为 1。上述修复版使用全新资料，未改写[旧版原机记录](https://github.com/jiwangyihao/gxde-aios-v3/blob/0fe1b1f3a027e4924f54ed897e725d4bca977237/docs/real-device-qa/PROGRESS.md#windows-11-x64三个原生窗口)。

**12 月 9 日 · 主托盘退出通过。** 在正式桌面 `65247cf2` 的三入口分别唤回同一主进程后，从它注册的托盘图标点选 Quit GXDE AIOS，进程句柄和独立监督器均返回 0。此前仅完成图标查找的两次记录如下。

**历史检查。** 第一次用全新资料打开聊天工作台，找到了属于该进程的唯一可见托盘图标，但 Windows UI 自动化没有从图标读到预期提示，因此没有打开菜单。

第二次使用同一版桌面，普通用户下的启动校验通过。测试程序准备移动指针时，未能同时确认起点在图标外且命中本次工作台，于是停在悬停之前。没有观察到这次悬停产生的提示，没有请求菜单或点击“退出 GXDE AIOS”。进程由测试程序收尾，没有产品自然退出码；全局退出仍待验证。

此前 Portal 和待办的窗口关闭测试只向业务窗口发送了关闭消息，没有操作主托盘。外置 Host 的正常关闭与桌面是否全局退出分开记录。

**20B：先修 Portal。** [`92bd3f98`](https://github.com/jiwangyihao/gxde-aios-v3/commit/92bd3f98a90ea0ba38b13b653a41a2b3eb8fa5b0) 修正了对只读目录句柄的同步，保留文件同步和原子替换。Linux 四个测试文件通过（31/31）。该版在 Windows 原机打包成功，包内 Portal 入口和存储模块与输入一致。

随后，[`c0b508ff` 驱动](https://github.com/jiwangyihao/gxde-aios-v3/commit/c0b508ff88661da712151fa97d8d6d6de17ce211)在首代 `native-service-writes` 阶段退出 1，未记录具体操作或错误类别。Host 按请求关闭，子进程自然退出，第二代未启动。旧 r5 的 `operation-not-permitted` 不是这次的错误记录。本轮未运行模块加载观察器或 Qt，也未执行窗口保存、冷开读回。

**20C：再修待办，正式 Host 两代冷读通过。** 在前一版上，首次新增待办报错；关闭 Host 后，状态文件内只有第一条待办，修订 1、未勾选。没有重发这次新增。[`49aed6c3`](https://github.com/jiwangyihao/gxde-aios-v3/commit/49aed6c31e8d54c8b2311ba2d783a75b1dd188e1) 在 Windows 跳过文件替换后的只读目录同步，仍在替换前写入、同步并关闭文件。具体是哪次系统调用使旧作业报错，没有记录。

修复版在 Windows 上完成版本检查、安装、打包和生命周期检查，四步均退出 0。两代 Host 都按请求关闭、自然退出 0。经鉴权冷读，Portal 一条记录的 ID、修订和正文一致；两条待办的 ID、顺序、归属及排序修订一致，仍是一条已完成、一条未完成。新旧运行清单摘要相同，因此另以实际待办模块区分版本。此次通过的是服务层，三个窗口的结果见上表。


### 传送门：首张 PNG 已入栈

在原 GXDE 设备上，将自有 Qt 测试窗口的 PNG 拖入正式 `--portal`。暂存区由 0/200 变为 1/200，新增条目标为图片；590 字节的暂存文件与源 PNG 的 SHA-256 一致。首次被遮挡后释放时没有新增条目，未算成功。此结果只覆盖这个拖源的 PNG，不代签默认文件管理器、BIN、文本或原版风格。图与同次的窗口越界结果见[006 原机实拍](#w9-lnx-006传送门首图入栈后出屏)。

### 8b66 离线主窗：键盘与不透明回退

原 GXDE OS 25.5 / KWin X11，Qt 6.10.1、168 DPI。使用 `8b66f4c130a5` 的同一原机程序，未连接宿主或模型，未改系统主题。冷启只显示一份应用标题。桌面菜单有八个可见动作，实际用分步按键进入的是设置、外观和关于；不据此签八条业务。未到达目标页的连发按键不算通过。

**草稿焦点。** 在专用测试草稿里按 Tab，焦点先离开编辑区到附件，再到粘贴。两张图里的蓝色焦点框是观察依据。没有打开文件选择器、读取剪贴板或发送消息；测试后已清空草稿。

| 第一次 Tab：附件 | 再按 Tab：粘贴 |
|---|---|
| [![测试草稿仍在，附件图标有焦点框，未打开选择器](images/p1-8b66-attachment-tab-focus.png)](images/p1-8b66-attachment-tab-focus.png) | [![焦点移到粘贴图标，未读取剪贴板](images/p1-8b66-paste-tab-focus.png)](images/p1-8b66-paste-tab-focus.png) |

**只在材质关闭时，不透明回退通过。** 浅、深客户区配色均已实际切换。W9 更换受控背景后，比较侧栏和正文的两个空白区域：浅色比较两种纯色，深色比较条纹与纯色，两处像素在各自比较中都不变。下图显示关闭状态；像素结论来自背景切换记录，不是从单张对话框截图推断。

| 深色：关闭材质 | 浅色：关闭材质 |
|---|---|
| [![深色外观中材质未勾选，提示已关闭系统背景材质](images/p1-8b66-dark-material-off-dialog.png)](images/p1-8b66-dark-material-off-dialog.png) | [![浅色外观中材质未勾选，提示已关闭系统背景材质](images/p1-8b66-light-material-off-dialog.png)](images/p1-8b66-light-material-off-dialog.png) |

本轮 GUI 标准错误输出为空，指定的 `buttonText` 和 `brightText` 绑定循环均为 0。**开启材质仍失败，深色原生标题栏仍不协调**，见[同版的原机失败记录](#8b66-主窗原机复验)。本条不签窗口关闭生命周期、整项功能、其他平台或固定原版 6A。


### F050 · 本机个人待办：用回车新增（首次通过，无关联缺陷）

| 实测日期 | 平台与条件 | 受测源码 |
| --- | --- | --- |
| 2026-12-03 | GXDE OS 25.5，KWin X11，Qt 6.10.1，简体中文，2560 × 1600、168 DPI | [`0a62f460a9f8`](https://github.com/jiwangyihao/gxde-aios-v3/commit/0a62f460a9f80b7d0cbb3922f496ed9906f3cd9f) |

**功能：本子项通过。** 通过 `--todo` 打开空列表，在输入框输入一条短事项并按回车，再用同样方式新增一条长事项。两条都出现在列表里，计数从空态更新为 2。

**视觉：本例通过。** 长事项在行内换行，短事项可读，两行的“更多”按钮均未被文字遮挡。下图是同一次实测的两个操作阶段，不是修复前后，也不是新版布局预览。

| 新增前：空列表 | 两次回车后：列表与计数 |
| --- | --- |
| [![F050：完整待办窗口，输入框为空，列表中没有事项](images/f050-todo-empty.png)](images/f050-todo-empty.png) | [![F050：窗口显示还有 2 项待办，长文本换行，两行的更多按钮均可见](images/f050-todo-two-items.png)](images/f050-todo-two-items.png) |

这次没有操作勾选、编辑、删除或排序，也没有重启或连接第二个客户端。截图里能看到控件，不代表相应功能已经验证；此条不核销整个 F050，也不证明与原版风格一致。

### F001 / F055 · 聊天主窗冷启与中文原生标题（缺陷复验）

2026-12-03，GXDE OS 25.5 / KWin X11，修复版 `a52339852aba`。**功能：** `--chat` 在未连接状态实际开窗，未发送消息。**视觉：** 中文原生标题只显示一次，系统装饰和按钮保留。[查看 W9-LNX-001 的同机前后实拍](#w9-lnx-001修复前后实拍)。仅此标题子项通过，不代表聊天整条链路或 Wayland 已验收。

### F054 · 聊天窗口背景材质：浅色、深色与重开（缺陷复验）

2026-12-03，原 GXDE OS 25.5 / KWin X11，Qt 6.10.1，简体中文，2560 × 1600、168 DPI；修复版 `d4befd4ad9bc`。使用应用内配色和材质开关，未修改系统主题或合成器。

**功能：本机场景通过。** 浅色、深色均实际关闭并重新开启材质。开启时系统接受请求；关闭时提示已关闭，窗口的 KDE 模糊区域随之移除。用系统标题栏关窗后，窗口隐藏、原进程仍在；同配置再次运行 `--chat` 可唤起新窗口。两种配色均如此。这不是进程正常退出或冷重启。

**视觉：本机场景通过。** 开启时，窗口后的条纹透出且边缘变柔；关闭后，侧栏和正文均不再随背景变化。四图均为同版整窗，开启列拍于有效唤起后；它们不是四个独立缺陷。

| 应用配色 | 材质开启、关窗后唤起 | 材质关闭 |
| --- | --- | --- |
| 浅色 | [![浅色开启后，侧栏和正文透出平滑的背景条纹](images/lnx-004-light-on-reopened.png)](images/lnx-004-light-on-reopened.png) | [![浅色关闭后，侧栏和正文恢复不透明](images/lnx-004-light-off.png)](images/lnx-004-light-off.png) |
| 深色 | [![深色开启并唤起窗口后，背景条纹经过平滑](images/lnx-004-dark-on-reopened.png)](images/lnx-004-dark-on-reopened.png) | [![深色关闭后，原条纹不再透出](images/lnx-004-dark-off.png)](images/lnx-004-dark-off.png) |

[查看 W9-LNX-004 修前与修后的真实提示](#w9-lnx-004背景材质修复前后)。本候选未叠加中文标题修复，图中标题不属于本项。仅验证上述材质子项，不核销 F054、F055 或 N01 整项；不外推至 Wayland、其他合成器、Windows、macOS、聊天或原版风格一致性。

### N05 · 社区扩展列表：开关与名称分开（缺陷复验）

2026-12-03，原 GXDE OS 25.5 / KWin X11、Qt 6.10.1、简体中文、2560 × 1600、168 DPI。受测源码 `eb8d1e91f990`，桌面和插件同版。正式 `--chat` 连接隔离的本机 DSH 0.2.2-rc.1，进入工作台设置 → 社区扩展。

**功能：仅签连接和列表显示。局部视觉：标签重叠已修复。** Session cost、Desktop safety、Workspace 的完整名称都在轨道右侧，原未选中状态可辨；Web extensions 是同屏对照。没有点开关，不签插件启停、远控、配对、模型、中文化或 GXTK／原版整体风格。[修前与修后实拍](#w9-lnx-002开关与标签修复前后)。

### 设置页 · 远程设备与社区扩展的中文及英文回退

2026-12-03，GXDE OS 25.5 / KWin X11、Qt 6.10.1、168 DPI。`564556cdface` 用独立的 `zh_CN` 和 `fr_CA` 资料分别启动正式 `--chat`，接入同版隔离回环宿主后进入两页设置。**003 通过，限实际显示的文案。** 中文标题、按钮、说明和三个第一方名称正确；`fr_CA` 下目标应用文案回退英文，包 ID 和 `ok` 保持原样。[双语实拍](#w9-lnx-003设置页双语实拍)。未操作配对、远控或插件启停。

**其他平台：** Windows 三窗的原生运行结果见[本页实拍](#windows-11-x64三个原生窗口)；macOS 仍只有构建记录。

## 缺陷修复与复验

下列 SHA 标识实际测试版或待测候选，不表示候选已成为默认发行版。

| 缺陷单 | 问题 | 修复 / 候选 SHA | 当前状态与复验结论 |
| --- | --- | --- | --- |
| W9-LNX-001 | 中文聊天主窗的原生标题重复 | `a52339852aba` | **通过，仅中文标题。** 同机冷启动后只显示一份标题，原生装饰和按钮仍在。未测试英文或聊天发送。 |
| W9-LNX-002 | 社区扩展列表的开关遮住标签 | `eb8d1e91f990` | **通过，限原机布局。** 三个未选中开关与各自完整标签均可辨，Web extensions 用作对照。未切换状态，不签插件启停或整体风格。[同机前后实拍](#w9-lnx-002开关与标签修复前后)。 |
| W9-LNX-003 | 远程设备和社区扩展页仍显示英文 | `564556cdface` | **通过，仅两页目标文案和回退。** `zh_CN` 标题、按钮、说明及三个第一方名称中文化，`fr_CA` 正文回退英文。[双语实拍](#w9-lnx-003设置页双语实拍)。 |
| W9-LNX-004 | 系统背景材质请求被拒，窗口保持不透明 | `d4befd4ad9bc` | **通过，限原 GXDE / KWin X11。** 浅、深色均可实际开关材质，关闭不透明，开启可见条纹被平滑；系统标题栏关闭后可唤起。未证明进程退出或冷启动恢复。[修复前后实拍](#w9-lnx-004背景材质修复前后)。 |
| W9-LNX-005 | `fr_CA` 社区扩展页签截断，页面仍可进入 | 原 `564556cdface`；候选 `49afe8173bac` | **P2 / OPEN，修正版待原机复验。** [失败截图及复验条件](#w9-lnx-005页签名称截断)。 |
| W9-LNX-006 | 传送门收下首图后增高，底栏超出屏幕 | 受测 `f0a3e3392f03` | **P1 / OPEN。** PNG 入栈通过，窗口布局失败；[原机实拍及复验条件](#w9-lnx-006传送门首图入栈后出屏)。 |
| W9-WIN-001 | MSVC 编译 QML 单例注册时出现 C3246 | `a956a26ca0ca` | **通过，仅桌面构建。** 原注册单元已编译且未再报 C3246。首次构建的监督器超时，未取得原生退出码；随后同目录续编退出 0，生成新 EXE。未启动 GUI。 |

## W9-LNX-001：修复前后实拍

同一台 GXDE 设备、中文、Qt 6.10.1、2560 × 1600、168 DPI。两张图均为冷启动后未连接聊天主窗的**原生标题栏局部**，保留完整标题、应用图标和系统按钮。点击图片可查看原始尺寸（2065 × 40）。

| 修复前 · `0a62f460a9f8` | 修复后 · `a52339852aba` |
| --- | --- |
| [![修复前，标题栏重复显示桌面工作台](images/lnx-001-before.png)](images/lnx-001-before.png) | [![修复后，只有一份中文标题，原生窗口按钮保留](images/lnx-001-after.png)](images/lnx-001-after.png) |
| GXDE AIOS · 桌面工作台 — GXDE AIOS 桌面工作台 | GXDE AIOS · 桌面工作台 |

修后原生窗口标题属性的读回与实拍一致。截图不含聊天正文、桌面通知或其他窗口。

## W9-LNX-004：背景材质修复前后

同一台 GXDE 设备，均已勾选“使用系统背景材质”。下图裁出“聊天外观”的选项与提示，分别来自原缺陷版 `0a62f460a9f8` 和本次复验版 `d4befd4ad9bc`。

| 修复前：系统拒绝请求 | 修复后：系统接受请求 |
| --- | --- |
| [![修复前：提示 Invalid，创建窗口前未取得带透明通道的表面](images/lnx-004-before-alpha-invalid.png)](images/lnx-004-before-alpha-invalid.png) | [![修复后：系统已接受背景材质请求，实际模糊效果由合成器决定](images/lnx-004-after-accepted.png)](images/lnx-004-after-accepted.png) |

提示被接受不等于画面真的模糊。实机还用了条纹和两种纯色交叉检查：原条纹红通道跨度为 208，开启后侧栏为 10、正文为 4；关闭后两个区域在三种背景上分别保持相同颜色。这是本机实测，不是性能指标。[浅色与深色的四张整窗实拍](#f054--聊天窗口背景材质浅色深色与重开缺陷复验)展示了开关差异。未确认背景的首张图和误操作销毁窗口的尝试均不计入复验。

## W9-LNX-002：开关与标签修复前后

同机、同一处设置页，两张图均从各自真实窗口取相同区域（1250 × 660），无缩放、重绘或拼接。前三行用于看重叠，最后一行是 Web extensions 对照；这是局部修复，不是 P1 换装后的原版并排图。

| 修复前 · `0a62f460a9f8` | 修复后 · `eb8d1e91f990` |
| --- | --- |
| [![原来的三个开关轨道压在各自的文字标签上](images/lnx-002-before-overlap.png)](images/lnx-002-before-overlap.png) | [![三个未选中开关与对应的完整名称分开](images/lnx-002-after-separated.png)](images/lnx-002-after-separated.png) |

## W9-LNX-003：设置页双语实拍

两列是同版、同机、不同进程语言的实拍，不是修复前后对照。未切换系统语言；远程页头裁去了主机标识。

| 实际画面 | `zh_CN` | `fr_CA` |
|---|---|---|
| 远程页头 | [![远程访问、刷新及状态说明为中文](images/lnx-003-zh-cn-remote-header.png)](images/lnx-003-zh-cn-remote-header.png) | [![Remote access、Refresh 及状态说明回退英文](images/lnx-003-fr-ca-remote-header.png)](images/lnx-003-fr-ca-remote-header.png) |
| 远程页下部 | [![配对手机和会话决策的中文说明](images/lnx-003-zh-cn-remote-bottom.png)](images/lnx-003-zh-cn-remote-bottom.png) | [![Pair a phone 和会话决策的英文说明](images/lnx-003-fr-ca-remote-bottom.png)](images/lnx-003-fr-ca-remote-bottom.png) |
| 社区扩展 | [![会话费用、桌面安全、工作区为中文，包 ID 不变](images/lnx-003-zh-cn-community-page.png)](images/lnx-003-zh-cn-community-page.png) | [![Session cost、Desktop safety、Workspace 为英文，包 ID 不变](images/lnx-003-fr-ca-community-page.png)](images/lnx-003-fr-ca-community-page.png) |

`fr_CA` 窗口的 Qt 关闭按钮是 `Fermer`，另两个非目标页签仍为中文。这不是整窗英文通过。该候选未叠加 002 的开关间距修复，不重开 002。

**字面值和百分号占位符另验。** `pageDataRemainsLiteral`、`remoteLabelsPreservePlaceholders` 在原机工具链的 offscreen QtTest／私有 D-Bus 环境中通过：6 项（含初始化与清理），0 失败、0 跳过，854 ms。它验证受控输入，不是远端设备连接、配对或授权的实拍。

## W9-LNX-005：页签名称截断

**P2 / OPEN。** 同一版 `564556cdface` 在原机 `fr_CA`、168 DPI、客户区 2065 × 1364 下把 `Community extensions` 显示为 `Community exten…`。仍能切到该页，正文正常回退英文：问题在页签宽度，不是宿主连接失败或 003 翻译回归。

[![失败版原机的设置栏局部：Community extensions 被截短，相邻页签仍可见。](images/lnx-005-fr-ca-tab-elided.png)](images/lnx-005-fr-ca-tab-elided.png)

这是失败版原图的 1260 × 120 局部，无缩放、重绘或拼接。研发机 Qt 6.10.2 的修正候选 `49afe8173bac` 已交 W9 独立排队；须在原 GXDE/KWin、Qt 6.10.1 及相同语言、DPI、客户区下看全标题并验证能切页，才可关单。整体风格仍按 W9-ORIGINAL-COMPARE-001 单独验收。

**F136 · 2026-12-07，独立 Linux 窗口复验通过；GXDE 原机 005 仍开放。** [桌面 `297dea97`](https://github.com/jiwangyihao/gxde-aios-v3/commit/297dea975d65c2ae29f11ed5dd4b3c63ddbea083) 在 `fr_CA.UTF-8` 下回退到英文。新版把设置导航放在左侧，`Community extensions` 完整显示为两行。实际进入扩展页后，Tab 将焦点移到刷新按钮，未执行刷新；Shift+Tab 返回导航，Esc 回到桌面菜单。

| 选中社区扩展，标题完整 | Tab 进入页面，刷新按钮获得焦点 |
| --- | --- |
| [![隔离 Linux 设置窗，左侧完整显示两行 Community extensions](images/server-f136-settings-fr-ca-selected.png)](images/server-f136-settings-fr-ca-selected.png) | [![同一设置窗，Refresh extensions 按钮带键盘焦点](images/server-f136-settings-fr-ca-focus.png)](images/server-f136-settings-fr-ca-focus.png) |

两图均为原始应用窗，1645 × 1225。环境为 Xvfb/Openbox、Qt 6.8.2、缩放 1.75；虚拟显示报告 96 DPI。窗口驱动和桌面均退出 0。这不是旧缺陷所在的 GXDE/KWin 168 DPI 实机，也没有同状态的原版 f7 设置窗图。

这次检查还发现引擎连接页有两句中文没有随界面回退到英文。[后继修复 `d7ea3cb8`](https://github.com/jiwangyihao/gxde-aios-v3/commit/d7ea3cb8974a649821f78202bf0b961ffa189d37) 在新的 `fr_CA.UTF-8` 隔离资料中验证：连接状态与后台审批通知说明在同一窗口完整显示英文。未触发通知或审批；这是独立的文案修复，不改变 005 原机状态。

## W9-LNX-006：传送门首图入栈后出屏

**P1 / OPEN，尚无原机修复结论。** GXDE OS 25.5、KWin X11、Qt 6.10.1、中文、显式浅色、168 DPI，物理屏幕 2560 × 1600。换装候选 `f0a3e3392f03` 的正式 `--portal` 在自然空态打开，未手动移动或缩放。接收首张 PNG 后，客户区从 840 × 480 增至 840 × 728；窗口框底从 y=1524 变为 y=1773。内容工厂下部和底栏无法完整看见，框底超出物理屏幕 173 像素。

| 投递前：完整空窗 | 入栈后：同一屏幕区域，不是整窗 |
| --- | --- |
| [![传送门空态：0/200，底栏完整可见](images/lnx-006-portal-before-empty.png)](images/lnx-006-portal-before-empty.png) | [![传送门首张 PNG 已入栈：1/200，只展示原区域实际可见部分](images/lnx-006-portal-after-image-visible-region.png)](images/lnx-006-portal-after-image-visible-region.png) |

两张导出均为 840 × 520，未缩放或补画；173 像素来自原机窗口几何，不是从裁图估算。复验须从自然空态再投首张图片，不靠手动移窗，检查整框和底部操作在目标屏上可达。自动浮层的底边修复不是这条手动入口的复验。

每批实机验收按实际操作逐项更新：无缺陷首次通过的子项记录在功能区，发生并修复的缺陷保留同机前后对照。同一实拍只支撑注明的操作和平台；仅构建不配界面示意图。
