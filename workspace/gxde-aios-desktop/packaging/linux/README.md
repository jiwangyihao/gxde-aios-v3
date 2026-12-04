# 本地 Debian 包

此入口只复用 CMake 的 `Desktop` 安装组件，包含原生程序及 Chat、Portal、Todo 三个桌面入口和图标。不安装宿主系统，不运行维护脚本，不下载或另造 Qt／DSH 运行时，不包含独立的 `DesktopK9` 组件。

## 构建

在目标 Debian 系发行版的原生构建环境中，准备已有 Desktop 构建依赖、CMake、Ninja、`dpkg-dev`、`binutils`，以及该系统 Qt 的 `qtpaths6`、`qmlimportscanner`。Qt 必须为 6.10.0 或更新的 Qt 6；较旧的 stock Qt 不能满足要求。

在 Desktop 源目录运行，构建目录位于源码外，输出目录必须不存在：

```sh
python3 -B packaging/linux/build_deb.py \
  --build-dir /path/to/private/release-build \
  --output /path/to/private/new-package-output \
  --version 0.1.0+local1
```

新构建使用 Release、`/usr` 安装前缀及最多两个编译任务。已有构建必须来自当前源码目录，并使用相同安装布局；若它已经配置受管 DSH payload，仅复用原有 CMake 安装规则。此入口不准备或下载 payload。

`--expect-system ubuntu:26.04` 可要求实际构建系统匹配该身份，不是跨发行版标签。默认维护者为明确的本地构建身份；只有获得授权才能通过 `--maintainer` 指定真实发行维护者。输出不是官方 GXDE 或发行版软件包。

## 依赖与验包

ELF 架构来自实际文件头。本包 ELF 的依赖由 `dpkg-shlibdeps` 计算；系统 QML／插件通过原生导入扫描及 `dpkg-query` 文件归属确定所属包，并保留这些包声明的依赖，包括 X11 QPA 和 SVG 插件。实际目标及解析链中的符号链接均须有包归属；缺失、私有、越界、未知或歧义依赖会点名失败，不依赖文件别名猜测所属包。

`Depends` 保留 ELF 所需版本下限；动态 QML／插件依赖保守采用所检查系统中的包版本。`dpkg-checkbuilddeps` 只证明当前已安装包快照满足这些条件，不证明干净系统的软件源可用性、安装事务，或其他 Debian／Ubuntu／GXDE 版本兼容性。具体版本、包归属、命令及原始输出保存在 `package-report.json` 和 `dependency-audit/`。

可在一个不存在的临时目录中独立验包并解包，不执行应用：

```sh
python3 -B packaging/linux/verify.py package.deb --output /path/to/new-extraction
```

验包检查 control、架构、正式入口／图标、ELF 摘要和归档边界；拒绝维护脚本、特殊文件、重复成员及经链接父路径写入的成员。原有目录不会被替换。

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
