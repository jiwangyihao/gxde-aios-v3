# Linux 桌面 Debian 包

项目发行包提供 Chat、Portal、Todo 三个桌面入口及图标、随包 Node/DSH 宿主、`gxde-aios-cli` 和普通用户 GXDE K9 桌面任务。计算机控制程序及安全中心由独立的 `gxde-computer-use` 包提供。安装不会自动启动程序、启用保活或授予计算机控制权限。此为项目独立发行，不是操作系统官方包。

## 安装和卸载

在 Debian 13 amd64 或相应 GXDE 系统上，从[正式 r3 发布页](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-linux-amd64-v0.1.0-r3)下载以下四个包及各自的 `.deb.sha256`，放在同一空目录。发行名为 r3，桌面包实际版本为 `0.1.0+r129.mediajoin1`，不要改写文件名。GXTK7 和 Bernese 来自下文列出的固定源码，不假定系统软件源提供这些版本。其他依赖由 APT 从已配置的软件源解析；本包需要 CPython 3.13（不支持 3.14）及 `Depends` 指定的 ONNX Runtime 1.21.0。离线安装前须另备齐这些系统包及传递依赖，处理阶段本身无需联网。已有满足版本的配套依赖时可省略相应本地文件，不要降级或覆盖现有更新版本。对应源码、完整第三方许可、模型／wheel 溯源和 `SHA256SUMS` 均在同一发布页。

```sh
sha256sum -c --strict ./*.deb.sha256
sudo apt install --no-install-recommends \
  ./libgxde-bernese-qt6-0_1.0.3-gxde6_amd64.deb \
  ./qml6-module-qtquick-controls-gxde_0.1.4-4_amd64.deb \
  ./gxde-computer-use_1.1.0_amd64.deb \
  ./gxde-aios-desktop_0.1.0+r129.mediajoin1_amd64.deb
```

