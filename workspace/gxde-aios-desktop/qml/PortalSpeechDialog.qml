import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import Gxde.Native 1.0
import "ShellMetrics.js" as Metrics

GX.Dialog {
    id: dialog
    objectName: "portalSpeechDialog"
    parent: Overlay.overlay
    anchors.centerIn: parent
    width: Math.min(480, parent.width - 2 * Metrics.spaceM)
    height: Math.min(320, parent.height - 2 * Metrics.spaceS)
    focus: true
    modal: false
    movable: false
    // The software renderer cannot blur the Portal actions underneath the title.
    blurBehind: parent !== null && parent.GraphicsInfo.api !== GraphicsInfo.Software
    title: qsTr("本地朗读")
    property string itemId: ""
    property bool truncated: false
    readonly property LocalSpeech voice: LocalSpeech {}
    property Item returnFocusItem: null

    function openFor(id, text, shortened) {
        if (!visible && parent && parent.Window.window)
            returnFocusItem = parent.Window.window.activeFocusItem
        voice.stop()
        voice.refreshBackend()
        itemId = id
        preview.text = text
        truncated = shortened
        open()
    }
    onAboutToHide: voice.stop()
    onClosed: {
        itemId = ""
        preview.text = ""
        const target = returnFocusItem
        returnFocusItem = null
        if (!target || !target.visible || !target.enabled || !target.Window.window?.active) return
        target.forceActiveFocus(Qt.PopupFocusReason)
        // The parent may have been shortened while the modeless dialog was open.
        for (let view = target.parent; view; view = view.parent) {
            if (!(view instanceof Flickable)) continue
            const top = target.mapToItem(view.contentItem, 0, 0).y
            const bottom = top + Math.min(target.height, view.height)
            view.contentY = Math.max(view.originY, Math.min(top, Math.max(view.contentY, bottom - view.height),
                                                          view.originY + view.contentHeight - view.height))
            break
        }
    }

    contentItem: ColumnLayout {
        spacing: Metrics.spaceS
        GX.Label {
            Layout.fillWidth: true
            text: dialog.voice.backend ? qsTr("本机语音：%1").arg(dialog.voice.backend)
                : qsTr("没有可用的本地语音。Linux 可使用 eSpeak NG 或带 Flite 的 FFplay。")
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
        }
        ScrollView {
            id: previewScroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            clip: true
            contentWidth: availableWidth
            leftPadding: mirrored ? previewBar.implicitWidth : 0
            rightPadding: mirrored ? 0 : previewBar.implicitWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ScrollBar.vertical: GX.ScrollBar {
                id: previewBar
                parent: previewScroll
                x: previewScroll.mirrored ? 0 : previewScroll.width - width
                y: previewScroll.topPadding
                height: previewScroll.availableHeight
                policy: size < 1 ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
            }
            GX.TextArea {
                id: preview
                objectName: "portalSpeechPreview"
                width: previewScroll.availableWidth
                activeFocusOnTab: true
                readOnly: true
                selectByMouse: true
                selectByKeyboard: true
                wrapMode: TextEdit.Wrap
                textFormat: TextEdit.PlainText
                Accessible.name: qsTr("朗读预览")
                Accessible.readOnly: true
                Accessible.editable: false
                Keys.onPressed: event => {
                    if (event.modifiers !== Qt.NoModifier || previewBar.size >= 1
                            || (event.key !== Qt.Key_PageDown && event.key !== Qt.Key_PageUp)) return
                    const step = event.key === Qt.Key_PageDown ? previewBar.size : -previewBar.size
                    previewBar.position = Math.max(0, Math.min(1 - previewBar.size, previewBar.position + step))
                    event.accepted = true
                }
            }
        }
        GX.Label {
            Layout.fillWidth: true
            visible: dialog.truncated
            text: qsTr("仅朗读前 4000 个字符以内的预览。暂存原文未更改。")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        RowLayout {
            Layout.fillWidth: true
            GX.Label { text: qsTr("语速") }
            GX.Slider {
                id: rate
                Layout.fillWidth: true
                from: 50; to: 200; stepSize: 10; value: 100
                enabled: !dialog.voice.active
                Accessible.name: qsTr("语速")
            }
            GX.Label { text: qsTr("%1%").arg(Math.round(rate.value)) }
        }
        GX.Label {
            Layout.fillWidth: true
            text: dialog.voice.error || (dialog.voice.running ? qsTr("正在朗读…") : "")
            visible: text.length > 0
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            Accessible.role: Accessible.AlertMessage
        }
        RowLayout {
            Layout.alignment: Qt.AlignRight
            GX.Button {
                id: start
                objectName: "portalSpeechStart"
                text: qsTr("开始朗读")
                enabled: !!dialog.voice.backend && !dialog.voice.active && preview.text.length > 0
                onClicked: dialog.voice.start(preview.text, Math.round(rate.value))
            }
            GX.Button {
                objectName: "portalSpeechStop"
                text: qsTr("停止朗读")
                enabled: dialog.voice.active
                onClicked: dialog.voice.stop()
            }
            GX.Button {
                objectName: "portalSpeechClose"
                text: qsTr("关闭")
                onClicked: dialog.close()
            }
        }
    }
}
