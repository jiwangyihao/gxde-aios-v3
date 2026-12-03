import QtQuick
import QtQuick.Controls.Basic as Base
import QtQuick.Templates as T

Base.DialogButtonBox {
    id: control

    implicitWidth: Math.max(implicitBackgroundWidth + leftInset + rightInset,
                            implicitContentWidth + leftPadding + rightPadding)
    spacing: Theme.spaceM
    padding: Theme.spaceXL
    verticalPadding: Theme.spaceL
    alignment: Qt.AlignRight
    font.pixelSize: Theme.bodySize

    delegate: Button {
        highlighted: T.DialogButtonBox.buttonRole === T.DialogButtonBox.AcceptRole
                  || T.DialogButtonBox.buttonRole === T.DialogButtonBox.YesRole
                  || T.DialogButtonBox.buttonRole === T.DialogButtonBox.ApplyRole
    }

    background: Item {
        Rectangle {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.leftMargin: control.leftPadding
            anchors.rightMargin: control.rightPadding
            y: control.position === T.DialogButtonBox.Header ? parent.height - height : 0
            height: 1
            color: Theme.line(control.palette)
        }
    }
}
