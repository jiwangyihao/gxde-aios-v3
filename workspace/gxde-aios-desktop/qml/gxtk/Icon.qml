import QtQuick
import QtQuick.Shapes
import "Glyphs.js" as Glyphs

Item {
    id: symbol
    property string glyph
    property color color: Theme.ink(systemPalette)
    SystemPalette { id: systemPalette }
    implicitWidth: Theme.iconSize
    implicitHeight: Theme.iconSize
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
