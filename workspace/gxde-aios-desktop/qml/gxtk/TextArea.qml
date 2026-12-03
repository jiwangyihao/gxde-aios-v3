import QtQuick
import QtQuick.Templates as T

T.TextArea {
    id: control

    implicitWidth: Math.max(implicitBackgroundWidth + leftInset + rightInset,
                            contentWidth + leftPadding + rightPadding,
                            placeholder.implicitWidth + leftPadding + rightPadding)
    implicitHeight: Math.max(implicitBackgroundHeight + topInset + bottomInset,
                             contentHeight + topPadding + bottomPadding,
                             placeholder.implicitHeight + topPadding + bottomPadding)

    padding: Theme.spaceS
    leftPadding: padding + Theme.spaceS
    rightPadding: padding + Theme.spaceS
    font.pixelSize: Theme.bodySize
    hoverEnabled: true
    selectByMouse: true
    color: enabled ? Theme.ink(palette) : Theme.muted(palette)
    placeholderTextColor: Theme.muted(palette)
    selectionColor: Theme.accent(palette)
    selectedTextColor: Theme.onAccent(palette)

    Text {
        id: placeholder

        x: control.leftPadding
        y: control.topPadding
        width: Math.max(0, control.width - control.leftPadding - control.rightPadding)
        height: Math.max(0, control.height - control.topPadding - control.bottomPadding)
        text: control.placeholderText
        textFormat: Text.PlainText
        font: control.font
        color: control.placeholderTextColor
        horizontalAlignment: control.effectiveHorizontalAlignment
        verticalAlignment: control.verticalAlignment
        wrapMode: control.wrapMode
        elide: Text.ElideRight
        renderType: control.renderType
        visible: !control.length && !control.preeditText
                 && (!control.activeFocus || control.horizontalAlignment !== Qt.AlignHCenter)
        LayoutMirroring.enabled: false
        Accessible.ignored: true
    }

    background: Rectangle {
        implicitWidth: 200
        implicitHeight: Theme.controlHeight
        radius: Theme.radiusM
        color: control.enabled ? Theme.raised(control.palette) : Theme.subtle(control.palette)
        border.width: control.activeFocus ? 2 : 1
        border.color: control.activeFocus ? Theme.outline(control.palette, true)
                      : control.enabled && control.hovered ? Theme.muted(control.palette)
                      : Theme.line(control.palette)
    }
}
