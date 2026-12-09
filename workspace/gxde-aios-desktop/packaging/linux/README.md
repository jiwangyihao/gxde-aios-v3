# 本地 Debian 包

此入口复用 CMake 的 `Desktop` 安装组件，包含原生程序及 Chat、Portal、Todo 三个主要桌面入口和图标、原生 `gxde-computer-use` 和独立的计算机控制安全中心菜单入口，以及普通用户 GXDE K9 桌面任务。安装不会自动启动程序、启用保活或授予计算机控制权限。不安装宿主系统，不运行维护脚本，不下载或另造 Qt／DSH 运行时。

保活需要已安装的受管 DSH 运行时，以及发行版 GXDE K9 的普通用户 XDG 登录入口。在「设置 → 引擎连接」先启动本机引擎，再选择「登录后保活桌面与本机引擎」。仅管理本桌面启动的当前用户 Host，外接 Host 不受管理；停止本机引擎或退出应用会取消保活。未安装支持、登录入口被停用或使用自定义桌面数据目录时，界面说明不可用，手动启动仍可用。旧版默认允许桌面任务的设置不会自动启用新的 Host 保活，须重新明确选择。

任务使用 [GXDE K9 2.0.0 的普通用户入口](https://github.com/GXDE-OS/gxde-k9/tree/d2cb5e2bd3ac50de83b0ec2f886fd02e19bb84f3/src)，不是新增系统服务。界面保存的是用户请求，不把偏好或任务文件当作调度器正在运行的证明。本包不启动 K9，不修改其系统任务权限。

## 构建

在目标 Debian 系发行版的原生构建环境中，准备已有 Desktop 构建依赖、CMake、Ninja、`dpkg-dev`、`binutils`，以及该系统 Qt 的 `qtpaths6`、`qmlimportscanner`。Qt 必须为 6.10.0 或更新的 Qt 6；较旧的 stock Qt 不能满足要求。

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

新构建使用 Release、`/usr` 安装前缀及最多两个编译任务，显式设置 `GXDE_BUILD_COMPUTER_USE=ON`，并把包拥有的导入根传给 `GXDE_GXTK7_QML_ROOT`、把原生 Bernese 前缀传给 `CMAKE_PREFIX_PATH`。Desktop 目标会同时构建原生控制程序，构建环境也必须具备其系统开发依赖。已有构建必须来自当前源码目录，使用相同安装布局和真实模块根，且缓存中 `GXDE_BUILD_COMPUTER_USE` 必须为 `ON`；若它已经配置受管 DSH payload，仅复用原有 CMake 安装规则。此入口不准备或下载 payload。普通 CMake 构建仍可显式关闭原生控制，但不能用于本 Linux 交付入口。

`--expect-system ubuntu:26.04` 可要求实际构建系统匹配该身份，不是跨发行版标签。默认维护者为明确的本地构建身份；只有获得授权才能通过 `--maintainer` 指定真实发行维护者。输出不是官方 GXDE 或发行版软件包。

## 依赖与验包

ELF 架构来自实际文件头。本包所有 ELF（包括 `gxde-computer-use`）的依赖由 `dpkg-shlibdeps` 计算；系统 QML／插件通过原生导入扫描及 `dpkg-query` 文件归属确定所属包，并保留这些包声明的依赖，包括 X11 QPA 和 SVG 插件。实际目标及解析链中的符号链接均须有包归属；缺失、私有、越界、未知或歧义依赖会点名失败，不依赖文件别名猜测所属包。

`QtQuick.Controls.Gxde` 必须是实际动态 QML 模块，其插件必须依赖上游 backing library，后者必须依赖实际 Bernese Qt 6 运行库。`qmldir`、类型信息、插件和 backing library 的归属及版本逐项核对，保存实际文件摘要；Bernese 是原生库，不伪造同名 QML 模块。保留上游真实使用的 Basic imports，但拒绝用本地 `GxdeKit` 冒充正版模块。

`Depends` 保留 ELF 所需版本下限；动态 QML／插件依赖保守采用所检查系统中的包版本。`dpkg-checkbuilddeps` 只证明当前已安装包快照满足这些条件，不证明干净系统的软件源可用性、安装事务，或其他 Debian／Ubuntu／GXDE 版本兼容性。具体版本、包归属、命令及原始输出保存在 `package-report.json` 和 `dependency-audit/`。

可在一个不存在的临时目录中独立验包并解包，不执行应用：

```sh
python3 -B packaging/linux/verify.py package.deb --output /path/to/new-extraction
```

验包检查 control、架构、正式入口／图标、ELF 摘要和归档边界。`/usr/bin/gxde-computer-use` 必须是与应用架构一致、可执行且非符号链接的 ELF；应用菜单必须包含 `gxde-computer-use-safety.desktop`，通过标准安装程序 `gxde-computer-use --safety` 打开本地安全中心，不替换三个主要入口，也不启动控制会话。除 Qt 下限外，必须声明上述两项上游运行包及足够版本，不能用可选替代包绕过。拒绝维护脚本、特殊文件、重复成员及经链接父路径写入的成员。原有目录不会被替换。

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
