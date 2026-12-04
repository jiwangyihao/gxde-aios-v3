import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX

GX.ToolButton {
    id: control
    required property string glyph
    implicitWidth: 32
    implicitHeight: 32
    padding: 7
    hoverEnabled: true
    Accessible.name: text
    contentItem: AppGlyph {
        glyph: control.glyph
        color: control.enabled ? GX.GxdePalette.text : GX.GxdePalette.textDisabled
    }
    GX.ToolTip {
        parent: control
        text: control.text
        delay: 500
        visible: control.enabled && text.length > 0 && (control.hovered || control.visualFocus)
    }
}
