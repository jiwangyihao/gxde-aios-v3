# Windows x64 / arm64 桌面目录：部署、搬移和首次启动

## Windows x64 完整桌面 ZIP

完整解压到短路径（如 `D:\GXDE Desktop`）。双击 `chat.cmd`、`portal.cmd` 或 `todo.cmd`，也可在 `bin` 目录用下面的 EXE 参数。三个入口共享一个桌面实例；未指定外部启动链接时，桌面使用同一发行目录下 `host` 中的 Node、DSH 和插件。只关闭窗口可能保留托盘实例；从聊天窗口菜单选“退出”结束桌面与自有宿主。保留 `licenses`、`host` 及 `bin` 内的许可。选用本机模型或在线服务仍需自行配置提供方。Windows 使用 DSH 官方 Computer Use，不安装 Linux 专用助手。

完整包带锁版 Chromium 和 GXDE Windows 本地同意层。普通启动默认不开启 Browser Use 或 Computer Use。启用 Computer Use 也不是授权；只有本机用户能给一个窗口授予限时权限。拒绝、超时、目标销毁或撤销后不能继续操作；本机急停按钮或 `Ctrl+Alt+Shift+Esc` 终止当次控制，不会自动恢复。

原生构建使用匹配的 Windows x64 Qt、GXTK7、ICU 与 qrencode。以同一份源码保留相邻 `gxde-aios-platform/windows-consent`。在 `gxde-aios-plugins` 使用 `package.json` 锁定的官方 Node 和 Bun，执行 `bun install --frozen-lockfile`、`node scripts/prepare-contracts.mjs`、`bunx --no-install tsc -b tsconfig.packages.json`。在 `packages/readme-digest` 执行 `bun build src/index.ts --target=node --format=esm '--external=@deepseek-ai/*' --outfile=dist/index.js`。回到插件根目录，将两项能力一次制入同一个新 Host：

```powershell
node scripts/browser-cache.mjs prepare --chromium --archive C:/build/chromium-win-x64.zip --browser-cache C:/build/browser-cache
node scripts/package-host.mjs --node-distribution C:/sdk/node-v24.12.0-win-x64 --output C:/build/host --browser-cache C:/build/browser-cache --computer-use
```

`chromium-win-x64.zip` 必须是同版插件 `chromiumTargets.win32-x64` 锁定的无品牌 Chromium 输入，不能用 Chrome for Testing 替代。Playwright 描述符版本与实际浏览器版本分别校验。已有匹配的独立缓存可跳过 `prepare`。在桌面 Release 配置时传入 `-DGXDE_DSH_RUNTIME_DIR=C:/build/host`，保留相对安装目录 `bin`。从桌面源码根执行：

```powershell
python -B packaging/windows/package_desktop.py --build C:/build/desktop --qt C:/Qt/6.10.2/mingw_64 --gxtk7-prefix C:/sdk/gxtk7 --runtime-dir C:/sdk/deps/bin --notices C:/sdk/notices --out C:/release/gxde-aios-desktop-windows-x64.zip
python -B packaging/windows/verify.py --complete --arch x64 'D:\GXDE Desktop'
```

每种发行版都要从锁定依赖另制新 Host，给 `package-host.mjs` 传下表中的能力参数。桌面构建指向该 Host；`package_desktop.py` 和解包后的 `verify.py --arch x64` 使用同一互斥选项。打包默认 `--complete`；验包不指定版本时只检查图形组件目录，不检查 Host。

| 发行选项 | 制作 Host 时的能力参数 | 可显式启用 |
|---|---|---|
| `--slim` | 无 | 无 |
| `--computer-use-only` | `--computer-use` | 带本机同意层的 Windows 控制 |
| `--browser-use-only` | `--browser-cache C:/build/browser-cache` | 受管 Chromium |
| `--complete` | `--computer-use --browser-cache C:/build/browser-cache` | 两项 |

