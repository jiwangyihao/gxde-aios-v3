import QtQuick
import QtQuick.Controls.Basic as Base
import QtQuick.Templates as T

Base.Dialog {
    id: control

    padding: Theme.spaceXL
    spacing: 0
    margins: Theme.spaceXL
    font.pixelSize: Theme.bodySize

    background: Rectangle {
        radius: Theme.radiusXL
        color: Theme.raised(control.palette)
        border.color: Theme.line(control.palette)
    }

    header: Label {
        text: control.title
        visible: control.title.length > 0 && parent && parent.parent === T.Overlay.overlay
        padding: Theme.spaceXL
        bottomPadding: Theme.spaceL
        font.pixelSize: Theme.titleSize
        font.weight: Font.DemiBold
        elide: Text.ElideRight

        background: Item {
            Rectangle {
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                anchors.leftMargin: Theme.spaceXL
                anchors.rightMargin: Theme.spaceXL
                height: 1
                color: Theme.line(control.palette)
            }
        }
    }

    footer: DialogButtonBox {
        visible: count > 0
    }
}
