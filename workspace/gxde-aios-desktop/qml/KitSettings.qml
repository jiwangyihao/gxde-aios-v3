import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import QtQuick.Window
import "ShellMetrics.js" as Metrics

Item {
    id: root
    required property var host
    implicitWidth: 560
    implicitHeight: contents.implicitHeight
    readonly property var packs: {
        const off = qsTr("不使用形象包")
        const catalog = host.mascotPacks
        const counts = new Map([[off, 1]])
        for (const pack of catalog) counts.set(pack.name, (counts.get(pack.name) || 0) + 1)
        const rows = [{id: "", label: off, qualified: false}]
        for (const pack of catalog) {
            const qualified = counts.get(pack.name) > 1
            rows.push({id: pack.id, label: qualified ? pack.name + " · " + pack.id : pack.name, qualified})
        }
        return rows
    }

    function compatibilityLabel(state) {
        switch (state) {
        case "ok": return qsTr("可用")
        case "degraded": return qsTr("部分功能不可用")
        case "unsupported": return qsTr("不受支持")
        case "needs-app": return qsTr("需要更新应用")
        case "invalid": return qsTr("无效")
        default: return state || qsTr("未报告状态")
        }
    }

    component SettingsSwitch: GX.Switch {
        id: control
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        contentItem: GX.Label {
            text: control.text
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            verticalAlignment: Text.AlignVCenter
            leftPadding: control.mirrored ? 0 : control.indicator.width + control.spacing
            rightPadding: control.mirrored ? control.indicator.width + control.spacing : 0
        }
    }

    ColumnLayout {
        id: contents
        width: root.width
        spacing: Metrics.spaceM
        GX.Label {
            Layout.fillWidth: true
            text: qsTr("扩展默认关闭，可为当前连接逐个开启。是否分享草稿、剪贴板内容或消息正文，由你决定。")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        SettingsActionButton { text: root.host.busy ? qsTr("正在刷新…") : qsTr("刷新扩展"); enabled: !root.host.busy; onClicked: root.host.refresh() }
        GX.Label { Layout.fillWidth: true; text: qsTr("未找到扩展。连接服务器后再刷新。"); wrapMode: Text.Wrap; visible: root.host.plugins.length === 0 }
        Repeater {
            model: root.host.plugins
            delegate: SurfaceCard {
                id: pluginRow
                required property var modelData
                Layout.fillWidth: true
                ColumnLayout {
                    width: parent.width
                    SettingsSwitch {
                        id: activation
                        // Only a shipped package/title pair has a translation. Preserve foreign or custom names and IDs.
                        text: pluginRow.modelData.title ? qsTranslate("KitSettings/" + pluginRow.modelData.pkg, pluginRow.modelData.title) : pluginRow.modelData.pkg
                        checked: pluginRow.modelData.enabled
                        enabled: pluginRow.modelData.native && pluginRow.modelData.state === "ok"
                        onToggled: root.host.setPluginEnabled(pluginRow.modelData.pkg, checked)
                    }
                    GX.Label { Layout.fillWidth: true; text: pluginRow.modelData.pkg + " · " + root.compatibilityLabel(pluginRow.modelData.state); textFormat: Text.PlainText; wrapMode: Text.Wrap }
                    GX.Label {
                        Layout.fillWidth: true
                        visible: text.length > 0
                        text: !activation.enabled
                              ? qsTr("无法在应用内启用此扩展。网页扩展可在浏览器中打开。")
                              : pluginRow.modelData.unsupportedSurfaces
                              ? qsTr("此应用不支持：%1").arg(pluginRow.modelData.unsupportedSurfaces) : ""
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                    }
                    GX.Label { Layout.fillWidth: true; visible: text.length > 0; text: pluginRow.modelData.issuesText || ""; textFormat: Text.PlainText; wrapMode: Text.Wrap }
                }
            }
        }
        GX.Label {
            Layout.topMargin: Metrics.spaceM
            Layout.fillWidth: true
            text: qsTr("输入扩展的 HTTPS 地址，确认后将在浏览器中打开。应用不会向该扩展发送服务器凭据。")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        SettingsSwitch { text: qsTr("允许在浏览器中打开网页扩展"); checked: root.host.webExtensionsEnabled; onToggled: root.host.webExtensionsEnabled = checked }
        GX.TextField {
            id: webAddress
            background: SettingsFieldBackground { editor: webAddress }
            Layout.fillWidth: true
            placeholderText: qsTr("https://…")
            text: root.host.webExtensionUrl.toString()
            selectByMouse: true
            Accessible.name: qsTr("网页扩展地址")
            onEditingFinished: root.host.webExtensionUrl = text
        }
        SettingsActionButton {
            text: qsTr("在浏览器中打开")
            enabled: root.host.webExtensionsEnabled
            onClicked: root.host.openWebExtensionAddress(webAddress.text)
        }
        GX.Label {
            Layout.topMargin: Metrics.spaceM
            Layout.fillWidth: true
            text: root.host.mascotPacks.length === 0
                  ? qsTr("当前目录没有可用的形象包。请输入存放形象包的目录，再点“刷新形象包”。")
                  : qsTr("选择有权使用的本地形象包，选中后可查看作者和许可。")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        GX.TextField {
            id: packDirectory
            background: SettingsFieldBackground { editor: packDirectory }
            Layout.fillWidth: true
            text: root.host.mascotDirectory
            selectByMouse: true
            placeholderText: qsTr("形象包文件夹的完整路径")
            Accessible.name: qsTr("形象包目录")
            onEditingFinished: root.host.mascotDirectory = text
        }
        SettingsActionButton { text: qsTr("刷新形象包"); onClicked: { root.host.mascotDirectory = packDirectory.text; root.host.reloadMascots() } }
        SettingsSwitch { text: qsTr("显示所选形象"); checked: root.host.mascotEnabled; onToggled: root.host.mascotEnabled = checked }
        LiveComboBox {
            id: packChoice
            objectName: "mascotPackChoice"
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            sourceModel: root.packs
            owner: root.host
            identityRoles: ["id"]
            displayRoles: ["label", "qualified"]
            selection: ({id: root.host.selectedMascot})
            readonly property bool qualified: currentIndex >= 0 && model[currentIndex]?.qualified === true
            displayText: currentIndex >= 0 ? currentText : root.host.selectedMascot
            textRole: "label"
            valueRole: "id"
            contentItem: GX.Label {
                text: packChoice.displayText
                color: !GX.GxdePalette.dark && packChoice.enabled ? GX.GxdePalette.buttonText : packChoice.labelColor
                textFormat: Text.PlainText
                wrapMode: packChoice.qualified ? Text.Wrap : Text.NoWrap
                elide: packChoice.qualified ? Text.ElideNone : Text.ElideRight
                verticalAlignment: Text.AlignVCenter
            }
            delegate: GX.ItemDelegate {
                id: packOption
                required property var modelData
                required property int index
                width: packChoice.width
                text: modelData.label
                enabled: packChoice.enabled
                onPressed: packChoice.beginChoice(index)
                Accessible.name: packOption.text
                Accessible.role: Accessible.ListItem
                Accessible.selectable: enabled
                Accessible.selected: index === packChoice.currentIndex
                highlighted: packChoice.highlightedIndex === index
                contentItem: GX.Label {
                    text: packOption.text
                    // GXTK7 paints the highlight for the active row, not the saved choice.
                    color: packOption.selected && GX.GxdePalette.dark ? GX.GxdePalette.window : GX.GxdePalette.text
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
            }
            onChosen: row => { root.host.selectMascot(row.id); if (row.id === "") root.host.mascotEnabled = false }
            Accessible.name: qsTr("当前形象包") + (qualified ? " · " + displayText : "")
        }
        GX.Label { Layout.fillWidth: true; text: root.host.mascotCredit; textFormat: Text.PlainText; wrapMode: Text.Wrap; visible: text.length > 0 }
        GX.Button {
            id: artworkLicenseButton
            objectName: "artworkLicenseButton"
            text: qsTr("查看作品许可")
            visible: root.host.mascotLicenseText.length > 0
            onClicked: licenseDialog.open()
        }
        GX.Label { Layout.fillWidth: true; text: root.host.mascotError; textFormat: Text.PlainText; wrapMode: Text.Wrap; visible: text.length > 0 }
        GX.Label { Layout.fillWidth: true; text: root.host.lastError; textFormat: Text.PlainText; wrapMode: Text.Wrap; visible: text.length > 0 }
        GX.Button { text: qsTr("关闭扩展错误提示"); visible: root.host.lastError.length > 0; onClicked: root.host.dismissError() }
    }
    WorkbenchDialog {
        id: licenseDialog
        objectName: "artworkLicenseDialog"
        readonly property var artwork: root.host.mascotArtwork
        // Two different works can share the same notice text.
        onArtworkChanged: if (visible) Qt.callLater(rewind)
        transientParent: root.Window.window
        modality: Qt.WindowModal
        title: qsTr("作品许可")
        frameWidth: Math.min(560, transientParent ? transientParent.width - 48 : 560)
        frameHeight: Math.min(480, transientParent ? transientParent.height - 48 : 480)
        standardButtons: DialogButtonBox.Close
        function rewind() {
            licenseText.deselect()
            licenseText.cursorPosition = 0
            licenseScroll.contentItem.contentY = licenseScroll.contentItem.originY
        }
        onOpened: {
            const close = standardButton(DialogButtonBox.Close)
            if (close) {
                close.objectName = "artworkLicenseClose"
                close.text = qsTranslate("MascotLicenseDialog", "关闭")
                close.Accessible.name = Qt.binding(() => close.text)
            }
            rewind()
            licenseText.forceActiveFocus(Qt.OtherFocusReason)
        }
        onClosed: {
            const owner = transientParent
            const target = artworkLicenseButton
            Qt.callLater(() => {
                if (!licenseDialog.visible && owner && owner.visible && target && target.visible && target.enabled
                        && target.Window.window === owner) {
                    owner.requestActivate()
                    target.forceActiveFocus(Qt.OtherFocusReason)
                }
            })
        }
        ColumnLayout {
            anchors.fill: parent
            spacing: Metrics.spaceM
            ScrollView {
                id: licenseScroll
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                contentWidth: availableWidth
                leftPadding: mirrored ? licenseBar.implicitWidth : 0
                rightPadding: mirrored ? 0 : licenseBar.implicitWidth
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                ScrollBar.vertical: GX.ScrollBar {
                    id: licenseBar
                    objectName: "artworkLicenseScrollBar"
                    parent: licenseScroll
                    x: licenseScroll.mirrored ? 0 : licenseScroll.width - width
                    y: licenseScroll.topPadding
                    height: licenseScroll.availableHeight
                    visible: size < 1
                }
                Column {
                    width: licenseScroll.availableWidth
                    spacing: Metrics.spaceS
                    GX.Label {
                        objectName: "artworkLicenseIdentity"
                        width: parent.width
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        Accessible.role: Accessible.Heading
                        Accessible.name: text
                        text: {
                            const a = licenseDialog.artwork
                            if (!a || !a.name) return ""
                            const name = root.host.darkTheme
                                ? qsTranslate("MascotLicenseDialog", "深色形象：%1").arg(a.name)
                                : qsTranslate("MascotLicenseDialog", "浅色形象：%1").arg(a.name)
                            return [name, qsTranslate("MascotLicenseDialog", "作者：%1").arg(a.author),
                                    qsTranslate("MascotLicenseDialog", "许可：%1").arg(a.license)].join("\n")
                        }
                    }
                    GX.TextArea {
                        id: licenseText
                        width: parent.width
                        text: root.host.mascotLicenseText
                        textFormat: TextEdit.PlainText
                        readOnly: true
                        wrapMode: TextEdit.Wrap
                        selectByMouse: true
                        selectByKeyboard: true
                        selectedTextColor: GX.GxdePalette.dark ? GX.GxdePalette.window : GX.GxdePalette.text
                        activeFocusOnTab: true
                        Accessible.name: licenseDialog.title
                        Accessible.readOnly: licenseText.readOnly
                        Accessible.editable: !licenseText.readOnly
                        Keys.onPressed: event => {
                            if (event.modifiers !== Qt.NoModifier || (event.key !== Qt.Key_PageUp && event.key !== Qt.Key_PageDown))
                                return
                            const page = event.key === Qt.Key_PageDown ? licenseBar.size : -licenseBar.size
                            licenseBar.position = Math.max(0, Math.min(1 - licenseBar.size, licenseBar.position + page))
                            event.accepted = true
                        }
                    }
                }
            }
            GX.Button {
                objectName: "artworkLicenseCopy"
                text: qsTranslate("MascotLicenseDialog", "复制完整许可")
                Accessible.name: text
                visible: root.host.mascotLicenseText.length > 0
                onClicked: root.host.copyRequested(root.host.mascotLicenseText)
            }
        }
    }
}