普通启动不启用上述能力。需要时给 `host\scripts\start-host.mjs` 显式传 `--computer-use` 或 `--browser-use`；缺少对应能力会拒绝启用，不回退到系统浏览器或其他驱动。仅控制版不得带浏览器专属 JS 包、启动链接或 `scripts` 下的 `browser-cache.mjs`、`browser-runtime.mjs`、`browser-pins.json`。其余三版都须保留这三件，精简版保留 Playwright 依赖但不带 Chromium。缺件、错版、摘要不符或夹带未选能力都会拒绝打包和验包，不要裁剪旧包、补拷文件或修改清单。

仅控制版还会用外部锁版 Windows x64 Node 执行同版源码中的 Host 验收，不从待验包加载校验脚本。配置桌面时指定 `-DGXDE_BUILD_NODE=C:/sdk/node-v24.12.0-win-x64/node.exe`；在原生 Windows 上运行 `verify.py --computer-use-only --arch x64` 时，将同版官方 Node 目录置于当前构建进程的 `PATH` 首位，不使用发行目录中的 Node。

在带对应能力的版本中，原机解包后可用 `host\node_modules\node\bin\node.exe host\scripts\start-host.mjs --check-computer-use` 预检同意层和官方后端，或用同一 Node 执行 `host\scripts\browser-cache.mjs verify --host <Host绝对路径> --launch` 实启受管浏览器。预检不申请权限，不能证明真实授权、撤销或急停。

`--notices` 仅放同版可再分发声明：Qt、MinGW 和 GCC 的六份原文同 `package_gx7_window.py`，另附 `qt/<模块>/` 和 `msys2/<库>/` 的原始许可树。四种验包选项均只校验搬移后的目录，不启动程序。以下 `deploy.py` 只部署图形组件，不能单独作为完整发行包。

## 图形组件目录

请复制或解压**整个**发行目录，而不是单独复制 `gxde-aios-desktop.exe`。`qt.conf`、同目录的 DLL、`plugins/`、`qml/`、`translations/` 和 `share/` 应保持原有层级。x64 与 arm64 是独立原生目标，不能混装。路径可以含空格。不需要安装 Qt SDK，也不要把开发机的 Qt `bin` 加入 `PATH`，或设置 `QT_PLUGIN_PATH`、`QT_QPA_PLATFORM_PLUGIN_PATH`、`QML_IMPORT_PATH`、`QML2_IMPORT_PATH` 来补文件。

从上一级目录的普通 PowerShell 选择一个入口：

```powershell
$app = (Resolve-Path '.\GXDE Desktop Release\gxde-aios-desktop.exe').Path
& $app --chat
& $app --portal
& $app --todo
```

`--chat`、`--portal`、`--todo` 是互斥的窗口入口。已有实例可能唤起对应窗口；要验证冷启动，只正常退出自有的测试实例，不要结束日常桌面会话。

可以给任一入口加 `--data-dir`，例如 `& $app --todo --data-dir 'D:\QA Profiles\A'`。选择当前用户可写的绝对目录；目录不存在时尝试建立。相同目录唤回同一个实例，两个不同目录可各自开窗。重开时传回同一目录即可恢复该实例的桌面偏好。显式目录不可用会报错退出，不使用默认目录。不传该选项时保留原目录和设置页的迁移行为。此选项不迁移待办、会话或认证资料，也不指定 DSH 服务的存储目录。

选根失败时，同一子进程的 `gxde.desktop.data` 警告给出一条 `root.reject=<码>`，仍是 `role.failure`（启用 `gxde.todo.launch.info=true` 时）并退出 `2`，此时尚未取单实例锁。只保留固定码，不保留路径、端点或系统错误串。`path-empty`、`path-nul`、`path-nonnative`、`path-relative` 分别表示空路径、内含空字符、非本机文件路径、非绝对路径；`mkpath` 表示无法建立目录；`canonical-empty`、`canonical-not-dir` 表示规范路径为空、规范路径不是目录；`temp-open`、`temp-write`、`temp-flush`、`temp-remove` 指一次临时文件检查中首个失败的操作。码只定位拒绝步骤，不证明 ACL 或其他系统原因。选根之后的锁或 IPC 失败退出 `1`，不报选根码；旧版本没有该码时，不能反推。

