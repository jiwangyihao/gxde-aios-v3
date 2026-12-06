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

    function openFor(id, text, shortened) {
        voice.stop()
        itemId = id
        preview.text = text
        truncated = shortened
        open()
    }
    onAboutToHide: voice.stop()
    onClosed: { itemId = ""; preview.text = "" }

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
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            GX.TextArea {
                id: preview
                objectName: "portalSpeechPreview"
                readOnly: true
                selectByMouse: true
                wrapMode: TextEdit.Wrap
                textFormat: TextEdit.PlainText
                Accessible.name: qsTr("朗读预览")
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
            text: dialog.voice.error || (dialog.voice.active ? qsTr("正在朗读…") : "")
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
