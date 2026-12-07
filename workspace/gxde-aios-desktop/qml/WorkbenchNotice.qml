import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Gxde 1.0 as GX

GX.Popup {
    id: notice
    parent: Overlay.overlay
    focus: false
    width: Math.min(560, Math.max(0, parent.width - 24))
    x: Math.round((parent.width - width) / 2)
    y: Math.max(0, parent.height - height - 22)

    function showMessage(message) {
        label.text = message
        open()
        expiry.restart()
    }
    contentItem: GX.Label {
        id: label
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
    }
    Timer { id: expiry; interval: 4500; onTriggered: notice.close() }
    onClosed: expiry.stop()
}