| 入口 | 无 DSH 连接时可检查的客户区内容 |
|---|---|
| `--chat` | Chat / Code 工作区以及欢迎或草稿区域 |
| `--portal` | 暂存区、文件/图片/文本投放提示 |
| `--todo` | 待办输入区及未连接时的共享待办状态 |

显示离线状态不等于崩溃，也不表示可以写入服务。只有标题栏、空白客户区或错误弹窗不算首屏可用。

## 从匹配的正版 SDK 部署

输入为本轮正式产品源码、同一 Release 构建缓存、匹配架构的 Qt kit，以及已安装的正版 GXTK7/Bernese 前缀。前缀必须有 `share/gxde-gxtk7-cross/layout.json`；SDK 控件消费者、历史 EXE 或源码目录本身不等于正式产品输入。

```powershell
python -B packaging/windows/deploy.py --arch x64 --source 'C:/src/desktop' --build 'C:/build/desktop-x64' --qt 'C:/Qt/6.10.2/mingw_64' --gxtk7-prefix 'C:/sdk/gxtk7-x64' --runtime-dir 'C:/reviewed-runtime/x64' --out 'C:/stage/GXDE Desktop x64'
```

`--arch arm64` 使用独立的匹配输入。上述命令是接口示例，不是原生构建或启动回执。

- 缓存的 `CMAKE_HOME_DIRECTORY`、`CMAKE_CACHEFILE_DIR`、`Qt6_DIR`、`GXDE_GXTK7_QML_ROOT` 和 `GxdeBerneseQt6_DIR` 必须分别匹配所选源码、构建目录、Qt、SDK 的 `qml` 与 Bernese 包目录；部署过程中缓存改变会拒绝发布目录。
- 默认构建并安装 CMake `Desktop` 组件。`--skip-build` 只复用已完成构建，仍会执行安装。只读协作可用 `--executable`，但 EXE 必须是该缓存配置的构建目录内 Release 输出，不接受另一构建、Debug 输出或符号链接替代；此模式不写上游构建目录。
- 目标 Qt 工具应原生运行；跨宿主仅显式使用获准的 `--tool-runner` 执行 `qtpaths`、`windeployqt` 等 CLI，不能由此推导桌面 GUI 授权。Qt DLL 只来自同一 kit；额外运行库目录必须明确指定，不使用日常 PATH 或系统目录补齐。
- 按 SDK 清单的 `role/path/bytes/sha256` 部署插件、后备库、Bernese、qmldir、typeinfo 和原始许可，不猜 DLL 名。每个 PE 的 CPU 必须匹配，拒绝 x86、ARM64EC/ARM64X 替代。QWindowKit 的静态链接不被编造成独立 DLL。
- Qt RCC 内容按真实注册调用及树/名称/数据绑定校验；校验机需已有 Python Capstone，zstd 资源另需 zstandard。静态解析不执行 DLL，也不证明初始化器或 QML 引擎已运行。
- `share/gxde-aios/windows-deployment.json` 使用 `gxde.windows.deployment.v2`：保留原文件来源和摘要、同 kit 的 helper QML 导入、官方翻译生成输入与输出。Qt 工具使用 `--no-patchqt`；搬移校验不回访原 SDK 或重新生成译表。旧 v1 清单须由原部署者重新生成，不能静默降级。

源码路径、缓存摘要和 EXE 摘要不是签名的编译可重放证明。仍须由构建者交付准确源码修订与同版 PE 关系；发行签名、许可证及 x64/arm64 原生运行结果另外核验。

## 缺件与图形问题

