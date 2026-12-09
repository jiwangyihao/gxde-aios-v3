# GXDE OS 原生界面：逐页同状态取景与判读

**逐页已有认可；整组正式签收仍为 0/4。** 本轮按两组先行送审：第 1 组是首页、主聊天和菜单；第 2 组是设置与待办。功能实机 57/144 项另计，不因外观评审增减。

| 页面 | 原版对照状态 | 修后目检 |
| --- | --- | --- |
| 首页与主聊天 | 01 顶栏、侧栏与主卡交界；03 同文案的表格和思考块。 | `81409ecf` 浅色首页已逐图认可，白三角和 ☰ 灰块消失。深色首页／菜单和 03 折展实拍均已补交，第 1 组等正式签收。 |
| 传送门、内容工厂与弹窗 | 同一张 PNG 的空窗、拖入、移出三态；音频详情只与原版同类结果窗比风格。 | 三态自然尺寸一致。展开态新增动作挤占了原版常用动作的位置，文件名也更早省略；父窗与独立结果窗分开取景。 |
| 设置与待办 | 015、019，「引擎连接」「连接代理」及 004 空待办。 | 前四页的布局和汉化、首尾两节及 004 已目检认可；019 修后原机图已补。第 2 组材料齐套，等待正式签收。 |
| 标题菜单与浅深主题（随第 1 组送审） | 同一实景照片下的普通、悬停、勾选和外观子菜单。 | `81409ecf` 浅色三态已目检通过；同一安装件的深色八帧已过品红和 4× 接缝检查，用于整组目检。 |

**01 首页：首审后的四处改动。** 在同尺寸的浅色空首页，顶栏和侧栏的采样颜色与透明度已相同，主画布保持纯白。输入提示变浅；「＋」右侧的选择器显示真实宿主默认值「工作区内修改」，而不是写死「全部自动允许」。打开和取消没有写入，明确确认「只读」后才写入一次，没有发消息或创建会话。未知进度显示「—%」。左上换成浅蓝圆润的自有对话图标，另拍了自选背景整窗；没有随包分发原版人物图。

**本轮退回原因与重拍条件。** 在 `67a1faf1` 的 900×620 原机 RGBA 图中，x=268–273、y=61–67 的内部接缝区域存在 alpha=0 的像素。顶栏和侧栏少数采样点同色不能排除此缺陷。主窗应统一绘制基础色及用户壁纸，其余表面在上层绘制，主卡在圆角处正确裁切。下一版在同一张真实高反差彩色摄影壁纸上取浅／深两套首页和菜单原窗，每张附 T 型交界的 4× 原位放大和整个窗口内部的零透明像素断言。只排除真正的外阴影和外圆角；不以灰棋盘或预合成截图代替原生 alpha。

**对所有后续原机 RGBA 图的自动拦截。** 新截图必须同时交未经合成的原始 RGBA 和亮品红（`#FF00FF`）衬底诊断图。按独立于图像的窗口几何确定内框，在**原始 alpha 通道**中数内框 `alpha == 0` 的像素：必须为 0。哪怕一个像素漏到品红底，脚本也须返回失败，不得送审。缺少原始 alpha 或可信内框同样不准送审。不从截图可见颜色或非零 alpha 反推内框；允许排真正的窗外阴影和外圆角，不排应用内的卡片接缝。品红衬底不能代替真实壁纸，图片自身不透明的品红也不是漏洞。01/05 仍须为每帧附真实彩色摄影壁纸、4× 接缝裁图和扫描结果。

**设置的四张原机图已逐页目检。** `67479b16` 的桌面集成、远程设备、社区扩展、模型请求四页均显示一级导航、原生分组标题和中文文案，「远程设备」不再折行。首次取景在等设置窗关闭时超时，保留为失败。随后同版重拍，四帧各扫描 537,552 个内框像素，均无全透明点；按 Esc 后原设置窗不再可见，原主窗自行恢复焦点。

