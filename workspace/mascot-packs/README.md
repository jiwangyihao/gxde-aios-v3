# 星小火形象包

`spark.sparky` 是可单独安装的本地静态 v2 包。它只包含本次选定的星小火明暗两幅作品，不包含小星、社区投稿、第三方角色或测试图。安装资源不等于启用角色。

在仓根运行以下命令可生成架构无关的 Debian 数据包；不需要构建 Qt、下载图片或运行应用：

```sh
cmake -S workspace/mascot-packs -B build/mascot-sparky
(cd build/mascot-sparky && cpack -G DEB)
```

形象包是选装件。只装 `Desktop` 不带立绘；全新配置未装包时不显示形象，不会借用当前工作目录或上一层的同名包。安装也不会覆盖用户手选的形象目录或重新打开已关闭的形象。

单独配置本目录后，用 `cmake --install build/mascot-sparky --component MascotSparky --prefix "目标"` 安装。使用与发行物相同的目标平台；以下为默认布局：

| 平台 | 单独安装时的“目标” | 形象包发现目录 |
|---|---|---|
| Windows 便携发行目录 | 放 `gxde-aios-desktop.exe` 的目录 | EXE 旁的 `share/gxde-aios/mascots` |
| macOS | 正在装配的 `.app` 本身，不是它的父目录 | `.app/Contents/Resources/gxde-aios/mascots` |
| Linux | 安装前缀（Debian 为 `/usr`） | `<prefix>/share/gxde-aios/mascots` |

Windows、macOS 可生成独立选装 ZIP，无需编译桌面。比如在仓根运行：

```sh
cmake -S workspace/mascot-packs -B build/sparky-win -DCMAKE_SYSTEM_NAME=Windows
cpack --config build/sparky-win/CPackConfig.cmake -B build/sparky-win/out
cmake -S workspace/mascot-packs -B build/sparky-mac -DCMAKE_SYSTEM_NAME=Darwin
cpack --config build/sparky-mac/CPackConfig.cmake -B build/sparky-mac/out
```

将 Windows ZIP 解到正在装配的 EXE 目录，macOS ZIP 解到正在装配的 `.app` 内。归档首层分别是 `share/` 和 `Contents/`，不要剥掉首层，也不用把七个文件逐件搬位。两个 ZIP 的作品和许可字节相同，目录不可互换；它们不含桌面可执行文件，不是默认随桌面发布的整包。

整桌面 CMake 工程中的 `MascotSparky` 组件与 `Desktop` 使用同一个 `--prefix`：Windows 原始安装的 EXE 和它的 `share` 均在 `bin/` 下；macOS 会装到该前缀里的 `gxde-aios-desktop.app`。本地选装可读，不表示发行件已收录该包。若要随 Windows 发行，须由打包方把资源纳入来源清单；macOS 须在签名前装配。不要向已签名 `.app` 或已核定摘要的发行件原地添文件。随发行目录搬移或给 `.app` 改名，不需要改默认设置。

- 发现目录的下一层才是 `spark.sparky/mascot.json`；用户显式选择目录时选 `mascots`，而不是角色目录。
- 显示资源：`art/figure.png`（浅色）和 `art/figure-dark.png`（深色），分别从两张官网原件等比缩放，满足加载器的 PNG 字节和解码像素上限。`originals/` 保留所选原文件，不能直接当作有界显示资源。
- 署名：读当前主题的 `author`、`source`、`license`、`copyright`、`changes` 及 `licenseFile`；两件共用 [完整署名和许可说明](spark.sparky/licenses/ATTRIBUTION.txt)。原始设定稿为钛山 Tyson Tan 的 CC BY-SA 作品，原文未注明版本。
- `mascot-approvals/spark.sparky.json` 与 `mascots/` 同级。DSH 消费者如需固定文件哈希，使用该发行方文件作为 `Config.packs` 的一项，并显式设置 `Config.root`。不要从任意用户包自行生成或信任审批数据。

运行 `python3 workspace/mascot-packs/tests/test_relocation.py` 可在开发机验证以上目录布局；需要 CMake、Ninja、C++17 及 Qt 6 Core/Gui/Network/WebSockets。检查使用桌面的实际形象包加载器，不启动 GUI；不等同于 Windows 或 macOS 原机验收。

## 核对安装、同版覆盖和卸载（Linux）

安装组件在复制文件前校验 W2 的包外批准文件、清单、两张显示图、署名和两张原件；配置后输入发生变化也会拒绝。这是 CMake/CPack 暂存检查，不是装入 DEB 的维护脚本。

对已审的 `.deb` 运行以下命令，无需重新打包。`DEB` 指向该文件，`APPROVED_SHA256` 来自独立的交付回执。暂存回归只需 CMake 与 Python 3；生命周期检查另需 `dpkg`、C++ 工具链和 Qt 6 Core/Gui 开发包。检查始终创建临时根、独立 dpkg 数据库及用户配置，不接受系统根路径：

```sh
python3 workspace/mascot-packs/tests/test_staging.py
python3 workspace/mascot-packs/tests/deb_lifecycle.py "$DEB" --sha256 "$APPROVED_SHA256"
```

它真实执行安装→同一版本覆盖安装→删除，核对 dpkg 归属、恢复的逐图署名、旁置用户包及原有 Qt 选择（包括关闭）。用户包只复用这两件已准图，不修改图片或署名。未登记的用户文件会保留，不能以“目录是否被清空”判断卸载成功。这不是跨版本升级或桌面 UI 联调结果。