- 在源码树中运行 `python -B packaging/windows/verify.py --arch x64 "搬移后的发行目录"`（arm64 改为 `--arch arm64`，工作目录为 `workspace/gxde-aios-desktop`）。它只读取目录，不启动程序。缺正版 Gxde 插件/后备库/Bernese、许可、`plugins/platforms/qwindows.dll`、Basic、Shapes 或依赖闭包会返回非零并指明成员；不要从别的 Qt 版本补 DLL。
- `QtQuick.Dialogs` 需要其真实 `qmldir` 与 helper QML 导入闭包，包括 `QtQuick.Dialogs.quickimpl`、Templates、Layouts 以及 `Qt.labs.folderlistmodel`。合法文件选择器变体须保留；没有散装 helper QML 时也按 v2 记录审计，不能只检查插件名称。
- 资源已准备不等于已带入某次测量；缺件、渲染失败、无响应和无效窗口必须分开取证，不能未经运行原件互相归因。
- 图像/图标显示异常时，同时检查 `plugins/imageformats/qsvg.dll`、`plugins/iconengines/qsvgicon.dll` 与 `Qt6Svg.dll`。静态校验通过，不代表 QPA、QML 或渲染器已经运行。
- 对 Wine 的测试，先用默认后端。若需诊断，用另一个私有前缀和显示单独试 `QT_QUICK_BACKEND=software`；记录默认结果、软件后端结果和错误日志，不以软件模式代签默认模式。Wine 不等同于原生 Windows。
- 若 `--portal` 的 Wine 日志明确报告 `unimplemented function PROPSYS.dll.SHGetPropertyStoreForWindow`，表示本次 Wine 运行时不提供该系统调用。它与 Qt 报“无法初始化平台插件”不是同一问题。不要替换系统 DLL 或添加 SDK 路径；在独立环境验证兼容性，不能据此推断原生 Windows 的结果。

## 怎样复核实际起窗

在专用测试用户（或隔离 Wine 前缀和私有显示）中，先退出现有的**测试实例**，再从搬移后的目录启动。当前工作目录应在发行目录之外，且不能有另一个 Qt 安装提供 DLL 或 QML。不要在日用桌面运行会关闭测试进程的取证程序。

`tests/boot_probe.cpp` 是独立的 Win32 观察程序，不装进发行目录。它的参数依次是目标 EXE 的绝对路径、一个入口参数、一个独立的空输出目录。对每个入口保存自己的 `receipt.json` 与 `window.bmp`；用进程路径和模块路径确认窗口来自该发行目录，而非另一个已运行的桌面实例。

以下仅是**既有本轮授权范围内**的无网络、无个人资料测试环境示例。先在匹配的工具链环境中构建独立探针；当前 Wine 适配器仅支持 Linux 上的 x64，不构成 arm64 或原生 Windows 验证：

```sh
x86_64-w64-mingw32-g++ -std=c++17 -O2 -municode -static tests/boot_probe.cpp -o boot-probe.exe -lgdi32
```

在源码的 `packaging/windows` 目录执行上面的编译。把探针放在发行目录之外，换到只装有发行目录和探针的干净测试环境。以下 PowerShell 命令每次只测一个入口；输出目录必须是新建的空目录。

```powershell
$intent = 'chat'  # 另两次分别改成 portal 和 todo
$exe = (Resolve-Path '.\GXDE Desktop Release\gxde-aios-desktop.exe').Path
$out = (New-Item -ItemType Directory -Path ("evidence-{0}-{1}" -f $intent, [guid]::NewGuid())).FullName
$env:GXDE_BOOT_PROBE_CLEAN_ENV = '1'
& .\boot-probe.exe $exe ("--" + $intent) $out
$LASTEXITCODE
```

