import QtQuick
import QtQuick.Shapes
import QtQuick.Controls.Gxde 1.0 as GX
import "gxtk/Glyphs.js" as Glyphs

Item {
    id: symbol
    required property string glyph
    property color color: GX.GxdePalette.text
    implicitWidth: 18
    implicitHeight: 18
    Accessible.ignored: true
    Shape {
        anchors.centerIn: parent
        width: 24; height: 24
        scale: Math.min(symbol.width, symbol.height) / 24
        ShapePath {
            strokeWidth: 1.8
            strokeColor: symbol.color
            fillColor: "transparent"
            capStyle: ShapePath.RoundCap
            joinStyle: ShapePath.RoundJoin
            PathSvg { path: Glyphs.paths[symbol.glyph] || "" }
        }
    }
}
