import QtQuick
import QtQuick.Controls.Gxde 1.0 as GX

GX.ToolButton {
    id: control
    required property string glyph
    property bool toolTipEnabled: true
    implicitWidth: 32
    implicitHeight: 32
    leftPadding: 7
    rightPadding: 7
    topPadding: 7
    bottomPadding: 7
    focusPolicy: Qt.StrongFocus
    hoverEnabled: true
    Accessible.name: text
    contentItem: AppGlyph {
        glyph: control.glyph
        readonly property color idleInk: control.checked || control.highlighted ? GX.GxdePalette.suggestText : GX.GxdePalette.buttonText
        color: GX.GxdePalette.pick(control, idleInk, GX.GxdePalette.buttonHoverText,
                                   GX.GxdePalette.buttonPressText, idleInk, GX.GxdePalette.buttonDisabledText)
    }
    GX.ToolTip {
        parent: control
        text: control.text
        delay: 500
        visible: control.toolTipEnabled && control.enabled && text.length > 0 && (control.hovered || control.visualFocus)
    }
}
