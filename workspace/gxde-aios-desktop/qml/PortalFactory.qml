pragma Translator: "PortalWindow"
import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX
import QtQuick.Layouts
import "ShellMetrics.js" as Metrics

GX.Frame {
    id: factory
    required property var portalWindow
    required property var autoPopupGate
    signal audioRequested(var item, Item source)
    signal viewAddressRequested(string itemId, Item source)
    signal segmentRequested(string itemId, Item source)
    readonly property var entry: portalWindow.currentItem
    readonly property bool imageEntry: entry.kind === "image" && !entry.inspectOnly
    readonly property bool compactImageActions: imageEntry && portalWindow.dropContext && !moreActions.checked
    readonly property var itemActions: portalWindow.currentActions.filter(action => {
        if (compactImageActions) return ["save_as", "ocr", "describe", "todo"].includes(action.id)
        if (portalWindow.dropContext && !moreActions.checked) return action.id === "copy" || action.id === "save_as"
        return !["ask", "summarize", "translate"].includes(action.id) && (!action.model || moreActions.checked)
    })

    horizontalPadding: Metrics.spaceM
    verticalPadding: portalWindow.factoryId ? Metrics.spaceS : Metrics.spaceXS
    implicitHeight: Math.max(implicitContentHeight + topPadding + bottomPadding,
                             portalWindow.dropContext && imageEntry ? 120 : 0)
    background: Rectangle {
        radius: 10
        color: GX.GxdePalette.dark ? (factory.portalWindow.factoryId ? "#1f1f22" : "#1b1b1e") : GX.GxdePalette.settingsTile
        border.color: GX.GxdePalette.frameBorder
    }
    contentItem: ColumnLayout {
        spacing: Metrics.spaceS
        RowLayout {
            Layout.fillWidth: true
            spacing: Metrics.spaceM
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: Metrics.spaceS
                RowLayout {
                    Layout.fillWidth: true
                    spacing: Metrics.spaceXS
                    AppGlyph {
                        glyph: "extensions"
                        implicitWidth: 13
                        implicitHeight: 13
                        color: GX.GxdePalette.dialogMessage
                        Accessible.ignored: true
                    }
                    GX.Label { text: qsTr("内容工厂"); font.pixelSize: Metrics.smallSize; font.weight: Font.DemiBold }
                    GX.Label {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: !factory.portalWindow.factoryId ? qsTr("拖到这里，按类型处理")
                            : factory.portalWindow.dropContext && factory.imageEntry ? qsTranslate("DeskItemTile", "图片")
                            : (factory.entry.inspectOnly ? qsTr("仅查看信息或另存为 · ") : "") + (factory.entry.name || qsTr("已选内容"))
                        textFormat: Text.PlainText
                        elide: Text.ElideMiddle
                        font.pixelSize: Metrics.captionSize
                        color: GX.GxdePalette.dialogMessage
                        Accessible.description: factory.portalWindow.dropContext ? factory.portalWindow.noticeText : ""
                    }
                    ActionIconButton {
                        id: moreActions
                        objectName: "deskMoreFactoryActions"
                        implicitWidth: Metrics.compactHeight
                        implicitHeight: factory.compactImageActions ? 20 : Metrics.compactHeight
                        topPadding: factory.compactImageActions ? Metrics.spaceXS : leftPadding
                        bottomPadding: topPadding
                        text: checked ? qsTr("收起操作") : qsTr("更多操作")
                        glyph: checked ? "up" : "chevronDown"
                        checkable: true
                    }
                }
                GridLayout {
                    id: grid
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    visible: previewTile.visible || audioTile.visible || suggested.count || actions.count
                    columns: width >= 274 ? 3 : width >= 172 ? 2 : 1
                    uniformCellWidths: true
                    columnSpacing: Metrics.spaceS
                    rowSpacing: Metrics.spaceS
                    DeskActionTile {
                        id: previewTile
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        visible: factory.imageEntry
                        store: factory.portalWindow.store
                        actionId: "preview"
                        glyph: "image"
                        title: qsTr("预览图片")
                        enabled: factory.imageEntry && (factory.entry.available || factory.entry.fetchable)
                        selectedIds: [factory.portalWindow.factoryId]
                        activate: () => factory.portalWindow.preview(factory.portalWindow.factoryId)
                        acceptsDrop: false
                    }
                    DeskActionTile {
                        id: audioTile
                        objectName: "deskReadAudioProperties"
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        visible: factory.entry.audioPropertiesCandidate === true
                        store: factory.portalWindow.store
                        actionId: "audio"
                        glyph: "about"
                        title: qsTr("读取音频属性")
                        enabled: store.portalReady && !store.readingAudioProperties
                        selectedIds: factory.portalWindow.factoryIds
                        activate: () => factory.audioRequested(factory.entry, audioTile)
                        acceptsDrop: false
                    }
                    Repeater {
                        id: suggested
                        model: moreActions.checked ? [{id: "summarize", title: qsTr("请模型总结")}, {id: "translate", title: qsTr("请模型翻译")}] : []
                        delegate: DeskActionTile {
                            required property var modelData
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            store: factory.portalWindow.store
                            actionId: modelData.id
                            title: modelData.title
                            detail: qsTr("需要模型 · 放入聊天草稿")
                            enabled: factory.portalWindow.selectionAllowsModel
                            selectedIds: factory.portalWindow.factoryIds
                            onRejected: reason => factory.portalWindow.showMessage(reason)
                        }
                    }
                    Repeater {
                        id: actions
                        model: factory.itemActions
                        delegate: DeskActionTile {
                            id: itemAction
                            required property var modelData
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            store: factory.portalWindow.store
                            actionId: modelData.id
                            title: modelData.label
                            displayTitle: actionId === "ocr" ? qsTr("提取文字") : actionId === "describe" ? qsTr("生成描述")
                                : factory.compactImageActions && actionId === "save_as" ? qsTr("保存图片…")
                                : factory.compactImageActions && actionId === "todo" ? qsTr("添加到待办")
                                : actionId === "decode" ? qsTr("查看地址") : actionId === "copy_decoded" ? qsTr("复制地址")
                                : actionId === "trim" ? qsTr("整理空白")
                                : actionId === "todo" && !factory.imageEntry ? qsTr("起草待办")
                                : actionId === "copy_path" || actionId === "todo"
                                    ? title.replace(/([\u4e00-\u9fff])([\u4e00-\u9fff])$/, "$1\u2060$2") : title
                            Accessible.name: factory.compactImageActions ? displayTitle : title
                            showGlyph: actionId !== "decode" && (!factory.compactImageActions || actionId === "describe")
                            detail: modelData.model ? qsTr("需要模型 · 放入聊天草稿")
                                : actionId === "todo" && factory.imageEntry ? qsTr("以图片名称创建待办草稿，确认后添加") : qsTr("本机操作")
                            enabled: modelData.enabled && (!modelData.model || factory.portalWindow.selectionAllowsModel)
                            selectedIds: [factory.portalWindow.factoryId]
                            acceptsDrop: actionId !== "decode"
                            activate: () => {
                                if (actionId === "decode") factory.viewAddressRequested(factory.portalWindow.factoryId, itemAction)
                                else if (actionId === "segment") factory.segmentRequested(factory.portalWindow.factoryId, itemAction)
                                else store.runActions(selectedIds, actionId, itemAction.Window.window)
                            }
                            onRejected: reason => factory.portalWindow.showMessage(reason)
                        }
                    }
                }
            }
            DeskActionTile {
                objectName: "deskAskTile"
                Layout.preferredWidth: 88
                Layout.maximumWidth: 88
                Layout.fillHeight: true
                store: factory.portalWindow.store
                actionId: "ask"
                title: qsTr("问问小埃同学")
                displayTitle: qsTr("问问\n小埃同学")
                highlighted: true
                Accessible.description: qsTr("选中暂存内容后点击，或将文件、图片或文本拖到此处，准备聊天草稿。")
                enabled: factory.portalWindow.selectionAllowsModel
                selectedIds: factory.portalWindow.factoryIds
                onRejected: reason => factory.portalWindow.showMessage(reason)
            }
        }
        PortalAutoPopupSwitch {
            objectName: "portalAutoPopupSwitch"
            visible: moreActions.checked
            gate: factory.autoPopupGate
            text: qsTr("拖动时弹出")
            onSaveFailed: factory.portalWindow.showMessage(qsTr("自动弹出偏好未能保存。"))
        }
        Repeater {
            model: factory.portalWindow.store.activeDownloads
            delegate: RowLayout {
                id: downloadRow
                required property var modelData
                Layout.fillWidth: true
                GX.Label {
                    Layout.fillWidth: true
                    text: qsTr("正在下载：%1").arg(downloadRow.modelData.path)
                    textFormat: Text.PlainText
                    elide: Text.ElideMiddle
                }
                GX.Button {
                    text: qsTr("取消下载")
                    Accessible.name: qsTr("取消下载：%1").arg(downloadRow.modelData.path)
                    onClicked: factory.portalWindow.store.cancelDownload(downloadRow.modelData.id)
                }
            }
        }
        ExtensionSlot { Layout.fillWidth: true; host: factory.portalWindow.extensions; slotName: "floating-panel" }
    }
}
