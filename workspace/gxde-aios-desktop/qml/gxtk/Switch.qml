import QtQuick
import QtQuick.Templates as T

T.Switch {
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
        implicitWidth: 40
        implicitHeight: 22
        x: control.text ? (control.mirrored ? control.width - width - control.rightPadding : control.leftPadding)
                        : control.leftPadding + (control.availableWidth - width) / 2
        y: control.topPadding + (control.availableHeight - height) / 2
        radius: height / 2
        color: !control.enabled ? Theme.subtle(control.palette)
               : control.checked ? Theme.accent(control.palette) : Theme.subtle(control.palette)
        border.width: 1
        border.color: control.enabled && control.checked ? Theme.accent(control.palette) : Theme.muted(control.palette)

        Rectangle {
            x: 2 + control.visualPosition * (parent.width - width - 4)
            y: 2
            width: parent.height - 4
            height: width
            radius: height / 2
            color: control.enabled && control.checked ? Theme.onAccent(control.palette) : Theme.raised(control.palette)
            border.width: control.enabled && control.checked ? 0 : 1
            border.color: Theme.line(control.palette)

            Behavior on x {
                enabled: !control.down
                NumberAnimation { duration: 120; easing.type: Easing.OutCubic }
            }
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
