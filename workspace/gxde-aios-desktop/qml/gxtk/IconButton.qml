import QtQuick

Button {
    id: control
    required property string glyph
    flat: true
    padding: 7
    horizontalPadding: padding
    implicitWidth: Theme.controlHeight
    implicitHeight: Theme.controlHeight
    Accessible.name: text
    ToolTip {
        parent: control
        palette: control.palette
        text: control.text
        delay: 500
        visible: control.enabled && text.length > 0 && (control.hovered || control.visualFocus)
    }
    contentItem: Icon {
        glyph: control.glyph
        color: !control.enabled ? Theme.muted(control.palette) : control.highlighted ? Theme.onAccent(control.palette)
               : control.checked ? Theme.accent(control.palette) : Theme.ink(control.palette)
    }
}
