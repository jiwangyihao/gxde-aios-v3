import QtQuick
import QtQuick.Controls.Basic as Base

Base.GroupBox {
    id: control

    padding: Theme.spaceXL
    spacing: Theme.spaceM
    topPadding: padding + (implicitLabelWidth > 0 ? implicitLabelHeight + spacing : 0)
    font.pixelSize: Theme.bodySize

    label: Label {
        x: control.leftPadding
        y: control.padding
        width: control.availableWidth
        text: control.title
        font.weight: Font.DemiBold
        elide: Text.ElideRight
        verticalAlignment: Text.AlignVCenter
    }

    background: Rectangle {
        radius: Theme.radiusL
        color: Theme.surface(control.palette)
        border.color: Theme.line(control.palette)
    }
}