同版另一次键盘操作未能关闭：从末项用 Ctrl+Tab 到首项，再用 Ctrl+Shift+Tab 回末项，Tab 进入「直接连接」、Shift+Tab 返回导航后按 Esc，七秒后设置窗仍在前台。首尾页的外观获认可，不把这条键序改记为成功。

019 的中间复选框已在真机对齐。相同的深色 1× 面板上，从三只方框的**可见轮廓**量得：`67479b16` 分别为 220、224、220 像素；`0876144e` 均为 220 像素。未勾选、已勾选、禁用三态保留。与已认可的设置首尾和 [004 空待办](PROGRESS.md#设置与空待办已目检的页面)一起提交整组签收，不公开含设备标识的设置原图。

**KWin 与无合成器分开验。** [首页与菜单的 GXDE OS 实拍](PROGRESS.md#gxde-os-首页与标题菜单实景壁纸下复拍)中，两种主题的窗内均无透明洞。相同版本 `93e0e3a5` 在无合成器、175% 缩放的软件绘制下仍有两个全透明点。后继 `5c3a2005` 只修输入光标：在相同几何和掩膜下，光标明暗两帧的 1,707,300 个内部像素均不再透底。后者是定向隔离复验，不冒充整机结果。

**03 主聊天已在联合版实拍。** `81409ecf`、900×620、浅色无壁纸，用原版同内容分别收起和展开「思考内容」。旧候选约 147 像素宽的表格现在为 527 像素，所在阅读列宽 530 像素；原版约 588 像素，不称像素相同。展开时显示浅色圆角思考块，两种状态的表格宽度不变。两帧各扫描 475,888 个内部像素，均零洞，T 缝裁区完全不透明。

**逐页放行，不按截图张数放行。** 每个大页需要能回到原图的「原版 vs 修后 GXDE OS 实拍」：标出受测提交、安装件、状态、主题、逻辑尺寸、倍率和仍有的差异。参考图来自不同平台或缩放就如实标明。没有匹配的修后图、缺原件或尚未经逐页面检确认，均不放行；原版无同名页面的只比可对应的样式，不报像素一致。

以下保留历史取景方法。原版 `gxde-ai-see` 的私有参考库已有 61 张可用原图，另有用户提供的 5 张设计基准；这不等于已有当前安装件的同状态原机图。[历史公开图片及版本](GXDE-VISUAL-IMAGES.md) · [功能实测记录](PROGRESS.md)。正版 [GXTK7](https://github.com/GXDE-OS/GXTK7/tree/c69c9a0e4ac39a3521f990e241ef0cd4adf71623)、[Bernese](https://github.com/GXDE-OS/gxde-bernese/tree/dd60c1188281a88333e26158e75cb26ce12d376a) 的实际加载仍需按安装件核对。

## 先做三组可复核的比较

|对象|可以怎么比|不能怎么比|
|---|---|---|
|手动 Portal，0 项|[原版单张](images/p1-f7-portal-empty.png)：中文、GXDE/KWin X11、168 DPI、175% 缩放，734×322 物理像素，半透明蒙版、无可见系统标题栏。当前件同样手动打开，空暂存、未选中、指针移开，保留整窗边界。|[旧 v3 对照](images/p1-f7-f0a3-portal-empty-comparison.png)是 `f0a3e3392f03` 的浅色窗口，不是本次修后件；有内容、自动悬浮、拖动经过都是别的状态。单个静帧不能证明模糊或拖放成功。|
|待办，原版同一组两条均未完成|[自然开窗](images/p1-f050-f7-94b170-original-f7-todo-natural.png)与[调整尺寸后](images/p1-f050-f7-94b170-original-f7-todo-adjusted.png)分开。自然客户区 560×251；手调后 560×523。相同内容、顺序、勾选、字号与缩放；另拍候选的自然尺寸和匹配尺寸。不要从截断文字猜全名。|[历史并排](images/p1-f050-f7-94b170-compare-todo-adjusted.png)右侧是 `94b170aeccee`，客户区 560×524，另有 40 像素系统标题栏。原版是固定蒙版、旧 v3 为显式深色，焦点未配平；不能验等色、键盘或当前版本。服务器 Plan/Review 用的是另一组文字。|
|聊天：需要补原机参照|原版确有聊天：[App::showChatWindow][原入口] 建 `WebChatWindow`，[GX 主壳、标题菜单和 WebEngineView][原聊天壳]承载[网页会话区][原聊天区]。须补同机的原版与候选各自真实画面，空会话本身与“连接失败”分开。|[历史 v3 上部对照](images/p1-v3-chat-dark-upper-before-after.png)两边都是 v3，裁片没有输入区；`8b66`、`c4b3` 的系统窗框问题按原版号保留，不能称为 See 聊天对照或本批新缺陷。|

### 原版的三把量尺

下列是 f7 源码里的布局值，不是从位图反推的尺寸，也不是要求 v3 照抄的验收阈值。先对齐字号、缩放和窗口状态，再判断差异。

| 表面 | 固定源码里的量尺 | 画面上看什么 |
|---|---|---|
| 聊天窗 | [原版主窗定义](https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/qml/ChatMainWindow.qml#L10-L24)指定 `GX.GXMainWindow`、初始 1000×700、最小 760×520，并配置自己的标题区。 | 原机取景同时保留标题区、边框和客户区。没有同状态原版 Chat 图时，不能凭主窗类型推断最终有几层装饰。 |
| 手动 Portal | [面板背景](https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/qml/PortalPanel.qml#L124-L131)圆角 16，蒙版 RGBA 为 `(24,24,28,190)`；[主体与横排布局](https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/qml/PortalPanel.qml#L177-L188)的间距分别为 8 和 10。 | 同一空态量外框到内容、拖入区到暂存区的距离；透明区会受底景影响，不能拿单张截图的 RGB 值当作蒙版参数。 |
| 待办 | [事项文本](https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/todo/todowindow.cpp#L101-L108)取当前字体并设置 13 像素，完成项加删除线；[标题和外层布局](https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/todo/todowindow.cpp#L226-L241)标题同为 13 像素、半粗，外边距左右 12、上下 10，布局间距 8。 | 同一组两项比较标题层级、行间距、长项省略及勾选/删除线。只有自然开窗那一组可比较默认紧凑程度。 |

## 一张图如何成立

每组记：**场景号／应用与完整 SHA／安装件摘要／OS、合成器及会话类型／语言、实际字体与字号、DPI 和缩放／主题来源与应用覆写／客户区和含装饰外框的物理尺寸／控件逻辑坐标（如测）／数据、选择、滚动和焦点状态／动作、结果、采图文件与摘要**。未采到的字段记“未测”，不要由截图像素反推字体或缩放。每次使用独立的合成会话/文件，核对活动窗口、原进程、父窗与对话框归属；归属丢失则停止。相同测试文字、换行、勾选和视口是可比的前提；不能配平的维度要明列。

- **窗框与主题**：整窗保留标题、控件和四边；分清应用绘制的标题区（CSD）和系统窗管装饰。先记客户区和外框，再评重复标题、按钮位置和明暗断层。系统所有的 UI 不算应用自绘缺陷；应用也不能再画假窗框遮掉差异。跟随系统、应用显式浅色、显式深色是不同状态。材质须在获准的合成纯色底景间做成对取样；静态透色不等于模糊、重开或主题切换都通过。
- **内容**：卡片层级、正文、次级说明、按钮、选区和焦点环分别看。以同一尺寸核标题是否截断、长文/链接是否换行、末行/按钮是否出屏；记行高和字形可辨度，不能把“可访问树能读到字符串”当成屏幕可见。对齐边距和相邻按钮/命中区；只有视觉相贴时不推断点击必然冲突。选中文字按实心字形与相邻选区底色取样，普通正文 4.5:1 作为阅读参照，不用整屏平均色。
- **交互**：菜单至少留闭合、打开高亮和取消后回焦；短暂消息在出现和消退各留一帧，核它是否盖住正文/主操作。键盘用真实 Tab、反向 Tab、方向键、PageDown、Esc、Space/Return，记焦点归属及视口；点选和键盘选中不要混。截图不证明查询、写入、语音出声、文件替换或焦点恢复，须另有同一次操作的非敏感记录；未执行不算失败，更不算通过。

## 逐页取景表

**读法：**“原有”表示在 f7 固定源码有同类入口，并不保证画面相同；“部分”只比较点名的共同功能；“v3”是此版的工作台/存储/面板，不给原版虚构一扇同名的窗；“系统”单列文件选择器、桌面托盘或通知的所有者。除上面已注明的历史实拍，以下均是**待当前安装件同机取景**。同一个修复要有修前/修后同状态；原版缺图时仍可报功能局部通过，但原版视觉一致性待验。

### 聊天工作台、菜单与内容

|号／入口|比什么、用什么参照|W9 的状态、动作和判据|
|---|---|---|
|C01 `--chat` 空窗、连接中/失败|原有：[原聊天壳]、[原聊天区] → [现工作区]。原版网页正文在 GX 壳内，不等同于 v3 的 QML 绘制。|空窗不发送；断开另拍。记录标题区、第一层卡片、主输入与次级动作、侧栏起点和底部留白。宽窗、矮窗各保留整窗；连接中、失败、初始空提示不能互换。|
|C02 聊天长正文／Markdown|原有：[原正文] → [现消息]、[现正文]。|同一份自制长文，含两段、列表、代码和长链接；首屏、翻页、末行选中各一张。核行间距、换行、不遮字、选择对比度；另比剪贴板原文，不把“看到代码块”当成可复制。|
|C03 输入区／附件与原件预览|部分：[原输入]有附件；v3 的[现输入]、[现附件]详情独审。|同一短草稿，放一张自制色块或无个人信息的文本；分别拍挂载、预览和 Esc 回原附件。核输入框、附件卡、清除和发送谁是主操作；本项不发送。|
|C04 会话侧栏、过滤、行菜单／编辑历史|部分：[原侧栏]、[原聊天区] → [现导航]、[现动作窗]、[现版本]。不把 v3 的消息版本面板当作原版历史。|两条同名合成会话，选第二条；拍过滤、展开和取消回焦。编辑前后或版本详情用有区分的原文；核菜单位置、选中行、遮挡和关闭后的焦点。|
|C05 审批、提问、提示与待处理卡|原有：[原审批]分普通审批和[原提问]；现为[现审批]。|分别用安全的只读假任务和合成选择题，拍待决、键盘选项、取消/完成提示；不操作真实权限。焦点环和已提交态可辨，不能把候选高亮当已授权或已发送。|
|C06 主壳菜单、子菜单、贴边|部分：[原聊天壳]的标题菜单含设置/外观；[现主壳]含工作台、工具、帮助等分组。v3 的 `Native` 是本文件的 GX 导入别名，不能用名字判套件来源。|同一标题按钮分别在窗中和屏边打开；拍标题/分隔线、当前项、底部动作、方向键移焦。Esc 后回同一按钮，Space 可再开；不凭菜单已打开推断动作成功。|
|C07 模型/模式选择、队列／草稿投递|部分：原版输入工具已有选择；[现草稿]的跨会话目的地按 v3 新交互验。|用没有账户资料的合成选项。拍默认、方向键已移但未提交、Esc 后原值、确认后的新值；草稿先只选目的地再取消。窄宽均看列表尾部与触发键；不把候选当当前模型。|
|C08 外链确认、短时消息|原版网页新窗请求可外开；v3 [现弹层]先确认，另有短时提示。|只用公开示例地址；拍确认、取消回原链接，不需打开真实浏览器。对同一合成操作留消息出现与消退帧，检查消息不抢焦点、不遮按钮。系统浏览器不是 GX 应用弹层。|
|C09 外观与系统材质|部分：[原聊天壳]的系统/浅/深菜单 → [现外观]独立页。|相同离线聊天，拍系统默认和获准的应用主题；另在支持的显示器上比材质开/关。提示“不支持”应可读；客户区暗而系统标题仍亮单列，不擅改系统设置。|
|C10 费用与余额|v3 费用/余额独立面板：[现工作区] → [现费用]。|合成普通/奖励金额、足够长的数字及币种；首末行、键盘翻页、显式查询、拒绝后的“未知”分开。只比较本地合成资料；清空旧值靠回执确认，不公开真实账单。|
|C11 旧版会话归档／偏好迁移|v3 读取或迁移旧资料，不是 See 的会话列表：[现归档]、[现迁移]。|只读合成归档，两条同名会话；窄窗/大字 Home→PageDown→一次 Tab 仍读当前页详情，再回同一行。迁移先显示计划再取消；不要用“导入成功”替代只读导航或真实数据。|
|C12 关于页|原有：[原关于]是 Dtk `DAboutDialog`，有版本、产品、GPL 声明、网站；[现关于]分别说明本版与旧版。|拍顶部与末页、长链接/三段原文可选择；滚至链接离屏后按空格不应误弹，回到可见链接才弹确认；取消回链接，再关回桌面菜单。不把原项目 GPL 写成 v3 许可。|
|C13 扩展面板、图表和面板动作|v3 扩展插槽及[现插件内容]；不把网页外观或开发示例当正式插件窗口。|显式启用一个许可明确的本地样例，记插槽与载入状态；分别拍有内容、停用和失败说明。矮窗 Tab 只落到可见按钮；无真实样例/隔离服务时记未验，不伪造卡片。|
|C14 星小火侧栏与作品许可|v3：[现形象]→[现许可]；设置入口另走[现形象设置]。许可见[形象署名]。|只用获准的 `spark.sparky`。两入口×应用浅/深；正文、作者、适用范围、长链接选区、末行、关闭回各自按钮。入镜许可不能省略；无包或明示关闭不要以装饰图补位。服务器历史图不充原机图。|

### 传送门、暂存、结果与下载

|号／入口|比什么、用什么参照|W9 的状态、动作和判据|
|---|---|---|
|P01 手动 Portal、自动悬浮|原有：[原面板]、[原暂存] → [现门户]。原版边框/固定透明蒙版不是应用深色主题的证明。|先取上面的空态原机参照；自动浮层另用自有合成拖源，拍出现/取消，不与手动常驻窗拼接。保留标题、边缘、底部；核是否挡住源窗口和焦点归属。|
|P02 暂存行、长文件名、选择范围|原有：[原暂存]含 `StagingList`；v3 [现暂存行]。|空→一条未选→选中；另放长名称、同名对照和文件类型。拍名称首尾、类型、固定/更多按钮与底部边界；窄窗 2× 与宽窗 1.5×须分别记录。完整路径不可外发；信息窗读得到不等于卡片看得到。|
|P03 更多菜单／批删确认|部分：原版暂存批量动作，[现暂存菜单]是 v3 菜单和删除确认。|同一合成条目打开“更多”，边缘项、键盘高亮、固定/移除/取消各自分开。未确认不能少条目；取消回原项，真实删除只对自制样例验。|
|P04 窗口跃迁网格|原有：[原网格] → [现网格]。窗口缩略、进程图标可能含第三方资料。|只留下两扇自制 QA 测试窗，分别拍刷新前、选中目标、已取消；检查主图标与刷新按钮可点击区的间距。截图无法证明目标应用收到内容或完成前台激活，另记观察。|
|P05 内容工厂、更多动作、交给模型|部分：[原工厂]、[原提取入口] → [现门户工厂]。|同一合成文本、图片分别选中；不同输入应改变动作集。拍“更多”、问答草稿或失败提示；区分本地处理和准备给模型的草稿，不为取图真实发题。|
|P06 文本／图片预览、文件信息、交关联应用|部分：原版 `runFactoryAction` 有外开；v3 [现预览]提供暂存预览和确认。|自制 PNG 和长文本各一条，先拍选择再开窗；正文、长文件名、复制和关闭要可见。关联应用确认只取消；需要系统窗口的状态单列，不拍最近文件。|
|P07 提取结果、无结果和保存失败|原有同类动作而非同一布局：[原结果]显示 `text.left(4000)`，复制取完整 `text`；[原提取入口]的“提取链接”。v3 [现提取]还有保存、错误与刷新。|相同短窄/正常尺寸，打开同一长提取结果，拍首屏→PageDown→末行选中、复制、底栏三个动作。Esc/点关闭后原触发控件仍在且可见。空结果、存储不可写另拍；复制/关窗不应新增暂存，显式保存才写。不要用朗读窗、空 Portal 或信息结果的标题测试代替。|
|P08 朗读预览、播放和停止|原有：[原朗读] → [现朗读]。|合成多行文字，首尾不同；拍首屏、最后一行、开始与停止按钮状态，关后回原按钮。可见预览与完整输入不同需按实际截断说明；看见按钮不证明扬声器出声。|
|P09 音频详情、添加文本与错误提示|v3 [现音频]、[现预览]、[现门户]中的独立内容窗/通知。|只用自制音频和无私人内容文本；窄窗标题、属性、长数值/换行、状态说明和底栏同框；清除/取消回原入口。未公开音频内容不上传。|
|P10 下载、同名目标是否替换|部分：原版[原下载]有另存为、默认下载生成唯一名。v3 基线[现文件选择]与[现下载确认]是两个步骤，基线后者为应用 `QMessageBox`，不能当作已换 GX。|用 QA 专属空目录与本组同名哨兵文件。**文件选择器、应用替换确认、提交结果分开三组**；拍完整目标名称和安全默认项，分别验 Esc、明确取消、直接关窗均保留原字节，明确确认才替换。弹窗照片不是落盘证据；不对日用目录演示。|

### 待办、设置、系统表面

|号／入口|比什么、用什么参照|W9 的状态、动作和判据|
|---|---|---|
|T01 `--todo` 列表、勾选|原有：[原待办]是无框工具窗；[现待办]是 v3 自己的交互。|以已公开的原版两行自然图对照紧凑标题、卡片行高、左右间距、勾选命中区。空态、一条、两条未完成、只勾第一条各自有编号；不要把已勾与未勾拼成同状态。|
|T02 新建／编辑、输入区与取消|原有：[原待办操作]有录入框；v3 [现待办编辑]增加完整编辑行为。|输入含换行的合成草稿，缩小工作区后拍可见选区、保存/取消按钮；取消不写，保存后回原行。同名条目标记用本轮序号，不暴露真实 ID。|
|T03 过滤、空结果、拖排、删除确认|部分：行动作可比；[现待办]、[现待办删除]的过滤/冲突/确认状态按 v3 验。|用两条同名、不同状态；拍键盘选中、筛为空、清筛、删除确认与取消回焦。若声称拖排后顺序或陈旧操作被拒，另附读回；不能由单帧判任务已保存。|
|S01 工作台设置外壳、引擎、模型请求|[原设置]含账号、搜索和通用设置，与 v3 不一一对应。v3 旧版有六个一级分区；`67479b16` 将「桌面集成」升为一级，现共七个。[现设置]、[现模型]。|先拍分区和焦点，再拍一页普通/大字和窄窗。长说明、标签及选项尾部可达；切页不意外保存。引擎断开用本地合成失败，不公开地址、账户或密钥。|
|S02 远端设备、配对确认、安全入口|v3 [现远程]和[现安全入口]；服务/系统授权 UI 与应用内说明分列。|只拍从未填真实资料的断开/不可用或安全拒绝态；申请、取消和反馈须能读且回到触发按钮。配对码、二维码、设备名、身份串不进入公开图；无安全可拍状态就留缺图。|
|S03 社区扩展列表与形象设置|v3 [现插件]、[现形象设置]。旧原机的中文/英文标签图不是候选实拍。|先关后开只针对自有 QA 实例，记录开关、名称和说明是否重叠；长标签、下拉选区、失败说明与详情回焦。切换功能只有实际验过才能宣称。|
|S04 数据目录与原生目录选择|v3 [现目录]显示当前根；[现文件选择]另行弹系统风格窗口。|普通与固定启动根各用 QA 路径，当前根/候选根明显分开；复制的是原路径，不是标签。取消或 Esc 返回原页，未确认不迁移。图片只留安全的测试别名，不能公开用户目录树。|
|S05 连接设置：模式、拒绝与保存反馈|v3 [现连接]，不是原版模型账号设置。|**940×700**，先拍直接连接/HTTP 代理切换与取消，再分别拍目标地址拒绝、代理地址拒绝、显式保存成功。在同一张未经滚动的图内，错误原因与对应输入焦点（成功时提示与按钮焦点）均可见；无需读屏、切页或向下翻才知道结果。已有键盘保存记录不关闭 `W9-LNX-0723-PROXY-FEEDBACK-001`。仅本机合成输入；切换/取消不改保存值，重新打开读保存值要另核。|
|S06 文件对话框、原件导入/恢复|系统委托和应用确认分列：[现文件选择]；原版[原下载]也使用 `QFileDialog`。|拍文件/目录选择器只用隔离空目录和自制文件，记录是桌面门户、Qt 对话框或后备件，归属不明则不判。默认文件名、取消、回焦各有状态；原件导入/恢复与覆盖下载不是同一动作。|
|S07 主托盘、待办托盘和系统通知|部分：[原托盘]为待办菜单，v3 [现托盘]有两套入口；系统绘制的图标背景和通知面板不当作应用 CSD。|只在能隔离他人图标/通知且授权前台时观察；先核准是哪一个自有图标，再拍菜单、取消和返回。无法唯一归属或安全裁图就停；不为取图执行全局退出，不把窗口隐藏当退出。|

## 公开图审：逐张准入，不按“跑过一套”放行

1. **来源先于美观。** 核固定提交下的原文件、原尺寸、原机/服务器、入口、场景与已有公开授权。对原件、裁片、并排图分别留 SHA-256、处理方式、原框坐标；并排图两侧各写版本。找不到来源或授权，图不公开；可用文字说明缺口。
2. **逐张看真实像素。** 全图看边缘，再以原尺寸检查正文、菜单、提示、图标、状态栏、反射/透明底后的其他窗口。屏外任务、姓名/头像、用户或主机名、真实绝对路径、账号/模型凭据、代理/端点、配对码、会话标识、剪贴板、真实聊天/账单/文件均不放行。裁剪能在不损失被验证部位时去除无关区域；有掩蔽必须标注且不可据掩蔽处判通过。泄露敏感内容或裁掉关键现象时改用自有合成资料重取，不用涂画结果充证。
3. **区分软件、图片和角色的权利。** [See 代码许可]不能为整个截屏/字体/图标/第三方作品自动授权；原版关于页说 GPL-3.0-or-later 也不是 v3 的应用许可。公共仓库出现过某图不等于图可另行授权。已获准星小火只按[随包清单]和[形象署名]的两件展示：钛山 Tyson Tan 为原始设定稿设计，原文 CC BY-SA 未标版本，官网导出作者未另列；保留署名、来源、显示版修改说明。不扩至小星、第三方角色、系统图标或商标；不从审查截图提取、另发素材。有不明美术资产则搁置该图或用自制内容取代。
4. **结论绑定图与动作。** 属性可读≠屏幕看得见；选区颜色≠原文已复制；弹窗出现≠安全取消/替换写入；窗口有亮色标题栏≠所有 GXDE 版本都如此。对每张候选填：`场景号｜原版/基线/候选版本及安装件｜实测平台与尺寸｜图号/摘要｜观察与限制｜脱敏/权利｜局部通过 / 缺陷及级别 / 待拍或待复验`。不凭缺图加分，不用两个历史图签收新版。

发布时只把通过来源、隐私和权利核验的候选图片及已核正文交给实机页维护者。既有缺陷图也可作为证据，不因问题修复而换写旧图结论。

[原入口]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/app.cpp#L211-L323
[原聊天壳]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/qml/ChatMainWindow.qml#L10-L136
[原聊天区]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/web_ui/src/components/ConversationPanel.tsx#L31-L193
[原正文]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/web_ui/src/components/Markdown.tsx#L27-L106
[原输入]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/web_ui/src/components/Composer.tsx#L33-L222
[原审批]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/web_ui/src/components/ApprovalCard.tsx#L45-L98
[原提问]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/web_ui/src/components/QuestionCard.tsx#L7-L62
[原设置]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/qml/ChatSettingsWindow.qml#L61-L148
[原侧栏]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/web_ui/src/components/Sidebar.tsx
[原面板]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/ui/portalpanel.cpp#L205-L255
[原暂存]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/qml/PortalPanel.qml#L120-L256
[原网格]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/qml/WindowGrid.qml#L61-L134
[原工厂]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/qml/ContentFactory.qml#L98-L133
[原结果]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/ui/portalpanel.cpp#L1109-L1117
[原提取入口]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/ui/portalpanel.cpp#L1181-L1206
[原朗读]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/dialogs/speechdialog.cpp#L15-L58
[原下载]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/actions/downloader.cpp#L38-L85
[原待办]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/todo/todowindow.cpp#L152-L259
[原待办操作]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/todo/todowindow.cpp#L296-L344
[原托盘]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/app.cpp#L324-L362
[原关于]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/src/ui/aboutdialog.cpp#L12-L25
[现主壳]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/Main.qml#L134-L249
[现弹层]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/Main.qml#L433-L468
[现工作区]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L322-L515
[现消息]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatMessage.qml#L15-L125
[现正文]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatMarkdown.qml
[现输入]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatComposer.qml
[现导航]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatNavigation.qml
[现动作窗]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L708-L824
[现版本]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/MessageVersionsDialog.qml
[现草稿]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/DraftDestinationDialog.qml#L51-L126
[现附件]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/AttachmentPreviewDialog.qml#L13-L70
[现审批]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatRequestCard.qml#L95-L228
[现外观]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatAppearanceDialog.qml#L132-L176
[现费用]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatAccountingDialog.qml
[现归档]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/LegacyHistoryDialog.qml#L108-L174
[现关于]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/AboutDialog.qml
[现形象]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/MascotHost.qml#L20-L85
[现许可]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/MascotLicenseDialog.qml#L48-L106
[现形象设置]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/KitSettings.qml#L96-L196
[现设置]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/WorkbenchSettings.qml#L18-L54
[现远程]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/RemotePanel.qml#L175-L325
[现插件]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/KitSettings.qml#L1-L146
[现插件内容]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/KitView.qml
[现模型]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ModelRequestSettingsPage.qml
[现目录]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/DataDirectoryPage.qml
[现连接]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml
[现迁移]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/PreferenceMigrationDialog.qml#L13-L126
[现门户]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L68-L175
[现门户工厂]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L625-L716
[现暂存行]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/DeskItemCard.qml
[现网格]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/WindowJumpGrid.qml
[现暂存菜单]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L763-L885
[现预览]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L906-L962
[现提取]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L1095-L1190
[现朗读]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/PortalSpeechDialog.qml#L20-L148
[现音频]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L1015-L1090
[现待办]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/TodoWindow.qml#L262-L436
[现待办编辑]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/TodoWindow.qml#L750-L838
[现待办删除]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/TodoWindow.qml#L1016-L1054
[现文件选择]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/src/platform/DesktopServices.cpp#L19-L56
[现下载确认]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/src/platform/DesktopServices.cpp#L80-L98
[现托盘]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/src/platform/ShellHost.cpp#L84-L129
[现安全入口]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/WorkbenchSettings.qml#L464-L523
[形象署名]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/mascot-packs/spark.sparky/licenses/ATTRIBUTION.txt
[随包清单]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/mascot-packs/spark.sparky/mascot.json
[旧实机页]: https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/docs/real-device-qa/PROGRESS.md
[See 代码许可]: https://github.com/GXDE-OS/gxde-ai-see/blob/f7f8afdac9c086f98daea366fc52297bb48f63c9/LICENSE