首屏探针也可转交显式资料目录：`& .\boot-probe.exe $exe ("--" + $intent) $out --data-dir $profileRoot`。每次使用新的空证据目录 `$out`；冷开同一资料时，保留原 `$profileRoot`。回执的 `data_dir_argument_supplied` 只表示传了参数。要确认应用采用该目录，须核对同一主进程的 `settings.in-root=1 desk.same-root=1` 与该根的 `desktop.lock` 首行 PID；它们不代表窗口已保存任何业务数据。

`GXDE_BOOT_PROBE_CLEAN_ENV` 只是调用者对隔离环境的声明，不会创建沙箱。探针只关闭自己启动的进程；保留非零退出和诊断，不要将它们替换成另一次成功结果。

拿到截图后，可在装有 Pillow、Tesseract 以及 `eng`、`chi_sim` 语言数据的检查机上运行：

```sh
python -B packaging/windows/tests/check_first_screen.py chat "证据/chat/window.bmp"
python -B packaging/windows/tests/check_first_screen.py portal "证据/portal/window.bmp"
python -B packaging/windows/tests/check_first_screen.py todo "证据/todo/window.bmp"
```

文字检查不启动程序，只判断当前截图里是否有相应首屏内容。识别不到时先看原图；仅有标题、日志中的文字或另一入口的截图，不足以证明当前入口可用。

## 获准 Wine 入口与帧证据

`tests/launch_probe.py` 只调用所有者授权的 Python CLI，不导入或调用隔离器内部 `run()`。CLI 须接受 `--release`、`--probe`、`--intent`、`--renderer`、`--out`、`--timeout`、`--init-timeout`，并在写入、挂载和启动前执行自己的路径许可与隔离检查。调用者的 `--evidence-root` 不是授权；旧固定入口和旧白名单也不是新目标的授权。

```sh
python -B packaging/windows/tests/launch_probe.py --runner /authorized/current-gui-entry.py --evidence-root /owned/evidence --release '/owned/Current Release' --probe /owned/tools/boot-probe.exe --intent portal --renderer default --out /owned/evidence/portal-default
```

默认和 `--renderer software` 必须用不同的新输出/profile。探针启用 `QSG_INFO=1` 但不据此选择默认后端；声明的环境、Qt 创建尝试、实际后端、窗口像素和交互分别记录。宿主 Mesa/Wine 驱动约束不能因 Qt 变量为空而被忽略。

`GXDE_PORTAL_FRAME` 的 `firstFrameSwapped`、PID、HWND、QWindow 和 graphicsApi 字段保留。匹配信号、同一图像摘要绑定的日志截点、真实非空客户区和完整模块归属是不同证据。另一张 PNG 的截点不能给正在检查的 BMP 背书；不得从退出后日志长度伪造采图边界。

当前适配器输出 `frameAssessment`：`supportedEvidenceConsistent` 只说明已提供的声明、信号、图像及边界没有在这些检查中相互矛盾；`evidenceGaps` 与 `unobservedProof` 分别列出实件缺口和接口尚不能证明的事项。状态仍为未确认，不把非零指针或先前 swap 自动提升为有效环境和同次呈现的独立证明，也不能用新增摘要布尔值补证。真实默认帧、软件输入/保存及原生 Windows 结果仍须分别核对。

`E_NOTIMPL` 后的超时不证明已显示 D3D 或永久阻塞。像素/颜色门槛返回 false 后再读取的 `GetLastError` 不是可靠的失窗原因；保留原错误值，并绑定真正失败的 API/阶段。出现窗口或可输入草稿也不等于服务已接受保存。

## 定向静态检查

```sh
cd packaging/windows/tests
python -B -m unittest -v test_pe test_qt_layout test_gxtk7 test_launch_probe
python -B ../verify.py --arch x64 '/owned/Current Release'
python -B check_relocation.py --arch x64 '/owned/Current Release' --work /owned/new-scratch
```

单元测试中的 PE/RCC 与授权 CLI 是明确的合成夹具，不是产品、Wine 或设备运行证据。搬移/缺件检查只作用于新的私有副本，不改原发行目录。
