import QtQuick
import QtQuick.Templates as T

T.CheckBox {
    id: control

    implicitWidth: Math.max(implicitBackgroundWidth + leftInset + rightInset,
                            implicitContentWidth + leftPadding + rightPadding,
                            implicitIndicatorWidth + leftPadding + rightPadding)
    implicitHeight: Math.max(implicitBackgroundHeight + topInset + bottomInset,
                             implicitContentHeight + topPadding + bottomPadding,
                             implicitIndicatorHeight + topPadding + bottomPadding)

    padding: Theme.spaceXS
    spacing: Theme.spaceM
    font.pixelSize: Theme.bodySize
    hoverEnabled: true

    indicator: Rectangle {
        implicitWidth: 20
        implicitHeight: 20
        x: control.text ? (control.mirrored ? control.width - width - control.rightPadding : control.leftPadding)
                        : control.leftPadding + (control.availableWidth - width) / 2
        y: control.topPadding + (control.availableHeight - height) / 2
        radius: Theme.radiusS
        color: !control.enabled ? Theme.subtle(control.palette)
               : control.checkState !== Qt.Unchecked ? Theme.accent(control.palette)
               : Theme.raised(control.palette)
        border.width: 1
        border.color: control.enabled && control.checkState !== Qt.Unchecked
                      ? Theme.accent(control.palette) : Theme.muted(control.palette)

        Icon {
            anchors.centerIn: parent
            width: Theme.spaceXL
            height: Theme.spaceXL
            glyph: "check"
            color: control.enabled ? Theme.onAccent(control.palette) : Theme.muted(control.palette)
            visible: control.checkState === Qt.Checked
            Accessible.ignored: true
        }

        Rectangle {
            anchors.centerIn: parent
            width: Theme.spaceL
            height: 2
            radius: 1
            color: control.enabled ? Theme.onAccent(control.palette) : Theme.muted(control.palette)
            visible: control.checkState === Qt.PartiallyChecked
        }
    }

    contentItem: Text {
        leftPadding: control.text && control.indicator && !control.mirrored
                     ? control.indicator.width + control.spacing : 0
        rightPadding: control.text && control.indicator && control.mirrored
                      ? control.indicator.width + control.spacing : 0
        text: control.text
        textFormat: Text.PlainText
        font: control.font
        color: control.enabled ? Theme.ink(control.palette) : Theme.muted(control.palette)
        horizontalAlignment: control.mirrored ? Text.AlignRight : Text.AlignLeft
        verticalAlignment: Text.AlignVCenter
        wrapMode: Text.Wrap
        LayoutMirroring.enabled: false
        Accessible.ignored: true
    }

    background: Rectangle {
        implicitWidth: Theme.controlHeight
        implicitHeight: Theme.controlHeight
        radius: Theme.radiusM
        color: !control.enabled ? "transparent"
               : control.down ? Theme.pressed(control.palette)
               : control.hovered ? Theme.hover(control.palette) : "transparent"
        border.width: control.visualFocus ? 2 : 0
        border.color: Theme.outline(control.palette, control.visualFocus)
    }
}
