import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX
import "ShellMetrics.js" as Metrics

WorkbenchDialog {
    id: dialog
    objectName: "mascotLicenseDialog"
    required property var host
    required property Item opener
    readonly property var artwork: host.mascotArtwork
    readonly property string notice: host.mascotLicenseText
    title: qsTr("作品许可")
    modality: Qt.WindowModal
    frameWidth: Math.min(620, transientParent ? transientParent.width - 2 * shadowRadius : 620)
    frameHeight: Math.min(520, transientParent ? transientParent.height - 2 * shadowRadius : 520)
    standardButtons: DialogButtonBox.Close

    function rewind() {
        body.deselect()
        body.cursorPosition = 0
        scroll.contentItem.contentY = scroll.contentItem.originY
    }
    onOpened: {
        const close = standardButton(DialogButtonBox.Close)
        close.objectName = "mascotLicenseClose"
        close.text = qsTr("关闭")
        close.Accessible.name = Qt.binding(() => close.text)
        rewind()
        body.forceActiveFocus(Qt.PopupFocusReason)
    }
    onClosed: {
        const owner = transientParent
        const target = opener
        Qt.callLater(() => {
            if (!dialog.visible && owner && owner.visible && target && target.visible && target.enabled
                    && target.Window.window === owner) {
                owner.requestActivate()
                target.forceActiveFocus(Qt.BacktabFocusReason)
            }
        })
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Metrics.spaceM
        ScrollView {
            id: scroll
            objectName: "mascotLicenseScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth
            leftPadding: mirrored ? bar.implicitWidth : 0
            rightPadding: mirrored ? 0 : bar.implicitWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ScrollBar.vertical: GX.ScrollBar {
                id: bar
                parent: scroll
                x: scroll.mirrored ? 0 : scroll.width - width
                y: scroll.topPadding
                height: scroll.availableHeight
                visible: size < 1
            }
            GX.TextArea {
                id: body
                objectName: "mascotLicenseDetails"
                width: scroll.availableWidth
                readOnly: true
                activeFocusOnTab: true
                selectByKeyboard: true
                selectByMouse: true
                selectedTextColor: GX.GxdePalette.dark ? GX.GxdePalette.window : GX.GxdePalette.text
                textFormat: TextEdit.PlainText
                font.pixelSize: Math.max(Metrics.bodySize, scroll.font.pixelSize)
                wrapMode: TextEdit.Wrap
                Accessible.name: dialog.title
                Accessible.readOnly: true
                Accessible.editable: false
                text: {
                    const a = dialog.artwork
                    if (!a || !a.name) return ""
                    const lines = [dialog.host.darkTheme ? qsTr("深色形象：%1").arg(a.name) : qsTr("浅色形象：%1").arg(a.name),
                                   qsTr("作者：%1").arg(a.author), qsTr("许可：%1").arg(a.license), a.copyright,
                                   qsTr("来源：%1").arg(a.source), qsTr("显示文件：%1").arg(a.path),
                                   qsTr("修改说明：%1").arg(a.changes)]
                    if (a.licenseUrl) lines.push(qsTr("许可链接：%1").arg(a.licenseUrl))
                    if (a.licenseFile) lines.push(qsTr("随包许可：%1").arg(a.licenseFile))
                    if (dialog.notice.length) lines.push("", dialog.notice)
                    return lines.join("\n")
                }
                onTextChanged: if (dialog.visible) Qt.callLater(dialog.rewind)
                Keys.onPressed: event => {
                    if (event.modifiers !== Qt.NoModifier || (event.key !== Qt.Key_PageDown && event.key !== Qt.Key_PageUp)) return
                    const delta = event.key === Qt.Key_PageDown ? bar.size : -bar.size
                    bar.position = Math.max(0, Math.min(1 - bar.size, bar.position + delta))
                    event.accepted = true
                }
            }
        }
        GX.Button {
            objectName: "mascotLicenseCopy"
            visible: dialog.notice.length > 0
            text: qsTr("复制完整许可")
            Accessible.name: text
            onClicked: dialog.host.copyRequested(dialog.notice)
        }
    }
}
