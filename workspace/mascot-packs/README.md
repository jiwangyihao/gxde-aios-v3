# 星小火形象包

`spark.sparky` 是可单独安装的本地静态 v2 包。它只包含本次选定的星小火明暗两幅作品，不包含小星、社区投稿、第三方角色或测试图。安装资源不等于启用角色。

在仓根运行以下命令可生成架构无关的 Debian 数据包；不需要构建 Qt、下载图片或运行应用：

```sh
cmake -S workspace/mascot-packs -B build/mascot-sparky
(cd build/mascot-sparky && cpack -G DEB)
```

要安装到自己的前缀（例如测试或非 Debian 平台），运行 `cmake --install build/mascot-sparky --prefix /your/prefix`。整桌面 CMake 构建也提供 `MascotSparky` 安装组件。仅装 `Desktop` 组件的发行包不占用形象包文件，可另装 `gxde-aios-mascot-sparky` 数据包。

- 发现根：`<prefix>/share/gxde-aios/mascots`，其下是 `spark.sparky/mascot.json`，而不是把 `spark.sparky` 自己作为发现根。Linux 数据包前缀为 `/usr`。Qt 宿主可以显式选此目录；用户的自定义形象包目录不需搬迁。
- 显示资源：`art/figure.png`（浅色）和 `art/figure-dark.png`（深色），分别从两张官网原件等比缩放，满足加载器的 PNG 字节和解码像素上限。`originals/` 保留所选原文件，不能直接当作有界显示资源。
- 署名：读当前主题的 `author`、`source`、`license`、`copyright`、`changes` 及 `licenseFile`；两件共用 [完整署名和许可说明](spark.sparky/licenses/ATTRIBUTION.txt)。原始设定稿为钛山 Tyson Tan 的 CC BY-SA 作品，原文未注明版本。
- DSH 消费者如需固定文件哈希，使用发行方提供的 `<prefix>/share/gxde-aios/mascot-approvals/spark.sparky.json` 作为 `Config.packs` 的一项，并显式设置 `Config.root`。不要从任意用户包自行生成或信任审批数据。

## 核对安装、同版覆盖和卸载（Linux）

安装组件在复制文件前校验 W2 的包外批准文件、清单、两张显示图、署名和两张原件；配置后输入发生变化也会拒绝。这是 CMake/CPack 暂存检查，不是装入 DEB 的维护脚本。

对已审的 `.deb` 运行以下命令，无需重新打包。`DEB` 指向该文件，`APPROVED_SHA256` 来自独立的交付回执。暂存回归只需 CMake 与 Python 3；生命周期检查另需 `dpkg`、C++ 工具链和 Qt 6 Core/Gui 开发包。检查始终创建临时根、独立 dpkg 数据库及用户配置，不接受系统根路径：

```sh
python3 workspace/mascot-packs/tests/test_staging.py
python3 workspace/mascot-packs/tests/deb_lifecycle.py "$DEB" --sha256 "$APPROVED_SHA256"
```

它真实执行安装→同一版本覆盖安装→删除，核对 dpkg 归属、恢复的逐图署名、旁置用户包及原有 Qt 选择（包括关闭）。用户包只复用这两件已准图，不修改图片或署名。未登记的用户文件会保留，不能以“目录是否被清空”判断卸载成功。这不是跨版本升级或桌面 UI 联调结果。
