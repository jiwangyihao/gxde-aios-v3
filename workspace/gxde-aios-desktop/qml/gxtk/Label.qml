import QtQuick
import QtQuick.Controls.Basic as Base

Base.Label {
    font.pixelSize: Theme.bodySize
    color: enabled ? Theme.ink(palette) : Theme.muted(palette)
    linkColor: Theme.accent(palette)
}
