import QtQuick
import QtQuick.Layouts
import QtQuick.Controls.Gxde 1.0 as GX

GX.Label {
    // Match GXDE's form rhythm even when the platform font has shorter lines.
    property int minimumLineHeight: 18
    Layout.minimumHeight: text.length ? lineCount * minimumLineHeight : 0
    verticalAlignment: Text.AlignVCenter
}
