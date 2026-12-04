import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX

GX.Frame {
    id: card
    property real cornerRadius: 16
    padding: 16
    background: Rectangle {
        radius: card.cornerRadius
        color: GX.GxdePalette.window
        border.color: GX.GxdePalette.frameBorder
    }
}