从 `0.1.0-r2` 使用上述 APT 命令直接升级，无需先卸载或清除配置；Debian 版本顺序已核对，新包高于 r2。不要在安装目录混放旧桌面包。[r2 原件](https://github.com/jiwangyihao/gxde-aios-v3/releases/tag/gxde-aios-desktop-linux-amd64-v0.1.0-r2)保留，不被 r3 覆写。r3 默认使用随包 U²-Net + SAM 与 Hybrid Demucs，不以旧边色或居中算法回退；使用方法及限制见下文媒体组件说明。

在「设置 → 引擎连接」启动 `/usr/libexec/gxde-aios/host` 下的本机引擎。应用菜单「退出」会停止本桌面启动的宿主；关闭窗口可能只隐藏到托盘。`sudo apt remove gxde-aios-desktop` 只卸载桌面及随包宿主，不会删除单独安装的控制包；`gxde-computer-use --safety` 仍可打开安全中心。确认不再需要时可另行卸载控制包。

### 受管能力（新构建，不追溯到 r3）

`X-GXDE-Host-Profile` 表示桌面包实际提供的受管能力。含浏览器的包只用本安装的 `host/browsers`，要求 Chromium 与 Playwright 锁匹配，不搜索系统浏览器、不在首次启动下载。含控制的包只带 Linux provider，独立的 `gxde-computer-use` 包唯一拥有 `/usr/bin/gxde-computer-use` 和安全中心，必须与 `Depends` 的精确版本和 Host 清单中的 SHA256 一致。升级控制包时须同时提供重新绑定的桌面包。

普通启动默认不启用两项能力。在本机引擎设置中分别选择；缺失或不匹配时该项不可用，可继续普通启动。直接向 Host 显式传 `web --browser-use` 或 `web --computer-use` 则在对应能力不可用时拒绝，不偷换为系统组件。启用、预检成功都不代表获得桌面操作权限；仍需逐次本地同意。`slim` 精简包两项都不提供，单独安装浏览器或控制包也不会开启。

保活需要已安装的受管 DSH 运行时，以及发行版 GXDE K9 的普通用户 XDG 登录入口。在「设置 → 引擎连接」先启动本机引擎，再选择「登录后保活桌面与本机引擎」。仅管理本桌面启动的当前用户 Host，外接 Host 不受管理；停止本机引擎或退出应用会取消保活。未安装支持、登录入口被停用或使用自定义桌面数据目录时，界面说明不可用，手动启动仍可用。旧版默认允许桌面任务的设置不会自动启用新的 Host 保活，须重新明确选择。

任务使用 [GXDE K9 2.0.0 的普通用户入口](https://github.com/GXDE-OS/gxde-k9/tree/d2cb5e2bd3ac50de83b0ec2f886fd02e19bb84f3/src)，不是新增系统服务。界面保存的是用户请求，不把偏好或任务文件当作调度器正在运行的证明。本包不启动 K9，不修改其系统任务权限。

## 构建

在目标 Debian 系发行版的原生构建环境中，准备已有 Desktop 构建依赖、CMake、Ninja、`dpkg-dev`、`binutils`，以及该系统 Qt 的 `qtpaths6`、`qmlimportscanner`。Qt 必须为 6.8.2 或更新的 Qt 6；较旧的 stock Qt 不能满足要求。

使用 xcb 的 Linux 桌面构建需要 `libx11-dev` 和 `libxtst-dev`，以编译源端 XRecord 拖出回执观察器。原生运行依赖由 `dpkg-shlibdeps` 从实际 ELF 推导。

构建前还必须有同一原生架构的真实上游包：

| 用途 | 实际 Debian 二进制包名 | 固定源码所需版本 |
|---|---|---|
| 正版 QML 模块 | `qml6-module-qtquick-controls-gxde` | `>= 0.1.4-4` |
| Bernese 运行库 | `libgxde-bernese-qt6-0` | `>= 1.0.3-gxde6` |
| Bernese CMake 配置／头文件 | `libgxde-bernese-qt6-dev` | 与运行库版本一致 |

这些名称和版本来自固定 [GXTK7](https://github.com/GXDE-OS/GXTK7/tree/c69c9a0e4ac39a3521f990e241ef0cd4adf71623/debian) 与 [Bernese](https://github.com/GXDE-OS/gxde-bernese/tree/dd60c1188281a88333e26158e75cb26ce12d376a/debian) 的 `control`／`changelog`。GXTK7 的该条记录仍标为 `UNRELEASED`，不是软件源可用性承诺。Bernese 的 CMake API 版本 `0.1.1` 不是 Debian 包版本。`qtquick-controls-gxde`、`libgxde-bernese-qt6` 不作为这些实际包名的替代。

缺包、未配置完成、架构或版本不符，会在 CMake 构建前失败。私有 SDK 的编译／安装记录不能冒充系统包归属；本入口不会安装依赖，也不会自动把私有前缀当作可发行的系统运行时。

在 Desktop 源目录运行，构建目录位于源码外，输出目录必须不存在：

```sh
python3 -B packaging/linux/build_deb.py \
  --build-dir /path/to/private/release-build \
  --output /path/to/private/new-package-output \
  --version 0.1.0+local1
```

以上默认本地验包模式使用 `GXDE_BUILD_COMPUTER_USE=ON`，内置控制程序和安全中心，声明与独立包冲突。仅本地 `--external-computer-use` 可用最低版本依赖。以下四种受管模式互斥，均关闭内置程序；含控制时原生构建机须已安装待发行的独立包。一次制备目标 Host，不向旧 Host 补拷或删减组件。

| `build_deb.py` 参数 | Host 记录 | `package-host.mjs` 选项 | `--portal-media-dir` |
|---|---|---|---|
| `--project-release` 或 `--complete` | `full` | 浏览器和控制两组 | 必需 |
| `--computer-use-only` | `computer-use-only` | 仅控制组 | 必需 |
| `--browser-use-only` | `browser-use-only` | 仅浏览器组 | 必需 |
| `--slim` | `slim` | 都不传 | 可选 |

以下为完整模式。仅控制时省去浏览器准备和 `--browser-cache`；仅浏览器时省去独立包解包、provider 制备和全部 `--computer-use*` 参数。分别将打包命令中的 `--project-release` 换为表中对应选项。只选已获相应分发许可的组件；构建通过不等于获得分发授权。

仅控制版的 Host 不携带 `scripts/browser-cache.mjs`、`scripts/browser-runtime.mjs`、`scripts/browser-pins.json`、Playwright 启动链接或浏览器专用依赖。验包拒绝这些文件的残留（包括断链）和指向 Host 外的链接。其他三档仍需同版的上述三个文件；精简版保留检查脚本并不表示提供 Chromium。

按插件工作区的冻结依赖构建步骤准备 JS 包，在 `../gxde-aios-plugins` 下执行（`work` 为独立绝对路径，`helper_deb` 为已核摘要的独立包绝对路径）：

```sh
node scripts/browser-cache.mjs prepare --browser-cache "$work/browsers"
dpkg-deb -x "$helper_deb" "$work/helper"
(cd ../gxde-aios-platform/provider && npm pack --offline --pack-destination "$work")
tar -xzf "$work"/gxde-dsh-computer-use-*.tgz -C "$work"
node scripts/package-host.mjs --output "$work/host" --browser-cache "$work/browsers" \
  --computer-use --computer-use-provider "$work/package" \
  --computer-use-helper "$work/helper/usr/bin/gxde-computer-use" \
  --computer-use-version "$(dpkg-deb -f "$helper_deb" Version)"
```

已有官方缓存可用 `verify --browser-cache` 代替 `prepare`。验包使用同版源码中的浏览器锁和控制包静态检查器，不运行输入包内的代码。构建与独立验包都使用受信任的 Node 24.12.0；Debian 13 默认的 Node 20 不支持 Host 脚本所需的 `registerHooks`，请传 `--build-node /path/to/trusted/node`，不得指向待检 Host。返回 Desktop 目录，指定上述 Host 和下文媒体组件：

完整模式还需提供同版 Linux x64 Chromium 153.0.8010.12 声明目录（根下含 `LICENSE`、`about_credits.html`、DevTools 补充声明、`third_party/` 和 `v8/`，包括 Rust、Catapult 与 Android 增补）。可从同一浏览器构建的已核验完整包解出 `usr/libexec/gxde-aios/host/notices/chromium/`。仅原始 Chromium 声明不足。若 Host 已含完整目录，省去 `--chromium-notices-dir`；其他模式不传。打包和独立验包均核对整套材料，不联网补件。

```sh
python3 -B packaging/linux/build_deb.py --project-release \
  --chromium-notices-dir /path/to/prepared/notices/chromium \
  --build-node /path/to/trusted/node \
  --dsh-runtime-dir /path/to/prepared/host --portal-media-dir /path/to/prepared/portal-media \
  --expect-system debian:13 \
  --build-dir /path/to/private/project-build \
  --output /path/to/private/new-release-output --version 0.1.0
```

新构建使用 Release、`/usr` 安装前缀及全核并行编译（`os.cpu_count()`）。已有构建的源码、安装布局、系统 QML 模块根、控制程序开关和指定的宿主路径必须与本次构建一致。打包入口不下载运行时。

精简版用 `node scripts/package-host.mjs --output "$work/slim-host"`，不传 `--browser-cache`、`--computer-use` 或绑定参数。再在 Desktop 目录用 `python3 -B packaging/linux/build_deb.py --slim --dsh-runtime-dir "$work/slim-host" --build-dir "$work/slim-build" --output "$work/slim-out" --version 0.1.0+slim1`。精简版和仅浏览器版不安装也不依赖控制包，禁止与 `--external-computer-use` 混用。不同 Host 不共用构建目录。

`--expect-system` 检查实际构建系统，不是跨发行版标签。默认与精简模式使用本地验包身份，完整和两种单能力发行模式使用项目维护人身份；只有获得授权才能通过 `--maintainer` 指定其他维护人。

### Portal 本地媒体处理组件

正式 Linux 包必须包含独立的 `PortalMedia` 组件；宿主的生产依赖仍由
`plugins/scripts/package-host.mjs`（本仓路径为 `../gxde-aios-plugins/scripts/package-host.mjs`）准备，
不把 Python 处理器或权重混入宿主文件白名单。准备已锁定的 SenseVoice 音轨模型、U²-Net 与 SAM 图像模型、Demucs 权重以及目标 CPython 3.13 的 CPU wheel 闭包后，在 Desktop 目录执行：

```sh
python3 -B packaging/linux/portal_media.py prepare \
  --host-dir /path/to/prepared/host \
  --assets-dir /path/to/pinned-sensevoice-assets \
  --background-assets-dir /path/to/pinned-background-assets \
  --demucs-assets-dir /path/to/pinned-demucs-model \
  --demucs-wheel-dir /path/to/pinned-demucs-wheels \
  --output /path/to/new-portal-media
python3 -B packaging/linux/build_deb.py --project-release \
  --dsh-runtime-dir /path/to/prepared/host \
  --portal-media-dir /path/to/new-portal-media --expect-system debian:13 \
  --build-dir /path/to/private/project-build \
  --output /path/to/private/new-release-output --version 0.1.0
```

组装入口不联网、不安装系统依赖、不替换已有输出；核对宿主 SenseVoice `0.2.2-rc.1`、
`sherpa-onnx-node 1.13.8` 及模型锁，再复制真实处理器、模型和许可。
模型的不可变来源 URL、字节数、SHA256 见
`../gxde-aios-plugins/packages/portal/media/model-lock.json`（音轨）和
`../gxde-aios-plugins/packages/portal/media/background-lock.json`（图像）。
SenseVoiceSmall 权重适用 FunASR 模型协议 v1.1，不是代码的 MIT 许可；随包保留完整协议、作者、来源、模型名和 ONNX 转换归属。
Silero VAD 适用 MIT；U²-Net 和 Segment Anything 的模型适用 Apache-2.0，rembg 的 ONNX 转换/推理参考适用 MIT，组件保留完整许可和来源。不附带或再发行训练数据集。宿主保留 Node/DSH/sherpa 的原有许可。

正式构建实际安装 `Desktop` 和 `PortalMedia` 两个组件；媒体目录固定为
`/usr/libexec/gxde-aios/portal-media`，以相邻 `host/node_modules` 的 Node/worker 处理本地音轨。
包的必需依赖包括 `python3`、`python3-pil`、`python3-numpy`、`python3-onnxruntime`、`ffmpeg`，由系统包文件归属与已安装版本推导。
图像使用 ONNX Runtime 1.21.0 的 CPU 推理（Debian 13 的 API 版本显示为 `1.21`）。正式包的 `Depends` 精确锁定验包机器上的 `python3-onnxruntime` 包版本；离线安装时必须同时准备该版本及其传递依赖的系统包，不能以可选替代包绕过。
准备步骤只读取本地权重；离线机器用包管理器安装已备齐的系统依赖与正式包，不执行 pip 或首次运行下载。缺组件、权重摘要不符、运行库不符、宿主不匹配或必需依赖缺失时拒绝构建/验包。
F127 支持最长 120 秒的音视频音轨；F128 先以 U²-Net 识别主体范围，再以 int8 SAM ViT-B 精分主体，不再限制纯色背景，也不以颜色键控或补洞伪装语义分割。三个权重缺一、损坏或运行库不符均隐藏操作，运行时失效则拒绝处理。输出透明 PNG，保留输入 alpha 的覆盖率、视觉方向与原件；只接受 PNG/JPEG/WebP/BMP 静图，20 MiB、16×1024×1024 像素、单边 8192 像素上限。仅用 CPU、固定两个推理线程；编码器的内存需求较高，建议至少有 6 GiB 可用内存，低内存或慢 CPU 机器可能失败或达到处理超时，不会降级为纯色算法。
暂存区单选图片，在「内容工厂 → 更多操作 → 去除背景」逐文件确认后才处理；取消不产生结果，输出另存为 `-transparent.png`。显著主体分割不是精细毛发/玻璃抠图；细线、透明材质、遮挡和低对比多主体可能误分，应预览结果，原图始终保留。

F129 使用官方 TorchAudio `2.10.0+cpu` 的四源 Hybrid Demucs（v3，非 v4 Transformer）。
权重 `hdemucs_high_trained.pt` 为 MIT，完整协议在媒体组件的 `licenses/Demucs-MIT.txt`。
模型和 wheel 的来源、版本、SHA256、目标 ABI 与解包后文件清单摘要由
`../gxde-aios-plugins/packages/portal/media/demucs-lock.json` 锁定。
当前离线运行件支持正式 Debian 13 的 Linux x86_64 CPython 3.13（非 free-threaded）；组装机与安装机须使用同一 Python 次版本。
构建准备阶段可按锁中的 URL 获取文件，复制到离线介质；`prepare` 只读取所选 ABI 的本地 wheels，
核对原包和库文件清单后部署到 `demucs/python`，不安装 wheel 命令行入口，也不需要 pip/uv。
各 wheel 内的 `dist-info` 许可和第三方声明随库原样保留；不提交或随源码分发权重及训练音轨。
模型、依赖或 ABI 不符时探测不提供「提取人声」，直接运行拒绝；首次启动不会下载。

F129 对 16–48 kHz、16 位 PCM 单声道或立体声 WAV 做真实音乐源分离，保持输入采样率、声道数和时长。
单文件最多 8,388,608 字节、120 秒，至少 0.25 秒；以 8 秒窗口、25% 重叠、4 CPU 线程处理。
人声无需居中，居中乐器不作为人声判据。分离仍可能有漏音、混响或失真，不承诺恢复录音前的原轨。
暂存区单选 WAV →「更多操作 → 提取人声」→逐文件确认；结果另存 `-vocals.wav`，原件保持不变，不自动发送。
可随时取消，未完成结果不保存。CPU 推理和模型冷加载比旧居中掩码慢，完成前请保留窗口。
Debian 依赖同时约束所用 Python 次版本的上界，避免升级解释器后误加载另一 ABI 的原生库。
离线 Debian 安装件使用 Debian 13 支持的 zstd 压缩；相较旧 XZ 包体积可能稍大，但含权重的构建无需长时间压缩，安装内容不变。

只验证 F129 的真实离线消费、三类合成混音、跨窗口拼接、拒绝路径和冷加载剖析：

```sh
python3 -B packaging/linux/tests/demucs_consumer.py \
  --media-dir /path/to/installed/usr/libexec/gxde-aios/portal-media \
  --output /path/to/new-demucs-evidence
```
测试使用私有用户/网络/挂载命名空间和 UID 1000，原轨与指标保存在输出目录；不使用在线音频。

在隔离根中验证安装后的真实处理器（只使用合成数据，不需要桌面/个人配置）：

```sh
python3 -B packaging/linux/tests/portal_media_smoke.py \
  --root /path/to/extracted-package --output /path/to/new-media-evidence
```


## 依赖与验包

ELF 架构来自实际文件头。桌面和内置控制程序的依赖由 `dpkg-shlibdeps` 计算；受管宿主的 ELF 另行核对架构、随包库及外部系统库归属。系统 QML／插件通过原生导入扫描及 `dpkg-query` 确定所属包，包括 X11 QPA 和 SVG 插件。GXTK7 可通过原生插件提供嵌入式 QML 资源。

`QtQuick.Controls.Gxde` 必须是实际动态 QML 模块，其插件必须依赖上游 backing library，后者必须依赖实际 Bernese Qt 6 运行库。`qmldir`、类型信息、插件和 backing library 的归属及版本逐项核对，保存实际文件摘要；Bernese 是原生库，不伪造同名 QML 模块。保留上游真实使用的 Basic imports，但拒绝用本地 `GxdeKit` 冒充正版模块。

`Depends` 保留 ELF 所需版本下限；动态 QML／插件依赖保守采用所检查系统中的包版本。`dpkg-checkbuilddeps` 只证明当前已安装包快照满足这些条件，不证明干净系统的软件源可用性、安装事务，或其他 Debian／Ubuntu／GXDE 版本兼容性。具体版本、包归属、命令及原始输出保存在 `package-report.json` 和 `dependency-audit/`。

可在一个不存在的临时目录中独立验包并解包，不执行应用：

```sh
python3 -B packaging/linux/verify.py package.deb --build-node /path/to/trusted/node --output /path/to/new-extraction
```

验包检查 control、架构、正式入口／图标、ELF 摘要和归档边界。内置模式必须包含同架构的可执行 `/usr/bin/gxde-computer-use` 和 `gxde-computer-use-safety.desktop`；独立模式必须声明足够版本的控制包依赖且不得重复安装这两个文件。除 Qt 下限外，必须声明上述两项上游运行包及足够版本，不能用可选替代包绕过。拒绝普通用户无法遍历的目录、维护脚本、特殊文件、重复成员及经链接父路径写入的成员。原有目录不会被替换。

在独立 Debian 13 安装根内，以普通用户、新 HOME、私有显示和会话总线运行。前两条分别做浏览器实际启动和控制包绑定预检；只有提供对应能力的版本才应通过。仅控制版没有第一条所用的脚本，改用 `node_modules/node/bin/node scripts/start-host.mjs web --browser-use` 验证拒绝。缺少能力时不能改用系统组件；普通启动在四种模式下都应可用。不要公开 Host 启动链接。

```sh
cd /usr/libexec/gxde-aios/host
node_modules/node/bin/node scripts/browser-cache.mjs verify --host "$PWD" --launch
node_modules/node/bin/node scripts/start-host.mjs --check-computer-use
node_modules/node/bin/node scripts/start-host.mjs web --no-open --host 127.0.0.1 --port 0
```

## Portal 本地朗读

朗读为可选功能：包通过 `Recommends: espeak-ng` 推荐首选的 eSpeak NG，通过 `Suggests: ffmpeg` 提示 FFplay 回退。安装本地包及首选语音程序后打开 Portal：

```sh
sudo apt install /path/to/package.deb espeak-ng
gxde-aios-desktop --portal
```

如需 FFplay 回退，安装 `ffmpeg` 并确认该构建列出 `flite` 过滤器；并非所有 FFmpeg 构建都支持 Flite：

```sh
sudo apt install ffmpeg
ffplay -hide_banner -filters 2>/dev/null | grep -w flite
```

只有未找到 eSpeak NG 时才会使用 FFplay；Flite 不支持汉字朗读。缺少语音程序或 Flite 支持时，朗读界面会提示不可用或启动错误，Chat、Portal、Todo 仍可使用。

连接已配置的 DSH／Portal 服务后，对文本暂存项执行朗读动作，检查预览并点击「开始朗读」。打开预览不会自动发声；点击「停止朗读」或关闭对话框可停止当前朗读。

## 定向验证

```sh
python3 -B -m unittest discover -s packaging/linux/tests -p 'test_*.py' -v
python3 -B packaging/linux/tests/installed_deb_x11.py \
  --deb /path/to/package.deb \
  --expected-elf-sha256 HEX_FROM_PACKAGE_REPORT \
  --artifacts /path/to/new-smoke-evidence
```

实窗测具需要已有的 Python Gio／D-Bus／Pillow、Xvfb、Openbox、AT-SPI、X11 查询工具、strace、iproute2、localedef 和允许使用的 Linux 用户／挂载／PID／网络命名空间。它不会安装这些依赖，也不会连接个人桌面。三个入口分别使用新 profile；通过原始 `.desktop` 文件启动，关联真实进程、窗口、可访问控件和截图。

解包启动仅验证当前系统依赖下的初始离线界面，不等同于原生包管理器安装、真实硬件验收、完整产品交互或发行许可。脚本保留失败原件，清理由测具监督完成；不以监督终止代替自然退出验证。
