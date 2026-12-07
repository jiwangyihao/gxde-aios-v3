# Linux 集成版：生产源码差异

[已观察的用户状态](README.md)。历史基线：b4baf9b660f2ae14c78657034b28ba4e930376cc；集成提交：4fb316d2002aba635814231ecf4d095a61327949。

链接固定到产生差异的两个 Git 对象。— 表示该侧没有相应的行，不代表安装或视觉检查通过。
以下命令重建集成版全部 QML 声明（含未改组件和资源替换），无需维护第二张重复的大表。

    python3 docs/linux-controls/check.py --integrated --print-index

完整集成版 QML 声明索引 SHA-256：dae96acf3ff6441d3de74eefed0138e72ddf54aea54371bc8aae4885a9bef48d。

## workspace/gxde-aios-desktop/qml/ChatMarkdown.qml

集成源码 SHA-256（UTF-8 / LF）：0efc8ff890719fba613f714deb5b829e66d6aed1f8c39f369cb7c3df44362a91

| 历史源码行 | 集成源码行 |
|---|---|
| [L2](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatMarkdown.qml#L2) | [L2](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ChatMarkdown.qml#L2) |
| [L5](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatMarkdown.qml#L5) | [L5](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ChatMarkdown.qml#L5) |

## workspace/gxde-aios-desktop/qml/ChatWorkspace.qml

集成源码 SHA-256（UTF-8 / LF）：af9b45f1d82384be8457f6ab58d9f6a347ee4a43d891b65a5c7b4993785caf08

| 历史源码行 | 集成源码行 |
|---|---|
| [L8](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L8) | [L8](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L8) |
| [L313-L316](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L313-L316) | [L313](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L313) |
| [L806](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L806) | [L803-L804](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L803-L804) |
| [L811](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L811) | [L809-L811](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L809-L811) |
| — | [L816](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L816) |
| — | [L819-L822](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ChatWorkspace.qml#L819-L822) |

## workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml

集成源码 SHA-256（UTF-8 / LF）：1a248fbf7c7989d875ac28b2f8d51d0f473cddd75b879e4c7d9059c8eabc84c6

| 历史源码行 | 集成源码行 |
|---|---|
| — | [L11](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L11) |
| [L16](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L16) | [L17](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L17) |
| — | [L28-L44](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L28-L44) |
| [L38-L39](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L38-L39) | [L56-L57](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L56-L57) |
| [L45](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L45) | [L63](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L63) |
| — | [L91](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L91) |
| [L74](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L74) | [L93](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L93) |
| — | [L96](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L96) |
| [L79](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L79) | [L99-L106](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/ConnectionProxyPage.qml#L99-L106) |

## workspace/gxde-aios-desktop/qml/PortalWindow.qml

集成源码 SHA-256（UTF-8 / LF）：f41cb413b8ce47b1a33b809968f21ab9e9b4d82e7277def59b1ad045864a7454

| 历史源码行 | 集成源码行 |
|---|---|
| — | [L965](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L965) |
| — | [L968-L969](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L968-L969) |
| — | [L971-L978](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L971-L978) |
| — | [L986](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L986) |
| — | [L1122-L1127](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L1122-L1127) |
| — | [L1130](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L1130) |
| — | [L1133-L1134](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L1133-L1134) |
| — | [L1136-L1143](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L1136-L1143) |
| — | [L1151-L1152](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L1151-L1152) |
| — | [L1162-L1163](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L1162-L1163) |
| — | [L1165-L1171](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L1165-L1171) |
| [L1198-L1199](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L1198-L1199) | [L1238-L1248](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/PortalWindow.qml#L1238-L1248) |

## workspace/gxde-aios-desktop/qml/WorkbenchSettings.qml

集成源码 SHA-256（UTF-8 / LF）：9d4e8115d8dfd6e89a2a853ae8c662631ba8e537970df377ad61c26f85215e10

| 历史源码行 | 集成源码行 |
|---|---|
| [L219](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/WorkbenchSettings.qml#L219) | [L219](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/WorkbenchSettings.qml#L219) |
| — | [L232-L243](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/WorkbenchSettings.qml#L232-L243) |
| [L233-L236](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/qml/WorkbenchSettings.qml#L233-L236) | [L245-L248](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/WorkbenchSettings.qml#L245-L248) |
| — | [L673](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/qml/WorkbenchSettings.qml#L673) |

## workspace/gxde-aios-desktop/src/preferences/ConnectionProxySettings.cpp

集成源码 SHA-256（UTF-8 / LF）：bd1692f1ae25be334e87f575d3efde314f245148ece72e5e87d48a9771eccfb7

| 历史源码行 | 集成源码行 |
|---|---|
| [L25-L28](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/src/preferences/ConnectionProxySettings.cpp#L25-L28) | [L25-L31](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/src/preferences/ConnectionProxySettings.cpp#L25-L31) |
| [L38](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/src/preferences/ConnectionProxySettings.cpp#L38) | [L41-L42](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/src/preferences/ConnectionProxySettings.cpp#L41-L42) |
| [L58](https://github.com/jiwangyihao/gxde-aios-v3/blob/b4baf9b660f2ae14c78657034b28ba4e930376cc/workspace/gxde-aios-desktop/src/preferences/ConnectionProxySettings.cpp#L58) | [L62-L64](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/src/preferences/ConnectionProxySettings.cpp#L62-L64) |
| — | [L66](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/src/preferences/ConnectionProxySettings.cpp#L66) |

## workspace/gxde-aios-desktop/src/preferences/ConnectionProxySettings.h

集成源码 SHA-256（UTF-8 / LF）：de814461c2699dae691087973fd2b3da55539ff6955bf7ba5182a7f7214376a7

| 历史源码行 | 集成源码行 |
|---|---|
| — | [L24-L25](https://github.com/jiwangyihao/gxde-aios-v3/blob/4fb316d2002aba635814231ecf4d095a61327949/workspace/gxde-aios-desktop/src/preferences/ConnectionProxySettings.h#L24-L25) |
