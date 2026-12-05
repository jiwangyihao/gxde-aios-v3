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
