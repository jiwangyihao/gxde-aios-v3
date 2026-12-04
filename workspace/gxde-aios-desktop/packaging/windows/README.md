# Windows x64 桌面目录：搬移和首次启动

请复制或解压**整个**发行目录，而不是单独复制 `gxde-aios-desktop.exe`。`qt.conf`、同目录的 DLL、`plugins/`、`qml/` 和 `translations/` 应保持原有层级。路径可以含空格。不需要安装 Qt SDK，也不要把开发机的 Qt `bin` 加入 `PATH`，或设置 `QT_PLUGIN_PATH`、`QT_QPA_PLATFORM_PLUGIN_PATH`、`QML_IMPORT_PATH`、`QML2_IMPORT_PATH` 来补文件。

从上一级目录的普通 PowerShell 选择一个入口：

```powershell
$app = (Resolve-Path '.\GXDE Desktop Release\gxde-aios-desktop.exe').Path
& $app --chat
& $app --portal
& $app --todo
```

每条命令都是一个独立入口，不要在同一条命令中组合选项。已有实例可能唤起对应窗口；要验证**冷启动**，请在单独的测试用户或全新测试前缀中逐项运行，不要结束日常桌面会话。

| 入口 | 无 DSH 连接时可检查的客户区内容 |
|---|---|
| `--chat` | Chat / Code 工作区以及欢迎或草稿区域 |
| `--portal` | 暂存区、文件/图片/文本投放提示 |
| `--todo` | 待办输入区及未连接时的共享待办状态 |

显示离线状态不等于崩溃，也不表示可以写入服务。只有标题栏、空白客户区或错误弹窗不算首屏可用。

## 缺件与图形问题

- 在源码树中运行 `python -B packaging/windows/verify.py "搬移后的发行目录"`（工作目录为 `workspace/gxde-aios-desktop`）。它只读取目录，不启动程序。缺 `plugins/platforms/qwindows.dll`、`QtQuick.Controls.Basic` 或 `QtQuick.Shapes` 等会返回非零并指明依赖。优先重新获取完整发行目录，不要从别的 Qt 版本拷 DLL。
- 图像/图标显示异常时，同时检查 `plugins/imageformats/qsvg.dll`、`plugins/iconengines/qsvgicon.dll` 与 `Qt6Svg.dll`。静态校验通过，不代表 QPA、QML 或渲染器已经运行。
- 对 Wine 的测试，先用默认后端。若需诊断，用另一个私有前缀和显示单独试 `QT_QUICK_BACKEND=software`；记录默认结果、软件后端结果和错误日志，不以软件模式代签默认模式。Wine 不等同于原生 Windows。
- 若 `--portal` 的 Wine 日志明确报告 `unimplemented function PROPSYS.dll.SHGetPropertyStoreForWindow`，表示本次 Wine 运行时不提供该系统调用。它与 Qt 报“无法初始化平台插件”不是同一问题。不要替换系统 DLL 或添加 SDK 路径；在独立环境验证兼容性，不能据此推断原生 Windows 的结果。

## 怎样复核实际起窗

在专用测试用户（或隔离 Wine 前缀和私有显示）中，先退出现有的**测试实例**，再从搬移后的目录启动。当前工作目录应在发行目录之外，且不能有另一个 Qt 安装提供 DLL 或 QML。不要在日用桌面运行会关闭测试进程的取证程序。

`tests/boot_probe.cpp` 是独立的 Win32 观察程序，不装进发行目录。它的参数依次是目标 EXE 的绝对路径、一个入口参数、一个独立的空输出目录。对每个入口保存自己的 `receipt.json` 与 `window.bmp`；用进程路径和模块路径确认窗口来自该发行目录，而非另一个已运行的桌面实例。

以下是**无网络、无个人资料的专用 Windows 测试环境**示例。先在 MinGW-w64 开发环境中构建独立探针（不链接 Qt）：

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

`GXDE_BOOT_PROBE_CLEAN_ENV` 只是调用者对隔离环境的声明，不会创建沙箱。探针只关闭自己启动的进程；保留非零退出和诊断，不要将它们替换成另一次成功结果。

拿到截图后，可在装有 Pillow、Tesseract 以及 `eng`、`chi_sim` 语言数据的检查机上运行：

```sh
python -B packaging/windows/tests/check_first_screen.py chat "证据/chat/window.bmp"
python -B packaging/windows/tests/check_first_screen.py portal "证据/portal/window.bmp"
python -B packaging/windows/tests/check_first_screen.py todo "证据/todo/window.bmp"
```

文字检查不启动程序，只判断当前截图里是否有相应首屏内容。识别不到时先看原图；仅有标题、日志中的文字或另一入口的截图，不足以证明当前入口可用。
